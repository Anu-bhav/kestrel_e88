from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Protocol

from kestrel_e88.control.axes import clamp_axis

if TYPE_CHECKING:  # pragma: no cover - import cycle guard
    from kestrel_e88.models.base_rc import BaseRCModel


class SupportsModel(Protocol):
    """Minimal protocol used by the control strategies."""

    accel_rate: float
    decel_rate: float
    expo_factor: float
    immediate_response: float
    min_control_value: float
    center_value: float
    max_control_value: float
    stick_expo: float
    stick_scale: float
    stick_sensitivity: float


class ControlStrategy(ABC):
    """Maps user intent to raw stick values inside the RC model."""

    @abstractmethod
    def update(self, model: BaseRCModel, dt: float, axes: dict[str, float]) -> None:
        raise NotImplementedError


class IncrementalStrategy(ControlStrategy):
    """Discrete keyboard input: each axis ramps while held and springs back."""

    def update(self, model: BaseRCModel, dt: float, axes: dict[str, float]) -> None:
        model.update_axes(
            dt,
            clamp_axis(axes.get("throttle", 0.0)),
            clamp_axis(axes.get("yaw", 0.0)),
            clamp_axis(axes.get("pitch", 0.0)),
            clamp_axis(axes.get("roll", 0.0)),
        )


class DirectStrategy(ControlStrategy):
    """Absolute stick mapping for the gamepad/touch controls.

    The throttle stick is spring-centred, so 0 means mid-stick (hover),
    -1 means idle and +1 means full. Throttle is mapped to 0..1 before
    scaling so the E88 adapter's 128..200 -> 0..255 mapping puts a centred
    stick on protocol byte 128 (hover) instead of idle 0.

    Every pilot axis is shaped around its neutral centre with the profile's
    ``stick_expo`` curve; cyclic/yaw sticks are additionally capped by
    ``stick_scale`` and the persisted user ``stick_sensitivity`` so small
    stick movements stay gentle. Throttle always retains its full range.
    Autopilot plugins use ``DirectStrategy(shaped=False)`` so their normalised
    manoeuvre amplitudes are not distorted by pilot stick tuning (they keep
    the legacy ``expo_factor`` cyclic/yaw curve and full authority).
    """

    def __init__(self, *, shaped: bool = True) -> None:
        self.shaped = shaped

    def update(self, model: BaseRCModel, dt: float, axes: dict[str, float]) -> None:
        del dt  # direct mapping is stateless
        expo = model.stick_expo if self.shaped else model.expo_factor
        scale = (
            model.stick_scale * model.stick_sensitivity if self.shaped else 1.0
        )
        for axis, value in axes.items():
            if axis not in {"throttle", "yaw", "pitch", "roll"}:
                continue
            value = clamp_axis(value)
            sign = 1 if value >= 0 else -1
            magnitude = abs(value)
            if expo:
                magnitude = magnitude ** (1 + expo)
            if axis == "throttle":
                value = (sign * magnitude + 1.0) / 2.0
            else:
                value = sign * magnitude * scale
            setattr(model, axis, model._scale_normalised(value))


class LatchedThrottleStrategy(ControlStrategy):
    """Latched throttle plus incremental self-centering cyclic / yaw.

    Throttle changes are smoothed through the model's accel/decel profile,
    with an immediate_response boost on direction change so a key press
    clears the drone's stick deadzone without jumping to full throttle.
    """

    def __init__(self) -> None:
        self._last_throttle_dir = 0

    def update(self, model: BaseRCModel, dt: float, axes: dict[str, float]) -> None:
        saved_throttle = model.throttle
        model.update_axes(
            dt,
            0.0,
            clamp_axis(axes.get("yaw", 0.0)),
            clamp_axis(axes.get("pitch", 0.0)),
            clamp_axis(axes.get("roll", 0.0)),
        )
        model.throttle = saved_throttle

        target_value = clamp_axis(axes.get("throttle", 0.0))
        target_raw = model._scale_normalised(target_value)
        current = model.throttle
        if current == target_raw:
            return

        direction = 1 if target_raw > current else -1
        if direction != self._last_throttle_dir:
            boost = min(abs(target_raw - current), model.immediate_response)
            current = max(
                model.min_control_value,
                min(model.max_control_value, current + boost * direction),
            )
            self._last_throttle_dir = direction

        if target_raw > current:
            accel = model.accel_rate * dt * (
                1
                + model.expo_factor
                * (target_raw - current)
                / (model.max_control_value - model.center_value)
            )
            current = min(target_raw, current + accel)
        elif target_raw < current:
            decel = model.decel_rate * dt * (
                1
                + model.expo_factor
                * (current - target_raw)
                / (model.center_value - model.min_control_value)
            )
            current = max(target_raw, current - decel)
        model.throttle = current
