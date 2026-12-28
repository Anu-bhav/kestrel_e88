from __future__ import annotations

import logging
import os
import threading
import time
from typing import Literal

from kestrel_e88.control.strategies import DirectStrategy, LatchedThrottleStrategy
from kestrel_e88.models.base_rc import BaseRCModel

logger = logging.getLogger(__name__)

DEFAULT_CONTROL_RATE_HZ = 25.0
FRONTEND_TIMEOUT_S = 0.5
DEFAULT_SOURCE_TIMEOUT_S = 1.0

ControlMode = Literal["latched", "abs"]


class FlightController:
    """Background 25 Hz control loop with watchdog and command handling."""

    def __init__(
        self,
        model: BaseRCModel,
        protocol,
        update_rate: float = DEFAULT_CONTROL_RATE_HZ,
        frontend_timeout_s: float = FRONTEND_TIMEOUT_S,
        source_timeout_s: float = DEFAULT_SOURCE_TIMEOUT_S,
    ) -> None:
        self.model = model
        self.protocol = protocol
        self.update_interval = 1.0 / update_rate
        self.mode: ControlMode = "latched"
        self.running = True

        self.frontend_timeout_s = frontend_timeout_s
        self.source_timeout_s = max(
            frontend_timeout_s,
            float(os.getenv("CONTROL_FAILSAFE_TIMEOUT_S", source_timeout_s)),
        )
        self.throttle_dir = 0.0
        self.yaw_dir = 0.0
        self.pitch_dir = 0.0
        self.roll_dir = 0.0
        self.last_axes_ts = 0.0
        self.last_control_source = "init"
        self._last_failsafe_log = 0.0
        self._last_log_time = 0.0
        self.log_controls = os.getenv("FLIGHT_LOG_CONTROLS", "true").lower() in {"1", "true", "yes", "on"}

        self.control_thread: threading.Thread | None = None

    def start(self) -> None:
        if self.control_thread and self.control_thread.is_alive():
            return
        self.control_thread = threading.Thread(target=self._control_loop, name="FlightControl", daemon=True)
        self.control_thread.start()

    def stop(self) -> None:
        self.running = False
        if self.control_thread and self.control_thread.is_alive():
            self.control_thread.join(timeout=1.0)
        stop = getattr(self.protocol, "stop", None)
        if callable(stop):
            stop()

    def set_mode(self, mode: ControlMode) -> None:
        """Switch the control strategy and reset the stick model safely."""
        if mode not in {"latched", "abs"}:
            raise ValueError(f"Unsupported control mode: {mode!r}")
        if mode == self.mode:
            return
        self.mode = mode
        self.model.reset()
        self.model.set_strategy(DirectStrategy() if mode == "abs" else LatchedThrottleStrategy())
        self.last_control_source = "mode-switch"
        self.last_axes_ts = time.monotonic()

    def set_axes_from(
        self,
        source: str,
        throttle: float,
        yaw: float,
        pitch: float,
        roll: float,
    ) -> None:
        """Atomically update all four stick axes in the range [-1, +1]."""
        self.throttle_dir = max(-1.0, min(1.0, throttle))
        self.yaw_dir = max(-1.0, min(1.0, yaw))
        self.pitch_dir = max(-1.0, min(1.0, pitch))
        self.roll_dir = max(-1.0, min(1.0, roll))
        if self.mode == "abs" and not isinstance(self.model.strategy, DirectStrategy):
            # Fresh gamepad input re-enables the absolute mapping after a
            # failsafe/command neutralised the controls.
            self.model.set_strategy(DirectStrategy())
        self.last_control_source = source
        self.last_axes_ts = time.monotonic()

    def reset_controls(self) -> None:
        """Neutralise the model and axes, used on loss of input or commands."""
        self.throttle_dir = 0.0
        self.yaw_dir = 0.0
        self.pitch_dir = 0.0
        self.roll_dir = 0.0
        self.model.reset()
        if self.mode == "abs":
            # In abs mode neutral axes mean mid-stick (hover). On failsafe or
            # after a command, use the latched idle mapping until fresh input
            # arrives so a lost client cannot keep commanding hover throttle.
            self.model.set_strategy(LatchedThrottleStrategy())
        self.last_control_source = "failsafe"
        self.last_axes_ts = time.monotonic()

    def command(self, name: str) -> None:
        """Trigger a one-shot command with safe stick/throttle state."""
        if name == "takeoff":
            # Keyboard (latched) mode uses throttle 0.5 -> hover.
            # Gamepad (abs) mode uses throttle 0 -> mid-stick hover.
            hover_throttle = 0.5 if self.mode == "latched" else 0.0
            self.set_axes_from("ui", hover_throttle, 0.0, 0.0, 0.0)
            self.model.takeoff()
        elif name == "land":
            self.reset_controls()
            self.model.land()
        elif name == "estop":
            self.reset_controls()
            self.model.emergency_stop()
        elif name == "calibrate":
            self.reset_controls()
            self.model.calibrate_gyro()
        elif name == "toggle_headless":
            self.model.toggle_headless()
        else:
            raise ValueError(f"Unknown command: {name!r}")

    def _timeout_for(self, source: str) -> float:
        return self.frontend_timeout_s if source in {"frontend", "ui"} else self.source_timeout_s

    def _control_loop(self) -> None:
        previous = time.monotonic()
        while self.running:
            now = time.monotonic()
            dt = now - previous
            previous = now

            if (
                self.last_control_source not in {"failsafe", "init"}
                and self.last_axes_ts > 0.0
                and now - self.last_axes_ts > self._timeout_for(self.last_control_source)
            ):
                self.reset_controls()
                if now - self._last_failsafe_log >= 5.0:
                    self._last_failsafe_log = now
                    logger.warning(
                        "[RC] %s input timeout (%.1fs) - axes neutralised",
                        self.last_control_source,
                        self._timeout_for(self.last_control_source),
                    )

            self.model.update(
                dt,
                {
                    "throttle": self.throttle_dir,
                    "yaw": self.yaw_dir,
                    "pitch": self.pitch_dir,
                    "roll": self.roll_dir,
                },
            )

            try:
                packet = self.protocol.build_control_packet(self.model)
                self.protocol.send_control_packet(packet)
            except Exception:  # pragma: no cover - transport hiccup
                logger.debug("[RC] control packet send failed", exc_info=True)

            time.sleep(self.update_interval)

            if self.log_controls and now - self._last_log_time >= 0.5:
                self._last_log_time = now
                try:
                    state = self.model.get_control_state()
                    logger.debug(
                        "[RC-Loop] src=%-8s T=%+.2f Y=%+.2f P=%+.2f R=%+.2f | raw=%s",
                        self.last_control_source,
                        self.throttle_dir,
                        self.yaw_dir,
                        self.pitch_dir,
                        self.roll_dir,
                        state,
                    )
                except Exception:  # pragma: no cover - logging only
                    logger.debug("[RC-Loop] state log failed", exc_info=True)
