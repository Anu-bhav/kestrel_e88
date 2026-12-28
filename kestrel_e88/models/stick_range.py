from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StickRange:
    """Drone-specific raw protocol limits."""

    min_val: float
    mid_val: float
    max_val: float
