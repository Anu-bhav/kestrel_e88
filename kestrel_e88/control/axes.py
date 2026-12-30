"""Shared, finite axis clamping helpers."""

from __future__ import annotations

import math
from typing import Any


def clamp_axis(value: Any, default: float = 0.0) -> float:
    """Convert *value* to a finite float clamped to ``[-1, 1]``.

    Non-numeric, NaN and infinite inputs return ``default`` (neutral by
    default) instead of leaking a full-scale stick deflection.
    """
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(numeric):
        return default
    return max(-1.0, min(1.0, numeric))
