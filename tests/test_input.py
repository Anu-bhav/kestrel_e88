from __future__ import annotations

import pytest

from kestrel_e88.web.input import (
    axes_from_pressed_keys,
    gamepad_axes,
    gamepad_short_label,
    held_throttle_dir,
    is_playstation_gamepad,
    next_gamepad_command,
    next_latched_throttle,
    pick_gamepad,
)


def test_keyboard_axes_and_throttle() -> None:
    assert axes_from_pressed_keys(["w", "d"]) == {"pitch": 1, "roll": 1, "yaw": 0}
    assert axes_from_pressed_keys(["ArrowUp", "ArrowLeft"]) == {
        "pitch": 1,
        "roll": -1,
        "yaw": 0,
    }
    assert held_throttle_dir(["r"]) == 1
    assert held_throttle_dir(["f"]) == -1
    assert held_throttle_dir(["f", "r"]) == 1
    assert next_latched_throttle(0.5, 1, 0.1) == pytest.approx(0.54)
    assert next_latched_throttle(0.5, 0, 0.1) == 0.5


def test_gamepad_axes_and_deadzone() -> None:
    pad = {"axes": [0.54, -0.54, 0.54, -0.54]}
    axes = gamepad_axes(pad)
    assert axes["yaw"] == 0.5
    assert axes["throttle"] == 0.5
    assert axes["roll"] == 0.5
    assert axes["pitch"] == 0.5


def test_gamepad_command_priority_and_edges() -> None:
    pad = {
        "buttons": [{"pressed": False, "value": 0} for _ in range(18)],
    }
    pad["buttons"][1] = {"pressed": True, "value": 1}
    pad["buttons"][2] = {"pressed": True, "value": 1}
    pad["buttons"][3] = {"pressed": True, "value": 1}
    prev: list[bool] = []
    assert next_gamepad_command(pad, prev) == "estop"
    assert next_gamepad_command(pad, prev) is None


def test_prefers_playstation_gamepad() -> None:
    xbox = {"id": "Xbox", "connected": True}
    ps4 = {"id": "Wireless Controller (STANDARD GAMEPAD Vendor: 054c)", "connected": True}
    assert pick_gamepad([xbox, ps4]) is ps4
    assert pick_gamepad([xbox]) is xbox
    assert pick_gamepad([{"id": "x", "connected": False}]) is None


@pytest.mark.parametrize(
    "gamepad_id",
    [
        "Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 09cc)",
        "054c-09cc-Wireless Controller",
        "DualShock 4 Wireless Controller",
        "DualSense Wireless Controller",
    ],
)
def test_playstation_gamepad_labels(gamepad_id: str) -> None:
    assert is_playstation_gamepad(gamepad_id) is True
    assert gamepad_short_label(gamepad_id) == "PS4"


def test_non_playstation_gamepad_label() -> None:
    assert is_playstation_gamepad("Xbox 360 Controller (XInput STANDARD GAMEPAD)") is False
    assert gamepad_short_label("Xbox 360 Controller (XInput STANDARD GAMEPAD)") == "Gamepad"
    assert gamepad_short_label(None) is None
