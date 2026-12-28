"""RC model for the legacy E88 WiFi_CAM (WiFi_CAM app) protocol."""

from __future__ import annotations

from typing import ClassVar

from kestrel_e88.control.strategies import IncrementalStrategy, LatchedThrottleStrategy
from kestrel_e88.models.base_rc import BaseRCModel
from kestrel_e88.models.control_profile import ControlProfile
from kestrel_e88.models.stick_range import StickRange


class CooingdvRcModel(BaseRCModel):
    """Raw stick model centred at 128 with a 50..200 safe range."""

    STICK_RANGE: ClassVar[StickRange] = StickRange(50, 128, 200)

    PRESETS: ClassVar[dict[str, ControlProfile]] = {
        # name        accel  decel  expo  immediate boost
        # Extra gentler tuning for small-room flying: very slow ramp-up,
        # minimal first-tick boost, low expo for subtle stick response.
        # Decel stays high so sticks spring back promptly.
        "normal": ControlProfile("normal", 0.5, 4.0, 0.2, 0.04),
        "precise": ControlProfile("precise", 0.35, 5.0, 0.08, 0.02),
        "aggressive": ControlProfile("aggressive", 0.9, 3.0, 0.5, 0.06),
    }

    def __init__(self, profile: str | ControlProfile = "precise") -> None:
        super().__init__(stick_range=self.STICK_RANGE, profile=profile)
        self.strategy: LatchedThrottleStrategy | IncrementalStrategy = LatchedThrottleStrategy()
        self.takeoff_flag = False
        self.land_flag = False
        self.stop_flag = False
        self.headless_flag = False
        self.calibration_flag = False

    def update(self, dt: float, axes: dict[str, float]) -> None:
        self.strategy.update(self, dt, axes)

    def set_strategy(self, strategy: LatchedThrottleStrategy | IncrementalStrategy) -> None:
        self.strategy = strategy

    def takeoff(self) -> None:
        self.takeoff_flag = True

    def land(self) -> None:
        self.land_flag = True

    def emergency_stop(self) -> None:
        self.stop_flag = True

    def toggle_headless(self) -> None:
        self.headless_flag = not self.headless_flag

    def calibrate_gyro(self) -> None:
        self.calibration_flag = True

    def get_control_state(self) -> dict[str, float | bool]:
        return {
            "throttle": self.throttle,
            "yaw": self.yaw,
            "pitch": self.pitch,
            "roll": self.roll,
            "headless": self.headless_flag,
        }
