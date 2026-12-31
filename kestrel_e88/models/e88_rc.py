"""RC model for the E88 WiFi_CAM protocol."""

from __future__ import annotations

from typing import ClassVar

from kestrel_e88.control.strategies import ControlStrategy, LatchedThrottleStrategy
from kestrel_e88.models.base_rc import BaseRCModel
from kestrel_e88.models.control_profile import ControlProfile
from kestrel_e88.models.stick_range import StickRange


class E88RcModel(BaseRCModel):
    """Raw stick model centred at 128 with a 50..200 safe range."""

    STICK_RANGE: ClassVar[StickRange] = StickRange(50, 128, 200)

    PRESETS: ClassVar[dict[str, ControlProfile]] = {
        # name        accel decel expo immediate | stick_expo stick_scale
        # Keyboard ramp tuning stays gentle; absolute sticks (gamepad/touch)
        # get a dedicated expo curve and a cyclic/yaw gain cap tuned for
        # indoor flying: even "aggressive" gives up 15% of cyclic/yaw authority
        # at full deflection, and "precise" stays very soft near centre
        # (~3% at quarter stick, ~12% at half, 45% at full).
        "normal": ControlProfile(
            "normal", 0.5, 4.0, 0.2, 0.04, stick_expo=0.65, stick_scale=0.65
        ),
        "precise": ControlProfile(
            "precise", 0.35, 5.0, 0.08, 0.02, stick_expo=0.90, stick_scale=0.45
        ),
        "aggressive": ControlProfile(
            "aggressive", 0.9, 3.0, 0.5, 0.06, stick_expo=0.35, stick_scale=0.85
        ),
    }

    def __init__(self, profile: str | ControlProfile = "precise") -> None:
        super().__init__(stick_range=self.STICK_RANGE, profile=profile)
        self.strategy: ControlStrategy = LatchedThrottleStrategy()
        self.takeoff_flag = False
        self.land_flag = False
        self.stop_flag = False
        self.headless_flag = False
        self.calibration_flag = False
        # Stock-app 0x08 flip/roll stunt flag (pulsed by the protocol adapter).
        self.flip_flag = False
        # Stock-app finetune: raw byte offsets applied to the axis bytes
        # (range ±MAX_FINETUNE_VALUE = ±15, like the original app's trims).
        self.trim_yaw = 0.0
        self.trim_roll = 0.0
        self.trim_pitch = 0.0

    def update(self, dt: float, axes: dict[str, float]) -> None:
        # Model axes stay untrimmed: trims are added by the protocol adapter
        # when encoding the packet. Mutating the stick values here would feed
        # the offset back into ramping strategies and accumulate every tick.
        self.strategy.update(self, dt, axes)

    def set_trims(self, yaw: float, roll: float, pitch: float) -> None:
        """Set raw stick-offset trims (stock app ±15); 0 disables a trim."""
        self.trim_yaw = float(yaw)
        self.trim_roll = float(roll)
        self.trim_pitch = float(pitch)

    def flip(self) -> None:
        self.flip_flag = True

    def set_strategy(self, strategy: ControlStrategy) -> None:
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
