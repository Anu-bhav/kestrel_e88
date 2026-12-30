from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

from kestrel_e88.control.axes import clamp_axis
from kestrel_e88.services.input_config import ACTION_KEYS, normalize_key_name

GAMEPAD_STICK_DEADZONE = 0.08
GAMEPAD_BUTTON_THRESHOLD = 0.5
GAMEPAD_DISCONNECT_GRACE_MS = 500
THROTTLE_RATE = 0.4
TAKEOFF_THROTTLE = 0.5

_ACTION_AXIS: dict[str, tuple[str, int]] = {
    "pitch_up": ("pitch", 1),
    "pitch_down": ("pitch", -1),
    "roll_left": ("roll", -1),
    "roll_right": ("roll", 1),
    "yaw_left": ("yaw", -1),
    "yaw_right": ("yaw", 1),
}
_ACTION_THROTTLE: dict[str, int] = {"throttle_up": 1, "throttle_down": -1}

PS4_BUTTONS: dict[str, int] = {
    "cross": 0,
    "circle": 1,
    "square": 2,
    "triangle": 3,
    "l1": 4,
    "r1": 5,
    "l2": 6,
    "r2": 7,
    "share": 8,
    "options": 9,
    "l3": 10,
    "r3": 11,
    "dpad_up": 12,
    "dpad_down": 13,
    "dpad_left": 14,
    "dpad_right": 15,
    "ps": 16,
    "touchpad": 17,
}

PS4_COMMAND_BUTTONS: tuple[tuple[int, str], ...] = (
    (PS4_BUTTONS["circle"], "estop"),
    (PS4_BUTTONS["square"], "land"),
    (PS4_BUTTONS["triangle"], "takeoff"),
    (PS4_BUTTONS["l1"], "calibrate"),
    (PS4_BUTTONS["r1"], "toggle_headless"),
)


def normalize_key(key: str) -> str:
    return normalize_key_name(key)


def _bindings_or_default(
    key_bindings: Mapping[str, Iterable[str]] | None,
) -> dict[str, list[str]]:
    if key_bindings is None:
        return {action: [normalize_key(k) for k in keys] for action, keys in ACTION_KEYS.items()}
    return {
        action: [normalize_key(str(k)) for k in keys]
        for action, keys in key_bindings.items()
    }


def _action_for_key(key: str, bindings: Mapping[str, list[str]]) -> str | None:
    normalized = normalize_key(key)
    for action, keys in bindings.items():
        if normalized in keys:
            return action
    return None


def held_throttle_dir(
    keys: Iterable[str],
    key_bindings: Mapping[str, Iterable[str]] | None = None,
    *,
    invert: bool = False,
) -> int:
    bindings = _bindings_or_default(key_bindings)
    direction = 0
    for key in keys:
        action = _action_for_key(key, bindings)
        if action in _ACTION_THROTTLE:
            direction = _ACTION_THROTTLE[action] or direction
    if invert:
        direction = -direction
    return direction


def axes_from_pressed_keys(
    keys: Iterable[str],
    key_bindings: Mapping[str, Iterable[str]] | None = None,
    *,
    invert: Mapping[str, bool] | None = None,
) -> dict[str, float]:
    bindings = _bindings_or_default(key_bindings)
    axes: dict[str, float] = {"pitch": 0.0, "roll": 0.0, "yaw": 0.0}
    for key in keys:
        action = _action_for_key(key, bindings)
        if action in _ACTION_AXIS:
            axis, sign = _ACTION_AXIS[action]
            value = float(sign)
            if invert and invert.get(axis):
                value = -value
            axes[axis] = value
    return axes


def next_latched_throttle(
    current: float,
    direction: int,
    dt: float,
    rate: float = THROTTLE_RATE,
) -> float:
    clamped = max(0.0, min(1.0, clamp_axis(current)))
    if direction == 0 or not math.isfinite(dt) or dt <= 0 or not math.isfinite(rate):
        return clamped
    delta = float(direction) * float(rate) * float(dt)
    if not math.isfinite(delta):
        return clamped
    return max(0.0, min(1.0, clamped + delta))


def apply_stick_deadzone(value: float, deadzone: float = GAMEPAD_STICK_DEADZONE) -> float:
    value = clamp_axis(value)
    dz = max(0.0, min(0.99, deadzone))
    magnitude = abs(value)
    if magnitude <= dz:
        return 0.0
    scaled = min(1.0, (magnitude - dz) / (1 - dz))
    return (1 if value >= 0 else -1) * scaled


def _inverted(value: float, axis: str, invert: Mapping[str, bool] | None) -> float:
    if invert and invert.get(axis):
        return -value
    return value


def gamepad_button_value(gamepad: Mapping[str, Any], index: int) -> float:
    buttons = gamepad.get("buttons") or []
    if index >= len(buttons):
        return 0.0
    entry = buttons[index]
    if isinstance(entry, Mapping):
        value = entry.get("value")
        if isinstance(value, (int, float)):
            numeric = float(value)
            if not math.isfinite(numeric):
                return 0.0
            return max(0.0, min(1.0, numeric))
        return 1.0 if entry.get("pressed") else 0.0
    if isinstance(entry, (int, float)):
        numeric = float(entry)
        if not math.isfinite(numeric):
            return 0.0
        return max(0.0, min(1.0, numeric))
    return 0.0


def gamepad_axes(
    gamepad: Mapping[str, Any],
    deadzone: float = GAMEPAD_STICK_DEADZONE,
    *,
    invert: Mapping[str, bool] | None = None,
) -> dict[str, float]:
    axes = gamepad.get("axes") or []

    def axis_at(index: int) -> float:
        if index < len(axes):
            try:
                return clamp_axis(float(axes[index]))
            except (TypeError, ValueError):
                return 0.0
        return 0.0

    return {
        "yaw": _inverted(apply_stick_deadzone(axis_at(0), deadzone), "yaw", invert),
        "throttle": _inverted(
            apply_stick_deadzone(-axis_at(1), deadzone), "throttle", invert
        ),
        "roll": _inverted(apply_stick_deadzone(axis_at(2), deadzone), "roll", invert),
        "pitch": _inverted(apply_stick_deadzone(-axis_at(3), deadzone), "pitch", invert),
    }


def touch_axes(
    touch: Mapping[str, Any] | Any,
    deadzone: float = GAMEPAD_STICK_DEADZONE,
    *,
    invert: Mapping[str, bool] | None = None,
) -> dict[str, float]:
    """Map two virtual pads to yaw/throttle (left) and roll/pitch (right)."""

    def field(name: str) -> float:
        raw = touch.get(name, 0.0) if isinstance(touch, Mapping) else getattr(touch, name, 0.0)
        return clamp_axis(raw)

    return {
        "yaw": _inverted(apply_stick_deadzone(field("left_x"), deadzone), "yaw", invert),
        "throttle": _inverted(
            apply_stick_deadzone(field("left_y"), deadzone), "throttle", invert
        ),
        "roll": _inverted(apply_stick_deadzone(field("right_x"), deadzone), "roll", invert),
        "pitch": _inverted(apply_stick_deadzone(field("right_y"), deadzone), "pitch", invert),
    }


def next_gamepad_command(
    gamepad: Mapping[str, Any],
    prev_buttons: list[bool],
) -> str | None:
    command: str | None = None
    for index, name in PS4_COMMAND_BUTTONS:
        down = gamepad_button_value(gamepad, index) >= GAMEPAD_BUTTON_THRESHOLD
        was = prev_buttons[index] if index < len(prev_buttons) else False
        if index >= len(prev_buttons):
            prev_buttons.extend([False] * (index + 1 - len(prev_buttons)))
        prev_buttons[index] = down
        if down and not was and command is None:
            command = name
    return command


def is_playstation_gamepad(gamepad_id: str | None) -> bool:
    if not gamepad_id:
        return False
    lowered = gamepad_id.lower()
    return any(
        token in lowered
        for token in ("054c", "dualshock", "dualsense", "playstation", "sony")
    )


def pick_gamepad(gamepads: Iterable[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    first: Mapping[str, Any] | None = None
    for pad in gamepads:
        if not pad or pad.get("connected") is False:
            continue
        if is_playstation_gamepad(pad.get("id")):
            return pad
        if first is None:
            first = pad
    return first


def gamepad_short_label(gamepad_id: str | None) -> str | None:
    if not gamepad_id:
        return None
    return "PS4" if is_playstation_gamepad(gamepad_id) else "Gamepad"
