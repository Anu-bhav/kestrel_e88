from __future__ import annotations

import contextlib
import logging
import queue
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from typing import Any

from kestrel_e88.config import PluginSettings
from kestrel_e88.control.flight_controller import FlightController

logger = logging.getLogger(__name__)

EventSink = Callable[..., None]
PreflightHook = Callable[[], dict[str, Any]]
AbortHook = Callable[[str], str | None]


class Plugin(ABC):
    """Base class for all runtime plug-ins.

    Plugins speak in normalised stick axes only (never protocol bytes); the
    controller owns strategy/protocol mapping and the manager owns the safety
    envelope (preflight, countdown, abort on stale video/owner change).
    """

    def __init__(
        self,
        name: str,
        flight_controller: FlightController,
        frame_source: Iterator[object],
        *,
        settings: PluginSettings | None = None,
        on_complete: Callable[[str, Plugin], None] | None = None,
        event_sink: EventSink | None = None,
        abort_check: Callable[[], str | None] | None = None,
    ) -> None:
        self.name = name
        self.source = f"plugin:{name}"
        self.fc = flight_controller
        self.frames = frame_source
        self.settings = settings or PluginSettings()
        self._on_complete = on_complete
        self._event_sink = event_sink
        self._abort_check = abort_check
        self.abort_reason: str | None = None
        self.running = False
        self.phase = "idle"
        self._countdown_deadline = 0.0
        self._thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._stopped = False

    def countdown_remaining_s(self) -> float:
        if self.phase != "countdown" or self._countdown_deadline <= 0.0:
            return 0.0
        return max(0.0, self._countdown_deadline - time.monotonic())

    def _emit(self, event: str, **fields: object) -> None:
        sink = self._event_sink
        if sink is None:
            return
        try:
            sink(event, plugin=self.name, **fields)
        except Exception:  # pragma: no cover - diagnostics only
            logger.debug("[plugins] event sink failed", exc_info=True)

    def check_abort(self) -> bool:
        """Return False (and latch ``abort_reason``) when the envelope aborts."""
        if not self.running:
            return False
        hook = self._abort_check
        if hook is None:
            return True
        try:
            reason = hook()
        except Exception:
            logger.exception("[plugins] %s abort check failed", self.name)
            reason = "abort_check_failed"
        if reason:
            self.abort_reason = reason
            self.running = False
            logger.warning("[plugins] %s aborted: %s", self.name, reason)
            return False
        return True

    def _countdown(self) -> bool:
        duration = float(getattr(self.settings, "start_countdown_s", 0.0))
        if duration <= 0.0:
            return self.check_abort()
        self._countdown_deadline = time.monotonic() + duration
        self.phase = "countdown"
        self._emit("plugin_countdown", duration_s=duration)
        deadline = self._countdown_deadline
        try:
            while self.running and time.monotonic() < deadline:
                if not self.check_abort():
                    return False
                time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
            if not self.running:
                return False
            return self.check_abort()
        finally:
            self._countdown_deadline = 0.0

    def start(self) -> None:
        with self._state_lock:
            if self.running:
                return
            self.running = True
            self._stopped = False
        self._on_start()
        self._thread = threading.Thread(target=self._run_guarded, name=self.name, daemon=True)
        self._thread.start()

    def stop(self, *, wait: bool = True) -> None:
        should_cleanup = self._mark_stopped()
        if should_cleanup:
            self._on_stop()
        if (
            wait
            and self._thread
            and self._thread.is_alive()
            and threading.current_thread() is not self._thread
        ):
            self._thread.join(timeout=1.0)

    def _mark_stopped(self) -> bool:
        with self._state_lock:
            if self._stopped:
                self.running = False
                return False
            self._stopped = True
            self.running = False
            return True

    def _run_guarded(self) -> None:
        duration = float(getattr(self.settings, "start_countdown_s", 0.0))
        self.phase = "countdown" if duration > 0.0 else "running"
        try:
            if self._countdown():
                self.phase = "running"
                self._run()
        except Exception:
            logger.exception("[plugins] %s crashed", self.name)
            self.abort_reason = self.abort_reason or "exception"
        finally:
            self.phase = "aborted" if self.abort_reason else "idle"
            should_cleanup = self._mark_stopped()
            if should_cleanup:
                try:
                    self._on_stop()
                except Exception:
                    logger.exception("[plugins] %s stop hook failed", self.name)
            callback = self._on_complete
            if callback is not None:
                try:
                    callback(self.name, self)
                except Exception:
                    logger.exception("[plugins] %s completion callback failed", self.name)

    def _on_start(self) -> None:  # noqa: B027 - optional hook, no-op by default
        """Optional hook run before the plugin thread starts."""

    def _on_stop(self) -> None:
        """Release plugin control once when the plugin stops or completes."""
        try:
            self.fc.end_plugin(self.name)
        except Exception:
            logger.debug("[plugins] failed to end plugin control", exc_info=True)

    @abstractmethod
    def _run(self) -> None:
        raise NotImplementedError


class PluginManager:
    """Runs a single plug-in at a time and owns its latest-only frame queue."""

    def __init__(
        self,
        flight_controller: FlightController,
        frame_queue: queue.Queue,
        plugins: dict[str, type[Plugin]],
        *,
        settings: PluginSettings | None = None,
        event_sink: EventSink | None = None,
        preflight: PreflightHook | None = None,
        abort_check: AbortHook | None = None,
    ) -> None:
        self.fc = flight_controller
        self.frame_queue = frame_queue
        self.registry = plugins
        self.settings = settings or PluginSettings()
        self._event_sink = event_sink
        self._preflight = preflight
        self._abort_hook = abort_check
        self.pool: dict[str, Plugin] = {}
        self._stop_events: dict[str, threading.Event] = {}
        self._lock = threading.RLock()
        self._starting = False
        self._last_abort: dict[str, object] | None = None

    def _emit(self, event: str, **fields: object) -> None:
        sink = self._event_sink
        if sink is None:
            return
        try:
            sink(event, **fields)
        except Exception:  # pragma: no cover - diagnostics must never break plugins
            logger.debug("[plugins] event sink failed", exc_info=True)

    def available(self) -> list[str]:
        return list(self.registry)

    def running(self) -> list[str]:
        with self._lock:
            return [name for name, instance in self.pool.items() if instance.running]

    def has_active(self) -> bool:
        with self._lock:
            return bool(self.pool)

    def status(self) -> dict[str, object]:
        """Snapshot for status payloads and the console's plugin line."""
        with self._lock:
            phases = {name: instance.phase for name, instance in self.pool.items()}
            countdowns = {
                name: round(instance.countdown_remaining_s(), 2)
                for name, instance in self.pool.items()
                if instance.phase == "countdown"
            }
            running = [name for name, inst in self.pool.items() if inst.running]
            last_abort = dict(self._last_abort) if self._last_abort else None
        return {
            "available": self.available(),
            "running": running,
            "active": bool(phases),
            "phases": phases,
            "countdown_s": countdowns,
            "last_abort": last_abort,
        }

    def _drain_frames(self) -> None:
        while True:
            try:
                self.frame_queue.get_nowait()
            except queue.Empty:
                return

    def submit_frame(self, frame: object) -> None:
        """Latest-only frame delivery to the active plugin (drop-oldest)."""
        with self._lock:
            if not self.pool:
                return
            self._drain_frames()
            with contextlib.suppress(queue.Full):
                self.frame_queue.put_nowait(frame)

    def _on_complete(self, name: str, instance: Plugin) -> None:
        removed = False
        with self._lock:
            if self.pool.get(name) is instance:
                self.pool.pop(name, None)
                stop_event = self._stop_events.pop(name, None)
                if stop_event is not None:
                    stop_event.set()
                self._drain_frames()
                removed = True
        if removed:
            if instance.abort_reason:
                with self._lock:
                    self._last_abort = {
                        "plugin": name,
                        "reason": instance.abort_reason,
                        "ts": time.time(),
                    }
                self._emit(
                    "plugin_aborted", plugin=name, reason=instance.abort_reason
                )
            self._emit("plugin_complete", plugin=name)

    def _check_preflight(self) -> None:
        hook = self._preflight
        if hook is None:
            return
        result = hook()
        if not result.get("ready", False):
            reasons = result.get("reasons") or ["Preflight failed"]
            raise RuntimeError("Preflight failed: " + "; ".join(str(r) for r in reasons))

    def _abort_reason_for(self, name: str) -> str | None:
        hook = self._abort_hook
        if hook is None:
            return None
        return hook(name)

    def start(self, name: str) -> bool:
        if name not in self.registry:
            raise ValueError(f"Unknown plugin: {name}")
        with self._lock:
            if self.pool or self._starting:
                return False
            self._starting = True
        try:
            # Preflight is evaluated before taking plugin ownership so a
            # stale video feed / neutral-stick failure never grants control.
            try:
                self._check_preflight()
            except Exception:
                self._emit("plugin_start_rejected", plugin=name)
                raise
            with self._lock:
                if self.pool:
                    return False
                stop_event = threading.Event()
                self._drain_frames()
                source = self.fc.begin_plugin(name)
                logger.info("[plugins] starting %s", name)

                def frame_iterator() -> Iterator[object]:
                    while not stop_event.is_set():
                        try:
                            yield self.frame_queue.get(timeout=0.2)
                        except queue.Empty:
                            continue

                def abort_check() -> str | None:
                    return self._abort_reason_for(name)

                instance: Plugin | None = None
                try:
                    instance = self.registry[name](
                        name=name,
                        flight_controller=self.fc,
                        frame_source=frame_iterator(),
                        settings=self.settings,
                        on_complete=self._on_complete,
                        event_sink=self._event_sink,
                        abort_check=abort_check if self._abort_hook is not None else None,
                    )
                    self.pool[name] = instance
                    self._stop_events[name] = stop_event
                    instance.start()
                except Exception:
                    if instance is not None and self.pool.get(name) is instance:
                        self.pool.pop(name, None)
                    self._stop_events.pop(name, None)
                    stop_event.set()
                    self._drain_frames()
                    self.fc.end_plugin(name)
                    logger.exception("[plugins] failed to start %s", name)
                    raise
        finally:
            with self._lock:
                self._starting = False
        self._emit("plugin_start", plugin=name, source=source)
        return True

    def stop(self, name: str) -> bool:
        if name not in self.registry:
            raise ValueError(f"Unknown plugin: {name}")
        with self._lock:
            instance = self.pool.pop(name, None)
            stop_event = self._stop_events.pop(name, None)
            if instance is None:
                return False
            if stop_event is not None:
                stop_event.set()
        logger.info("[plugins] stopping %s", name)
        instance.stop()
        with self._lock:
            self._drain_frames()
        self._emit("plugin_stop", plugin=name)
        return True

    def stop_all(self) -> None:
        for name in list(self.running()):
            self.stop(name)

    def cancel_all(self) -> None:
        """Immediately revoke active plugins without joining their threads.

        Used as the controller's plugin-stop callback from latency-sensitive
        paths (manual input, commands, failsafe): threads observe
        ``running == False`` within one tick and clean themselves up.
        """
        with self._lock:
            items = list(self.pool.items())
            self.pool.clear()
            stop_events = list(self._stop_events.values())
            self._stop_events.clear()
            self._drain_frames()
        for event in stop_events:
            event.set()
        for name, instance in items:
            logger.info("[plugins] cancelling %s", name)
            instance.stop(wait=False)
            self._emit("plugin_stop", plugin=name)


class _ManeuverMixin:
    """Shared start/stop plumbing for open-loop maneuver plug-ins."""

    RATE_HZ = 30.0

    fc: FlightController
    name: str
    source: str
    running: bool
    settings: PluginSettings
    abort_reason: str | None

    def _hold(
        self,
        throttle: float,
        yaw: float,
        pitch: float,
        roll: float,
        seconds: float,
    ) -> None:
        interval = 1.0 / self.RATE_HZ
        now = time.monotonic()
        deadline = now + max(0.0, seconds)
        next_tick = now
        while self.running and time.monotonic() < deadline:
            # Provided by Plugin; accessed via getattr for the mixin pattern.
            check_abort = getattr(self, "check_abort", None)
            if callable(check_abort) and not check_abort():
                return
            accepted = self.fc.set_axes_from(self.source, throttle, yaw, pitch, roll)
            if not accepted:
                self.running = False
                if self.abort_reason is None:
                    self.abort_reason = "input_rejected"
                return
            next_tick += interval
            current = time.monotonic()
            sleep_for = min(next_tick, deadline) - current
            if sleep_for > 0.0:
                time.sleep(sleep_for)
            elif sleep_for < -interval:
                next_tick = current


class CircleManeuverPlugin(_ManeuverMixin, Plugin):
    """Fly a shallow forward-and-turn circle for a fixed duration."""

    def _run(self) -> None:
        s = self.settings
        self._hold(0.0, s.circle_yaw, s.circle_forward, 0.0, s.circle_duration_s)


class SquareManeuverPlugin(_ManeuverMixin, Plugin):
    """Fly four forward legs with ~90-degree turns between them."""

    def _run(self) -> None:
        s = self.settings
        for _ in range(4):
            if not self.running:
                return
            self._hold(0.0, 0.0, s.square_speed, 0.0, s.square_leg_s)
            if not self.running:
                return
            self._hold(0.0, s.square_yaw_speed, 0.0, 0.0, s.square_turn_s)


class TimedHoverPlugin(_ManeuverMixin, Plugin):
    """Hold a steady hover throttle for a bounded duration."""

    def _run(self) -> None:
        s = self.settings
        self._hold(s.hover_throttle, 0.0, 0.0, 0.0, s.hover_duration_s)


class SlowRotatePlugin(_ManeuverMixin, Plugin):
    """Hover while yawing slowly in one direction."""

    def _run(self) -> None:
        s = self.settings
        self._hold(s.hover_throttle, s.rotate_yaw, 0.0, 0.0, s.rotate_duration_s)


class Figure8Plugin(_ManeuverMixin, Plugin):
    """Open-loop figure-eight sweep using forward legs and alternating turns."""

    def _run(self) -> None:
        s = self.settings
        for _ in range(2):
            for yaw in (s.figure8_yaw_speed, -s.figure8_yaw_speed):
                if not self.running:
                    return
                self._hold(0.0, yaw, s.figure8_speed, 0.0, s.figure8_leg_s)
                if not self.running:
                    return
                self._hold(0.0, yaw, 0.0, 0.0, s.figure8_turn_s)


PLUGIN_REGISTRY: dict[str, type[Plugin]] = {
    cls.__name__: cls
    for cls in (
        CircleManeuverPlugin,
        SquareManeuverPlugin,
        TimedHoverPlugin,
        SlowRotatePlugin,
        Figure8Plugin,
    )
}
