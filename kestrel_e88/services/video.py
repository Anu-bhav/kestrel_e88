from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import queue
import threading
import time

import cv2
import numpy as np

from kestrel_e88.models.video_frame import VideoFrame
from kestrel_e88.protocol.legacy_video import LegacyJpegVideoProtocolAdapter
from kestrel_e88.services.enhance import FrameEnhancer, PerformanceMonitor

logger = logging.getLogger(__name__)

STREAM_STALL_TIMEOUT_S = 5.0


class FrameHub:
    """Fan-out hub that gives every MJPEG client its own small queue.

    All methods run on the event-loop thread. Publishing is synchronous and
    lock-free so the frame pump can hand each raw JPEG straight to the loop
    without creating a task per frame; slow clients keep only the newest frames.
    """

    def __init__(self, per_client_queue_size: int = 2) -> None:
        self._per_client_queue_size = per_client_queue_size
        self._clients: set[asyncio.Queue] = set()

    def register(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(self._per_client_queue_size)
        self._clients.add(q)
        return q

    def unregister(self, q: asyncio.Queue) -> None:
        self._clients.discard(q)

    def client_count(self) -> int:
        return len(self._clients)

    def publish_nowait(self, frame: bytes | None) -> None:
        for q in list(self._clients):
            try:
                q.put_nowait(frame)
            except asyncio.QueueFull:
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
                with contextlib.suppress(asyncio.QueueFull):
                    q.put_nowait(frame)


class VideoReceiverService:
    """Owns the protocol adapter and recreates it if the stream dies."""

    def __init__(
        self,
        drone_ip: str,
        control_port: int,
        video_port: int,
        frame_queue: queue.Queue | None = None,
    ) -> None:
        self.drone_ip = drone_ip
        self.control_port = control_port
        self.video_port = video_port
        self.frame_queue = frame_queue or queue.Queue(maxsize=2)
        self.protocol: LegacyJpegVideoProtocolAdapter | None = None
        self._running = threading.Event()
        self._receiver_thread: threading.Thread | None = None
        self.restart_backoff_initial_s = 0.5
        self.restart_backoff_max_s = 10.0
        self.restart_backoff_s = self.restart_backoff_initial_s

    def start(self) -> None:
        if self._receiver_thread and self._receiver_thread.is_alive():
            return
        self._running.set()
        self._receiver_thread = threading.Thread(
            target=self._receiver_loop, name="VideoReceiver", daemon=True
        )
        self._receiver_thread.start()

    def stop(self) -> None:
        self._running.clear()
        if self.protocol is not None:
            self.protocol.stop()
        if self._receiver_thread and self._receiver_thread.is_alive():
            self._receiver_thread.join(timeout=2.5)

    def is_running(self) -> bool:
        return bool(self._receiver_thread and self._receiver_thread.is_alive())

    def _receiver_loop(self) -> None:
        while self._running.is_set():
            session_started = time.monotonic()
            frames_this_session = 0
            try:
                self.protocol = LegacyJpegVideoProtocolAdapter(
                    self.drone_ip, self.control_port, self.video_port
                )
                self.protocol.start()
                while self._running.is_set() and self.protocol.is_running():
                    try:
                        frame = self.protocol.get_frame(timeout=1.0)
                    except queue.Empty:
                        continue
                    if frame is None:
                        continue
                    frames_this_session += 1
                    try:
                        self.frame_queue.put_nowait(frame)
                    except queue.Full:
                        try:
                            self.frame_queue.get_nowait()
                            self.frame_queue.put_nowait(frame)
                        except (queue.Empty, queue.Full):
                            pass
            except Exception:
                logger.exception("[video] receiver loop error")
            finally:
                if self.protocol is not None:
                    self.protocol.stop()
                    self.protocol = None

            if not self._running.is_set():
                break
            session_ok = frames_this_session > 0 or (time.monotonic() - session_started) >= 5.0
            if session_ok:
                self.restart_backoff_s = self.restart_backoff_initial_s
            delay = self.restart_backoff_s
            self.restart_backoff_s = min(delay * 2.0, self.restart_backoff_max_s)
            logger.info("[video] restarting receiver in %.1fs", delay)
            self._running.wait(delay)


class VideoRecorder:
    """Writes incoming JPEG frames to an MJPEG-in-AVI file."""

    def __init__(self, captures_dir: os.PathLike[str] | str) -> None:
        self.captures_dir = str(captures_dir)
        self._lock = threading.Lock()
        self._writer: cv2.VideoWriter | None = None
        self._path: str | None = None
        self._fourcc = cv2.VideoWriter.fourcc(*"MJPG")
        self._fps = 20.0

    def start(self, filename: str) -> str:
        with self._lock:
            if self._writer is not None:
                raise RuntimeError("already recording")
            os.makedirs(self.captures_dir, exist_ok=True)
            self._path = os.path.join(self.captures_dir, filename)
            self._writer = cv2.VideoWriter()
            return self._path

    def feed(self, jpeg_bytes: bytes) -> None:
        with self._lock:
            if self._writer is None or self._path is None:
                return
            try:
                img = cv2.imdecode(
                    np.frombuffer(jpeg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR
                )
                if img is None:
                    return
                if not self._writer.isOpened():
                    h, w = img.shape[:2]
                    self._writer.open(self._path, self._fourcc, self._fps, (w, h))
                self._writer.write(img)
            except Exception:
                logger.exception("[capture] failed to write video frame")

    def stop(self) -> str | None:
        with self._lock:
            if self._writer is None:
                return None
            path = self._path
            if self._writer.isOpened():
                self._writer.release()
            self._writer = None
            self._path = None
            return path

    def is_recording(self) -> bool:
        with self._lock:
            return self._writer is not None


class VideoPipeline:
    """Pump drone JPEGs to raw clients and an optional enhanced display stream.

    Three stages mirror the real-time pipeline:
      * FramePump receives validated frames and fans out raw JPEGs untouched
        to ``frame_hub``, the recorder and plugins.
      * FrameEnhancer (own thread) picks the newest raw frame from a
        single-slot buffer, enhances it and publishes to ``enhanced_hub``.
        If the worker lags behind, older pending frames are overwritten and
        counted in ``skipped_total`` so the display stays fresh.
      * MJPEG clients read from their hub on the asyncio event loop.

    ``frame_hub`` is never touched by the enhancer. When enhancement is
    disabled, fails, or has fallen back, ``enhanced_hub`` simply receives the
    raw frames so ``/mjpeg/enhanced`` remains a working fallback.
    """

    MAX_CONSECUTIVE_FAILURES = 3

    def __init__(
        self,
        receiver: VideoReceiverService,
        frame_hub: FrameHub,
        recorder: VideoRecorder,
        plugin_queue: queue.Queue | None = None,
        enhanced_hub: FrameHub | None = None,
        enhancer: FrameEnhancer | None = None,
    ) -> None:
        self.receiver = receiver
        self.frame_hub = frame_hub
        self.recorder = recorder
        self.plugin_queue = plugin_queue
        self.enhanced_hub = enhanced_hub
        self.enhancer = enhancer if enhanced_hub is not None else None
        self.latest_frame: bytes | None = None
        self.latest_frame_ts = 0.0
        self.latest_enhanced_frame: bytes | None = None
        self.latest_enhanced_ts = 0.0
        self.monitor = PerformanceMonitor()
        self.processed_total = 0
        self.failed_total = 0
        self.skipped_total = 0
        self._enhance_fallback = False
        self._consecutive_failures = 0
        self._pending_frame: bytes | None = None
        self._pending_cond = threading.Condition()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._enhance_thread: threading.Thread | None = None

    @property
    def enhancement_enabled(self) -> bool:
        return self.enhancer is not None and self.enhanced_hub is not None

    @property
    def enhancement_active(self) -> bool:
        return self.enhancement_enabled and not self._enhance_fallback

    @property
    def display_mode(self) -> str:
        return "enhanced" if self.enhancement_active else "raw"

    def enhancement_stats(self) -> dict[str, object]:
        now = time.monotonic()
        stats: dict[str, object] = {
            "enabled": self.enhancement_enabled,
            "active": self.enhancement_active,
            "fallback": bool(self.enhancement_enabled and self._enhance_fallback),
            "processed_total": self.processed_total,
            "failed_total": self.failed_total,
            "skipped_total": self.skipped_total,
            "clients": (
                self.enhanced_hub.client_count() if self.enhanced_hub is not None else 0
            ),
            "enhanced_frame_age_s": (
                round(now - self.latest_enhanced_ts, 2)
                if self.latest_enhanced_ts > 0
                else None
            ),
            "settings": self.enhancer.settings.as_dict() if self.enhancer is not None else None,
        }
        stats.update(self.monitor.stats())
        return stats

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._enhance_fallback = False
        self._consecutive_failures = 0
        if self.enhancement_enabled and not (
            self._enhance_thread and self._enhance_thread.is_alive()
        ):
            self._enhance_thread = threading.Thread(
                target=self._enhance_loop, args=(loop,), name="FrameEnhancer", daemon=True
            )
            self._enhance_thread.start()
        self._thread = threading.Thread(
            target=self._run, args=(loop,), name="FramePump", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._pending_cond:
            self._pending_cond.notify_all()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        if self._enhance_thread and self._enhance_thread.is_alive():
            self._enhance_thread.join(timeout=1.5)

    def _publish_to(
        self, hub: FrameHub, frame: bytes | None, loop: asyncio.AbstractEventLoop
    ) -> None:
        if loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(hub.publish_nowait, frame)
        except RuntimeError:
            logger.debug("[video] frame publish skipped (loop closed)", exc_info=True)

    def _publish(self, frame: bytes | None, loop: asyncio.AbstractEventLoop) -> None:
        self._publish_to(self.frame_hub, frame, loop)

    def _submit_for_enhancement(self, raw: bytes) -> None:
        """Replace the single pending slot with the newest raw frame."""
        with self._pending_cond:
            if self._pending_frame is not None:
                self.skipped_total += 1
            self._pending_frame = raw
            self._pending_cond.notify()

    def _run(self, loop: asyncio.AbstractEventLoop) -> None:
        last_frame_time = time.monotonic()
        stall_warned = False
        while not self._stop.is_set():
            try:
                frame: VideoFrame | None = self.receiver.frame_queue.get(timeout=0.25)
            except queue.Empty:
                elapsed = time.monotonic() - last_frame_time
                if elapsed > STREAM_STALL_TIMEOUT_S and not stall_warned:
                    stall_warned = True
                    logger.warning(
                        "[video] stream stalled for %.0fs — closing MJPEG clients", elapsed
                    )
                    self._publish(None, loop)
                    if self.enhanced_hub is not None:
                        self._publish_to(self.enhanced_hub, None, loop)
                continue

            if frame is None:
                continue

            last_frame_time = time.monotonic()
            stall_warned = False
            raw = frame.data
            self.latest_frame = raw
            self.latest_frame_ts = last_frame_time
            if self.recorder.is_recording():
                self.recorder.feed(raw)
            self._publish(raw, loop)
            if self.enhanced_hub is not None:
                if self.enhancer is None or self._enhance_fallback:
                    self.latest_enhanced_frame = raw
                    self.latest_enhanced_ts = last_frame_time
                    self._publish_to(self.enhanced_hub, raw, loop)
                elif self.enhanced_hub.client_count() > 0:
                    # Only spend CPU enhancing while a client is watching.
                    self._submit_for_enhancement(raw)
            if self.plugin_queue is not None:
                with contextlib.suppress(queue.Full):
                    self.plugin_queue.put_nowait(frame)

    def _enhance_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        assert self.enhancer is not None
        assert self.enhanced_hub is not None
        failure_logged = False
        while not self._stop.is_set():
            with self._pending_cond:
                while self._pending_frame is None and not self._stop.is_set():
                    self._pending_cond.wait(timeout=0.25)
                if self._stop.is_set():
                    return
                raw = self._pending_frame
                self._pending_frame = None
            if raw is None:
                continue
            start = time.perf_counter()
            try:
                enhanced = self.enhancer.enhance_jpeg(raw)
            except Exception:
                self.failed_total += 1
                self._consecutive_failures += 1
                if not failure_logged:
                    failure_logged = True
                    logger.exception("[video] enhancement failed; passing raw frames through")
                if (
                    self._consecutive_failures >= self.MAX_CONSECUTIVE_FAILURES
                    and not self._enhance_fallback
                ):
                    self._enhance_fallback = True
                    logger.warning(
                        "[video] enhancement failed %d times in a row — "
                        "falling back to raw display",
                        self._consecutive_failures,
                    )
                # Never leave enhanced clients waiting on a fallback frame.
                self.latest_enhanced_frame = raw
                self.latest_enhanced_ts = time.monotonic()
                self._publish_to(self.enhanced_hub, raw, loop)
                continue
            end = time.perf_counter()
            self._consecutive_failures = 0
            failure_logged = False
            self.monitor.record(start, end)
            self.processed_total += 1
            self.latest_enhanced_frame = enhanced
            self.latest_enhanced_ts = time.monotonic()
            self._publish_to(self.enhanced_hub, enhanced, loop)
