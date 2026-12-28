from __future__ import annotations

import logging
import os
import queue
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Iterator

from kestrel_e88.control.flight_controller import FlightController
from kestrel_e88.control.strategies import DirectStrategy

logger = logging.getLogger(__name__)


class Plugin(ABC):
    """Base class for all runtime plug-ins."""

    def __init__(
        self,
        name: str,
        flight_controller: FlightController,
        frame_source: Iterator[object],
        overlay_queue: queue.Queue | None = None,
    ) -> None:
        self.name = name
        self.fc = flight_controller
        self.frames = frame_source
        self.overlays = overlay_queue
        self.running = False
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        self._on_start()
        self._thread = threading.Thread(target=self._run_guarded, name=self.name, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if not self.running:
            return
        self.running = False
        self._on_stop()
        if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.0)

    def _run_guarded(self) -> None:
        try:
            self._run()
        finally:
            self.stop()

    def _on_start(self) -> None:  # noqa: B027 - optional hook, no-op by default
        """Optional hook run before the plugin thread starts."""

    def _on_stop(self) -> None:  # noqa: B027 - optional hook, no-op by default
        """Optional hook run when the plugin is asked to stop."""

    @abstractmethod
    def _run(self) -> None:
        raise NotImplementedError


class PluginManager:
    """Runs a single plug-in at a time and owns its frame/overlay queues."""

    def __init__(
        self,
        flight_controller: FlightController,
        frame_queue: queue.Queue,
        overlay_queue: queue.Queue,
        plugins: dict[str, type[Plugin]],
    ) -> None:
        self.fc = flight_controller
        self.frame_queue = frame_queue
        self.overlay_queue = overlay_queue
        self.registry = plugins
        self.pool: dict[str, Plugin] = {}
        self._stop_events: dict[str, threading.Event] = {}

    def available(self) -> list[str]:
        return list(self.registry)

    def running(self) -> list[str]:
        return list(self.pool)

    def clear_overlays(self) -> None:
        try:
            self.overlay_queue.put_nowait([])
        except Exception:
            logger.debug("[plugins] failed to clear overlays", exc_info=True)

    def start(self, name: str) -> bool:
        if name not in self.registry:
            raise ValueError(f"Unknown plugin: {name}")
        if name in self.pool:
            return False
        logger.info("[plugins] starting %s", name)
        stop_event = threading.Event()
        self._stop_events[name] = stop_event

        def frame_iterator() -> Iterator[object]:
            while not stop_event.is_set():
                try:
                    yield self.frame_queue.get(timeout=0.2)
                except queue.Empty:
                    continue

        try:
            instance = self.registry[name](
                name=name,
                flight_controller=self.fc,
                frame_source=frame_iterator(),
                overlay_queue=self.overlay_queue,
            )
            instance.start()
            self.pool[name] = instance
            return True
        except Exception:
            self._stop_events.pop(name, None)
            logger.exception("[plugins] failed to start %s", name)
            raise

    def stop(self, name: str) -> bool:
        if name not in self.registry:
            raise ValueError(f"Unknown plugin: {name}")
        instance = self.pool.pop(name, None)
        if instance is None:
            return False
        logger.info("[plugins] stopping %s", name)
        stop_event = self._stop_events.pop(name, None)
        if stop_event is not None:
            stop_event.set()
        instance.stop()
        if not self.pool:
            self.clear_overlays()
        return True

    def stop_all(self) -> None:
        for name in list(self.pool):
            self.stop(name)


class _ManeuverMixin:
    """Shared start/stop plumbing for open-loop maneuver plug-ins.

    Attributes ``fc``, ``name`` and ``running`` are provided by ``Plugin``
    via the MRO; they are declared here only for type checkers.
    """

    RATE_HZ = 30.0

    fc: FlightController
    name: str
    running: bool

    def _on_start(self) -> None:
        self._prev_strategy = getattr(self.fc.model, "strategy", None)
        self.fc.model.set_strategy(DirectStrategy())

    def _on_stop(self) -> None:
        try:
            self.fc.set_axes_from(self.name, 0.0, 0.0, 0.0, 0.0)
        except Exception:
            logger.debug("[plugins] failed to neutralise axes", exc_info=True)
        if getattr(self, "_prev_strategy", None) is not None:
            self.fc.model.set_strategy(self._prev_strategy)

    def _hold(
        self,
        throttle: float,
        yaw: float,
        pitch: float,
        roll: float,
        seconds: float,
    ) -> None:
        interval = 1.0 / self.RATE_HZ
        deadline = time.monotonic() + seconds
        while self.running and time.monotonic() < deadline:
            self.fc.set_axes_from(self.name, throttle, yaw, pitch, roll)
            time.sleep(interval)


class CircleManeuverPlugin(_ManeuverMixin, Plugin):
    """Fly a shallow forward-and-turn circle for a fixed duration."""

    def _run(self) -> None:
        duration = _env_float("AUTOPILOT_CIRCLE_DURATION_S", 12.0)
        forward = _env_float("AUTOPILOT_CIRCLE_FORWARD", 0.25)
        yaw = _env_float("AUTOPILOT_CIRCLE_YAW", 0.15)
        self._hold(0.0, yaw, forward, 0.0, duration)


class SquareManeuverPlugin(_ManeuverMixin, Plugin):
    """Fly four forward legs with ~90-degree turns between them."""

    def _run(self) -> None:
        leg_seconds = _env_float("AUTOPILOT_SQUARE_LEG_S", 2.0)
        turn_seconds = _env_float("AUTOPILOT_SQUARE_TURN_S", 1.0)
        speed = _env_float("AUTOPILOT_SQUARE_SPEED", 0.30)
        yaw_speed = _env_float("AUTOPILOT_SQUARE_YAW_SPEED", 0.6)
        for _ in range(4):
            if not self.running:
                return
            self._hold(0.0, 0.0, speed, 0.0, leg_seconds)
            if not self.running:
                return
            self._hold(0.0, yaw_speed, 0.0, 0.0, turn_seconds)


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


PLUGIN_REGISTRY: dict[str, type[Plugin]] = {
    cls.__name__: cls
    for cls in (CircleManeuverPlugin, SquareManeuverPlugin)
}
