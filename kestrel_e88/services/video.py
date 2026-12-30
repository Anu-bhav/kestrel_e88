from __future__ import annotations

import asyncio
import contextlib
import logging
import queue
import threading
import time
from collections.abc import Callable
from typing import Any

from kestrel_e88.models.video_frame import VideoFrame
from kestrel_e88.protocol.e88_video import (
    ROTATE_COMMAND,
    STOP_COMMAND,
    SWITCH_COMMAND,
    E88VideoProtocolAdapter,
    camera_type_name,
)
from kestrel_e88.services.enhance import FrameEnhancer, PerformanceMonitor

logger = logging.getLogger(__name__)

STREAM_STALL_TIMEOUT_S = 5.0
VIDEO_LIVE_TIMEOUT_S = 2.0
ENHANCE_TIMEOUT_S = 2.0

EventSink = Callable[..., None]


def frame_is_live(
    latest_frame_ts: float,
    now: float | None = None,
    stale_after_s: float = VIDEO_LIVE_TIMEOUT_S,
) -> bool:
    """Return True when a frame timestamp is fresh enough to be considered live."""
    current = time.monotonic() if now is None else now
    return latest_frame_ts > 0.0 and (current - latest_frame_ts) <= stale_after_s


class FrameHub:
    """Fan-out hub that gives every MJPEG client its own latest-only queue.

    Registration and publishing happen on the event-loop thread; the frame
    pump thread may concurrently read ``client_count()`` to decide whether to
    spend CPU enhancing, so the client set is guarded by a small lock.
    Publishing is synchronous and never awaits, so slow clients only keep the
    newest frame without creating a task per frame.
    """

    def __init__(self, per_client_queue_size: int = 1) -> None:
        if per_client_queue_size < 1:
            raise ValueError("per_client_queue_size must be >= 1")
        self._per_client_queue_size = per_client_queue_size
        self._clients: set[asyncio.Queue] = set()
        self._lock = threading.Lock()
        self._last_publish_ts = 0.0

    def register(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(self._per_client_queue_size)
        with self._lock:
            self._clients.add(q)
        return q

    def unregister(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._clients.discard(q)

    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

    @property
    def last_publish_ts(self) -> float:
        """Monotonic timestamp of the most recent publish (including stall)."""
        with self._lock:
            return self._last_publish_ts

    def publish_nowait(self, frame: bytes | None) -> None:
        with self._lock:
            self._last_publish_ts = time.monotonic()
            clients = list(self._clients)
        for q in clients:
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
        *,
        event_sink: EventSink | None = None,
    ) -> None:
        self.drone_ip = drone_ip
        self.control_port = control_port
        self.video_port = video_port
        self.frame_queue = frame_queue or queue.Queue(maxsize=2)
        self._event_sink = event_sink
        self.protocol: E88VideoProtocolAdapter | None = None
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

    def _on_camera_type(self, camera_type: int) -> None:
        """Diagnostics callback for the stock-app camera-type probe."""
        self._emit(
            "camera_type",
            camera_type=camera_type,
            name=camera_type_name(camera_type),
        )

    def send_camera_command(self, command: str) -> bool:
        """Send a stock-app 2-byte video command (`rotate`/`switch`/`stop`)."""
        protocol = self.protocol
        if protocol is None or not protocol.is_running():
            return False
        mapping = {
            "stop": STOP_COMMAND,
            "rotate": ROTATE_COMMAND,
            "switch": SWITCH_COMMAND,
        }
        payload = mapping.get(command)
        if payload is None:
            return False
        return protocol.send_video_command(payload)

    def camera_type(self) -> int:
        protocol = self.protocol
        return int(protocol.camera_type) if protocol is not None else 0

    def _emit(self, event: str, **fields: object) -> None:
        sink = self._event_sink
        if sink is None:
            return
        try:
            sink(event, **fields)
        except Exception:  # pragma: no cover - diagnostics only
            logger.debug("[video] event sink failed", exc_info=True)

    def _receiver_loop(self) -> None:
        while self._running.is_set():
            session_started = time.monotonic()
            frames_this_session = 0
            try:
                self.protocol = E88VideoProtocolAdapter(
                    self.drone_ip, self.control_port, self.video_port
                )
                self.protocol.camera_type_callback = self._on_camera_type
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
            self._emit("receiver_restart", delay_s=round(delay, 2))
            self._running.wait(delay)


class VideoPipeline:
    """Pump drone JPEGs to raw clients and an optional enhanced display stream.

    Stages mirror the real-time pipeline:
      * FramePump receives validated frames and fans out raw JPEGs untouched
        to ``frame_hub``, the non-blocking capture sink and the active plugin.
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
        recorder,
        plugin_sink: Callable[[object], None] | None = None,
        enhanced_hub: FrameHub | None = None,
        enhancer: FrameEnhancer | None = None,
        event_sink: EventSink | None = None,
    ) -> None:
        self.receiver = receiver
        self.frame_hub = frame_hub
        self.recorder = recorder
        self.plugin_sink = plugin_sink
        self.enhanced_hub = enhanced_hub
        self.enhancer = enhancer if enhanced_hub is not None else None
        self._event_sink = event_sink
        self.latest_frame: bytes | None = None
        self.latest_frame_ts = 0.0
        self.latest_enhanced_frame: bytes | None = None
        self.latest_enhanced_ts = 0.0
        self.monitor = PerformanceMonitor()
        self.processed_total = 0
        self.failed_total = 0
        self.skipped_total = 0
        self.enhance_timeout_total = 0
        self._enhance_fallback = False
        self._consecutive_failures = 0
        self._last_failure_reason: str | None = None
        self._last_failure_ts = 0.0
        self._pending_frame: bytes | None = None
        self._pending_cond = threading.Condition()
        self._enhancing_since = 0.0
        self._enhancing_generation = 0
        self._enhance_generation = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._enhance_thread: threading.Thread | None = None
        self._supervisor_thread: threading.Thread | None = None

    def _emit(self, event: str, **fields: object) -> None:
        sink = self._event_sink
        if sink is None:
            return
        try:
            sink(event, **fields)
        except Exception:  # pragma: no cover - diagnostics only
            logger.debug("[video] event sink failed", exc_info=True)

    @property
    def enhancement_enabled(self) -> bool:
        return self.enhancer is not None and self.enhanced_hub is not None

    @property
    def enhancement_active(self) -> bool:
        return self.enhancement_enabled and not self._enhance_fallback

    @property
    def display_mode(self) -> str:
        """Actual console display: enhanced only when an enhanced client watches."""
        if (
            self.enhancement_active
            and self.enhanced_hub is not None
            and self.enhanced_hub.client_count() > 0
        ):
            return "enhanced"
        return "raw"

    def enhancement_stats(self) -> dict[str, object]:
        now = time.monotonic()
        if not self.enhancement_enabled:
            state = "disabled"
        elif self._enhance_fallback:
            state = "fallback"
        else:
            state = "active"
        stats: dict[str, object] = {
            "enabled": self.enhancement_enabled,
            "active": self.enhancement_active,
            "fallback": bool(self.enhancement_enabled and self._enhance_fallback),
            "state": state,
            "processed_total": self.processed_total,
            "failed_total": self.failed_total,
            "skipped_total": self.skipped_total,
            "timeout_total": self.enhance_timeout_total,
            "timeout_s": ENHANCE_TIMEOUT_S,
            "last_failure_reason": self._last_failure_reason,
            "last_failure_age_s": (
                round(now - self._last_failure_ts, 2)
                if self._last_failure_ts > 0
                else None
            ),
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
        stage_getter = getattr(self.enhancer, "stage_timings", None)
        if callable(stage_getter):
            try:
                stats["stages_ms"] = stage_getter()
            except Exception:  # pragma: no cover - stats only
                stats["stages_ms"] = {}
        stats.update(self.monitor.stats())
        return stats

    def health_snapshot(self) -> dict[str, Any]:
        """Explicit per-stage/hub health for status, diagnostics and UI."""
        now = time.monotonic()
        raw_clients = self.frame_hub.client_count()
        raw_publish_ts = self.frame_hub.last_publish_ts
        raw_age = round(now - self.latest_frame_ts, 2) if self.latest_frame_ts > 0 else None
        raw_publish_age = (
            round(now - raw_publish_ts, 2) if raw_publish_ts > 0 else None
        )
        raw_live = frame_is_live(self.latest_frame_ts, now)
        raw_stalled = bool(
            self.latest_frame_ts > 0
            and now - self.latest_frame_ts > STREAM_STALL_TIMEOUT_S
        )

        enhanced_clients = (
            self.enhanced_hub.client_count() if self.enhanced_hub is not None else 0
        )
        enhanced_publish_ts = (
            self.enhanced_hub.last_publish_ts if self.enhanced_hub is not None else 0.0
        )
        enhanced_publish_age = (
            round(now - enhanced_publish_ts, 2) if enhanced_publish_ts > 0 else None
        )
        enhanced_stalled = bool(
            self.enhanced_hub is not None
            and enhanced_clients > 0
            and enhanced_publish_ts > 0
            and now - enhanced_publish_ts > STREAM_STALL_TIMEOUT_S
        )
        enhancement = self.enhancement_stats()
        if not self.enhancement_enabled:
            enhancer_state = "disabled"
        elif self._enhance_fallback:
            enhancer_state = "fallback"
        elif self._enhancing_since > 0 and (
            now - self._enhancing_since > ENHANCE_TIMEOUT_S
        ):
            enhancer_state = "degraded"
        else:
            enhancer_state = "active"
        return {
            "raw": {
                "clients": raw_clients,
                "last_frame_age_s": raw_age,
                "last_publish_age_s": raw_publish_age,
                "live": raw_live,
                "stalled": raw_stalled,
            },
            "enhancer": {
                "state": enhancer_state,
                "enabled": self.enhancement_enabled,
                "active": self.enhancement_active,
                "fallback": bool(
                    self.enhancement_enabled and self._enhance_fallback
                ),
                "timeout_s": ENHANCE_TIMEOUT_S,
                "timeout_total": self.enhance_timeout_total,
                "failed_total": self.failed_total,
                "skipped_total": self.skipped_total,
                "last_failure_reason": self._last_failure_reason,
                "processing_ms": enhancement.get("processing_ms", 0.0),
                "p95_ms": enhancement.get("p95_ms", 0.0),
                "processing_fps": enhancement.get("processing_fps", 0.0),
            },
            "enhanced": {
                "clients": enhanced_clients,
                "last_publish_age_s": enhanced_publish_age,
                "stalled": enhanced_stalled,
                "fallback": bool(
                    self.enhancement_enabled and self._enhance_fallback
                ),
            },
            "total_clients": raw_clients + enhanced_clients,
            "display": self.display_mode,
            "timestamp": now,
        }

    def _spawn_enhance_thread(
        self, loop: asyncio.AbstractEventLoop, *, replace: bool = False
    ) -> None:
        if not self.enhancement_enabled:
            return
        existing = self._enhance_thread
        if not replace and existing is not None and existing.is_alive():
            return
        self._enhance_generation += 1
        generation = self._enhance_generation
        thread = threading.Thread(
            target=self._enhance_loop,
            args=(loop, generation),
            name="FrameEnhancer",
            daemon=True,
        )
        self._enhance_thread = thread
        thread.start()

    def reset_enhancement(self) -> bool:
        """Clear fallback/timeout state and restart the enhancer worker."""
        if not self.enhancement_enabled:
            return False
        loop = self._loop
        with self._pending_cond:
            self._enhance_fallback = False
            self._consecutive_failures = 0
            self._last_failure_reason = None
            self._last_failure_ts = 0.0
            self._enhancing_since = 0.0
            self._enhancing_generation = 0
            self._pending_frame = None
            self._pending_cond.notify_all()
        if loop is not None and not self._stop.is_set() and not loop.is_closed():
            self._spawn_enhance_thread(loop, replace=True)
        self._emit("enhancement_reset")
        return True

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._loop = loop
        self._enhance_fallback = False
        self._consecutive_failures = 0
        self._last_failure_reason = None
        self._last_failure_ts = 0.0
        self._enhancing_since = 0.0
        if self.enhancement_enabled:
            self._spawn_enhance_thread(loop, replace=True)
            if not (
                self._supervisor_thread
                and self._supervisor_thread.is_alive()
            ):
                self._supervisor_thread = threading.Thread(
                    target=self._supervisor_loop,
                    args=(loop,),
                    name="EnhanceSupervisor",
                    daemon=True,
                )
                self._supervisor_thread.start()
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
        if self._supervisor_thread and self._supervisor_thread.is_alive():
            self._supervisor_thread.join(timeout=1.0)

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

    def _publish_fallback_frame(
        self, raw: bytes, loop: asyncio.AbstractEventLoop
    ) -> None:
        """Keep enhanced clients fed with the raw frame after a failure."""
        self.latest_enhanced_frame = raw
        self.latest_enhanced_ts = time.monotonic()
        if self.enhanced_hub is not None and self.enhanced_hub.client_count() > 0:
            self._publish_to(self.enhanced_hub, raw, loop)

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
                    if self.frame_hub.client_count() > 0:
                        self._publish(None, loop)
                    if (
                        self.enhanced_hub is not None
                        and self.enhanced_hub.client_count() > 0
                    ):
                        self._publish_to(self.enhanced_hub, None, loop)
                    self._emit("video_stall", elapsed_s=round(elapsed, 2))
                continue

            if frame is None:
                continue

            last_frame_time = time.monotonic()
            if stall_warned:
                self._emit("video_resumed")
            stall_warned = False
            raw = frame.data
            self.latest_frame = raw
            self.latest_frame_ts = last_frame_time
            if self.recorder.is_recording():
                self.recorder.feed(raw)
            # Only fan out when someone is watching; timestamps, recorder and
            # plugin delivery still update every frame.
            if self.frame_hub.client_count() > 0:
                self._publish(raw, loop)
            if self.enhanced_hub is not None:
                if self.enhancer is None or self._enhance_fallback:
                    self.latest_enhanced_frame = raw
                    self.latest_enhanced_ts = last_frame_time
                    if self.enhanced_hub.client_count() > 0:
                        self._publish_to(self.enhanced_hub, raw, loop)
                elif self.enhanced_hub.client_count() > 0:
                    # Only spend CPU enhancing while a client is watching.
                    self._submit_for_enhancement(raw)
            if self.plugin_sink is not None:
                self.plugin_sink(frame)

    def _supervisor_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Watchdog that turns a hung enhancement call into raw fallback."""
        while not self._stop.wait(0.05):
            if not self.enhancement_enabled or self._enhance_fallback:
                continue
            fallback_frame: bytes | None = None
            timed_out = False
            now = time.monotonic()
            with self._pending_cond:
                started = self._enhancing_since
                if started > 0.0 and now - started > ENHANCE_TIMEOUT_S:
                    self._enhance_fallback = True
                    self.enhance_timeout_total += 1
                    self._last_failure_reason = "timeout"
                    self._last_failure_ts = now
                    self._enhancing_since = 0.0
                    self._pending_frame = None
                    fallback_frame = self.latest_frame
                    timed_out = True
            if not timed_out:
                continue
            logger.warning(
                "[video] enhancement timed out after %.1fs — falling back to raw display",
                ENHANCE_TIMEOUT_S,
            )
            self._emit(
                "enhancement_timeout",
                timeout_s=ENHANCE_TIMEOUT_S,
                total=self.enhance_timeout_total,
            )
            self._emit(
                "enhancement_fallback",
                failures=self._consecutive_failures,
                reason="timeout",
            )
            if fallback_frame is not None:
                self._publish_fallback_frame(fallback_frame, loop)

    def _enhance_loop(
        self, loop: asyncio.AbstractEventLoop, generation: int | None = None
    ) -> None:
        assert self.enhancer is not None
        assert self.enhanced_hub is not None
        gen = self._enhance_generation if generation is None else generation
        failure_logged = False
        while not self._stop.is_set() and gen == self._enhance_generation:
            with self._pending_cond:
                while (
                    self._pending_frame is None
                    and not self._stop.is_set()
                    and gen == self._enhance_generation
                ):
                    self._pending_cond.wait(timeout=0.25)
                if self._stop.is_set() or gen != self._enhance_generation:
                    return
                raw = self._pending_frame
                self._pending_frame = None
                if raw is None or self._enhance_fallback:
                    # Once fallen back, raw frames are published directly by
                    # the frame pump; drop any frame that raced with fallback.
                    continue
                self._enhancing_since = time.monotonic()
                self._enhancing_generation = gen
            start = time.perf_counter()
            try:
                enhanced = self.enhancer.enhance_jpeg(raw)
            except Exception as exc:
                if gen != self._enhance_generation:
                    return
                trigger_fallback = False
                with self._pending_cond:
                    if gen != self._enhance_generation:
                        return
                    if self._enhancing_generation == gen:
                        self._enhancing_since = 0.0
                    self.failed_total += 1
                    self._consecutive_failures += 1
                    self._last_failure_reason = f"exception:{type(exc).__name__}"
                    self._last_failure_ts = time.monotonic()
                    failures = self._consecutive_failures
                    if (
                        failures >= self.MAX_CONSECUTIVE_FAILURES
                        and not self._enhance_fallback
                    ):
                        self._enhance_fallback = True
                        self._pending_frame = None
                        trigger_fallback = True
                if not failure_logged:
                    failure_logged = True
                    logger.exception(
                        "[video] enhancement failed; passing raw frames through"
                    )
                if trigger_fallback:
                    logger.warning(
                        "[video] enhancement failed %d times in a row — "
                        "falling back to raw display",
                        failures,
                    )
                    self._emit(
                        "enhancement_fallback",
                        failures=failures,
                        reason="exception",
                    )
                # Never leave enhanced clients waiting on a fallback frame.
                self._publish_fallback_frame(raw, loop)
                continue
            end = time.perf_counter()
            with self._pending_cond:
                if gen != self._enhance_generation:
                    return
                if self._enhancing_generation == gen:
                    self._enhancing_since = 0.0
                fallback = self._enhance_fallback
            if fallback:
                # A timeout watchdog took over while this call was running;
                # discard the late result.
                continue
            self._consecutive_failures = 0
            self._last_failure_reason = None
            failure_logged = False
            self.monitor.record(start, end)
            self.processed_total += 1
            self.latest_enhanced_frame = enhanced
            self.latest_enhanced_ts = time.monotonic()
            if self.enhanced_hub.client_count() > 0:
                self._publish_to(self.enhanced_hub, enhanced, loop)
