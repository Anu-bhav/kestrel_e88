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
    """Pump raw drone JPEG frames into MJPEG clients, recorder and plugins."""

    def __init__(
        self,
        receiver: VideoReceiverService,
        frame_hub: FrameHub,
        recorder: VideoRecorder,
        plugin_queue: queue.Queue | None = None,
    ) -> None:
        self.receiver = receiver
        self.frame_hub = frame_hub
        self.recorder = recorder
        self.plugin_queue = plugin_queue
        self.latest_frame: bytes | None = None
        self.latest_frame_ts = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, args=(loop,), name="FramePump", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)

    def _publish(self, frame: bytes | None, loop: asyncio.AbstractEventLoop) -> None:
        if loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self.frame_hub.publish_nowait, frame)
        except RuntimeError:
            logger.debug("[video] frame publish skipped (loop closed)", exc_info=True)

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
                continue

            if frame is None:
                continue

            last_frame_time = time.monotonic()
            stall_warned = False
            self.latest_frame = frame.data
            self.latest_frame_ts = last_frame_time
            if self.recorder.is_recording():
                self.recorder.feed(frame.data)
            self._publish(frame.data, loop)
            if self.plugin_queue is not None:
                with contextlib.suppress(queue.Full):
                    self.plugin_queue.put_nowait(frame)
