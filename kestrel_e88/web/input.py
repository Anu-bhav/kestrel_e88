from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

GAMEPAD_STICK_DEADZONE = 0.08
GAMEPAD_BUTTON_THRESHOLD = 0.5
GAMEPAD_DISCONNECT_GRACE_MS = 500
THROTTLE_RATE = 0.4
TAKEOFF_THROTTLE = 0.5

KEY_AXIS_MAP: dict[str, tuple[str, int]] = {
    "w": ("pitch", 1),
    "ArrowUp": ("pitch", 1),
    "s": ("pitch", -1),
    "ArrowDown": ("pitch", -1),
    "a": ("roll", -1),
    "ArrowLeft": ("roll", -1),
    "d": ("roll", 1),
    "ArrowRight": ("roll", 1),
    "q": ("yaw", -1),
    "e": ("yaw", 1),
}

THROTTLE_KEY_DIR: dict[str, int] = {"r": 1, "f": -1}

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
    return key.lower() if len(key) == 1 else key


def is_throttle_key(key: str) -> bool:
    return normalize_key(key) in THROTTLE_KEY_DIR


def throttle_key_dir(key: str) -> int:
    return THROTTLE_KEY_DIR.get(normalize_key(key), 0)


def held_throttle_dir(keys: Iterable[str]) -> int:
    direction = 0
    for key in keys:
        direction = throttle_key_dir(key) or direction
    return direction


def axes_from_pressed_keys(keys: Iterable[str]) -> dict[str, float]:
    axes: dict[str, float] = {"pitch": 0.0, "roll": 0.0, "yaw": 0.0}
    for key in keys:
        mapping = KEY_AXIS_MAP.get(normalize_key(key))
        if mapping is not None:
            axes[mapping[0]] = float(mapping[1])
    return axes


def next_latched_throttle(
    current: float,
    direction: int,
    dt: float,
    rate: float = THROTTLE_RATE,
) -> float:
    clamped = max(0.0, min(1.0, current))
    if direction == 0:
        return clamped
    return max(0.0, min(1.0, clamped + direction * rate * dt))


def send_mode_for(mode: str, throttle_mode: str) -> str:
    if mode == "inc" and throttle_mode == "latched":
        return "latched"
    return mode


def clamp_axis(value: float) -> float:
    if value != value or value in (float("inf"), float("-inf")):
        return 0.0
    return max(-1.0, min(1.0, value))


def apply_stick_deadzone(value: float, deadzone: float = GAMEPAD_STICK_DEADZONE) -> float:
    value = clamp_axis(value)
    dz = max(0.0, min(0.99, deadzone))
    magnitude = abs(value)
    if magnitude <= dz:
        return 0.0
    scaled = min(1.0, (magnitude - dz) / (1 - dz))
    return (1 if value >= 0 else -1) * scaled


def gamepad_button_value(gamepad: Mapping[str, Any], index: int) -> float:
    buttons = gamepad.get("buttons") or []
    if index >= len(buttons):
        return 0.0
    entry = buttons[index]
    if isinstance(entry, Mapping):
        value = entry.get("value")
        if isinstance(value, (int, float)):
            return max(0.0, min(1.0, float(value)))
        return 1.0 if entry.get("pressed") else 0.0
    if isinstance(entry, (int, float)):
        return max(0.0, min(1.0, float(entry)))
    return 0.0


def gamepad_axes(gamepad: Mapping[str, Any]) -> dict[str, float]:
    axes = gamepad.get("axes") or []

    def axis_at(index: int) -> float:
        if index < len(axes):
            try:
                return float(axes[index])
            except (TypeError, ValueError):
                return 0.0
        return 0.0

    return {
        "yaw": apply_stick_deadzone(axis_at(0)),
        "throttle": apply_stick_deadzone(-axis_at(1)),
        "roll": apply_stick_deadzone(axis_at(2)),
        "pitch": apply_stick_deadzone(-axis_at(3)),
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
    return any(token in lowered for token in ("054c", "dualshock", "dualsense", "playstation", "sony"))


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
