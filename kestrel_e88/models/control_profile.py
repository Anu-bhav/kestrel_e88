from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ControlProfile:
    """Profile parameters expressed as ratios of the stick range.

    accel_ratio: fraction of half-range per second
    decel_ratio: fraction of half-range per second
    expo_factor: dimensionless keyboard ramp shaping factor
    immediate_ratio: fraction of full range for a one-shot key-press boost
    stick_expo: absolute-stick response curve offset (output = |v|^(1+stick_expo))
    stick_scale: full-deflection cyclic/yaw gain (1.0 = full stick authority)
    """

    name: str
    accel_ratio: float
    decel_ratio: float
    expo_factor: float = 0.0
    immediate_ratio: float = 0.0
    stick_expo: float = 0.0
    stick_scale: float = 1.0
