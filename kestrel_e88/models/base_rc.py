from __future__ import annotations

import math
from abc import ABC, abstractmethod
from typing import Any, ClassVar

from kestrel_e88.models.control_profile import ControlProfile
from kestrel_e88.models.stick_range import StickRange


class BaseRCModel(ABC):
    """Common stick model logic shared by every protocol implementation."""

    STICK_RANGE: ClassVar[StickRange]
    PRESETS: ClassVar[dict[str, ControlProfile]]
    SENSITIVITY_SEQ: ClassVar[list[str]] = ["normal", "precise", "aggressive"]

    def __init__(
        self,
        stick_range: StickRange | None = None,
        profile: str | ControlProfile = "normal",
    ) -> None:
        range_ = stick_range or self.__class__.STICK_RANGE
        if isinstance(profile, str):
            try:
                profile = self.PRESETS[profile]
            except KeyError as exc:
                raise ValueError(f"Unknown profile {profile!r}") from exc

        self.range = range_
        self.strategy: Any = None
        self.min_control_value = float(range_.min_val)
        self.center_value = float(range_.mid_val)
        self.max_control_value = float(range_.max_val)
        # User-tunable extra gain on absolute cyclic/yaw sticks (1.0 = off).
        self.stick_sensitivity = 1.0
        self._apply_profile(profile)

        self.throttle = self.center_value
        self.yaw = self.center_value
        self.pitch = self.center_value
        self.roll = self.center_value
        self.last_throttle_dir = 0
        self.last_yaw_dir = 0
        self.last_pitch_dir = 0
        self.last_roll_dir = 0

    def _apply_profile(self, profile: ControlProfile) -> None:
        half_range = self.max_control_value - self.center_value
        full_range = self.max_control_value - self.min_control_value
        self.profile = profile
        self.accel_rate = profile.accel_ratio * half_range
        self.decel_rate = profile.decel_ratio * half_range
        self.expo_factor = profile.expo_factor
        self.immediate_response = profile.immediate_ratio * full_range
        self.stick_expo = profile.stick_expo
        self.stick_scale = profile.stick_scale

    def set_profile(self, name: str) -> None:
        if name not in self.PRESETS:
            raise ValueError(f"Unknown profile {name!r}")
        self._apply_profile(self.PRESETS[name])

    def set_stick_sensitivity(self, sensitivity: float) -> None:
        """Set the extra absolute-stick cyclic/yaw gain (0.0-1.0, 1 = off)."""
        try:
            value = float(sensitivity)
        except (TypeError, ValueError):
            value = 1.0
        if not math.isfinite(value):
            value = 1.0
        self.stick_sensitivity = max(0.0, min(1.0, value))

    def set_strategy(self, strategy: Any) -> None:
        """Install a control strategy (concrete models keep a ``strategy`` attr)."""
        self.strategy = strategy

    def reset(self) -> None:
        """Return the whole stick model to a neutral, idle state."""
        self.throttle = self.center_value
        self.yaw = self.center_value
        self.pitch = self.center_value
        self.roll = self.center_value
        self.last_throttle_dir = 0
        self.last_yaw_dir = 0
        self.last_pitch_dir = 0
        self.last_roll_dir = 0

    def _scale_normalised(self, value: float) -> float:
        """Map a normalised [-1, +1] input to raw protocol units."""
        value = max(-1.0, min(1.0, value))
        if value >= 0:
            return self.center_value + value * (self.max_control_value - self.center_value)
        return self.center_value + value * (self.center_value - self.min_control_value)

    def update_axes(
        self,
        dt: float,
        throttle_dir: float,
        yaw_dir: float,
        pitch_dir: float,
        roll_dir: float,
    ) -> None:
        """Apply the shared incremental stick logic used by keyboard controls."""
        for attr, direction, boost_enabled in (
            ("throttle", throttle_dir, False),
            ("yaw", yaw_dir, True),
            ("pitch", pitch_dir, True),
            ("roll", roll_dir, True),
        ):
            cur = getattr(self, attr)
            last_dir = getattr(self, f"last_{attr}_dir")
            if direction > 0:
                if boost_enabled and last_dir <= 0:
                    cur += min(self.max_control_value - cur, self.immediate_response)
                dist = self.max_control_value - cur
                accel = self.accel_rate * dt * (
                    1 + self.expo_factor * dist / (self.max_control_value - self.center_value)
                )
                new = min(self.max_control_value, cur + accel)
            elif direction < 0:
                if boost_enabled and last_dir >= 0:
                    cur -= min(cur - self.min_control_value, self.immediate_response)
                dist = cur - self.min_control_value
                accel = self.accel_rate * dt * (
                    1 + self.expo_factor * dist / (self.center_value - self.min_control_value)
                )
                new = max(self.min_control_value, cur - accel)
            else:
                if cur > self.center_value:
                    dist = cur - self.center_value
                    decel = self.decel_rate * dt * (
                        1 + 0.5 * dist / (self.max_control_value - self.center_value)
                    )
                    new = max(self.center_value, cur - decel)
                elif cur < self.center_value:
                    dist = self.center_value - cur
                    decel = self.decel_rate * dt * (
                        1 + 0.5 * dist / (self.center_value - self.min_control_value)
                    )
                    new = min(self.center_value, cur + decel)
                else:
                    new = cur
            setattr(self, attr, new)
            setattr(self, f"last_{attr}_dir", direction)

    @abstractmethod
    def update(self, dt: float, axes: dict[str, float]) -> None:
        raise NotImplementedError

    @abstractmethod
    def takeoff(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def land(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def flip(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def emergency_stop(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def toggle_headless(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def calibrate_gyro(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def get_control_state(self) -> dict[str, float | bool]:
        raise NotImplementedError
