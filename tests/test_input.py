from __future__ import annotations

import pytest

from kestrel_e88.web.input import (
    PS4_BUTTONS,
    PS4_COMMAND_BUTTONS,
    apply_stick_deadzone,
    axes_from_pressed_keys,
    gamepad_axes,
    gamepad_button_value,
    gamepad_short_label,
    held_throttle_dir,
    is_playstation_gamepad,
    next_gamepad_command,
    next_latched_throttle,
    pick_gamepad,
    touch_axes,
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


def test_r1_arms_and_headless_has_no_pad_button() -> None:
    pad = {
        "buttons": [{"pressed": False, "value": 0} for _ in range(18)],
    }
    pad["buttons"][5] = {"pressed": True, "value": 1}  # R1
    prev: list[bool] = []
    assert next_gamepad_command(pad, prev) == "arm"
    # Held R1 is edge-triggered, not repeated.
    assert next_gamepad_command(pad, prev) is None
    assert "toggle_headless" not in {command for _index, command in PS4_COMMAND_BUTTONS}
    assert dict(PS4_COMMAND_BUTTONS)[PS4_BUTTONS["r1"]] == "arm"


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


def test_custom_key_bindings_and_inversion() -> None:
    bindings = {
        "pitch_up": ["i"],
        "pitch_down": ["k"],
        "roll_left": ["j"],
        "roll_right": ["l"],
        "yaw_left": ["u"],
        "yaw_right": ["o"],
        "throttle_up": ["p"],
        "throttle_down": [";"],
    }
    assert axes_from_pressed_keys(["i", "l"], bindings) == {
        "pitch": 1,
        "roll": 1,
        "yaw": 0,
    }
    # Keys outside the custom bindings no longer control the drone.
    assert axes_from_pressed_keys(["w", "d"], bindings) == {
        "pitch": 0,
        "roll": 0,
        "yaw": 0,
    }
    assert axes_from_pressed_keys(["i"], bindings, invert={"pitch": True})["pitch"] == -1
    assert held_throttle_dir(["p"], bindings) == 1
    assert held_throttle_dir(["p"], bindings, invert=True) == -1
    assert held_throttle_dir([";"], bindings) == -1
    # Case-insensitive single-character keys (normalized by the store).
    assert axes_from_pressed_keys(["I"], bindings)["pitch"] == 1


def test_touch_axes_deadzone_inversion_and_non_finite() -> None:
    touch = {"left_x": 0.54, "left_y": 0.54, "right_x": -0.54, "right_y": 0.0}
    assert touch_axes(touch) == pytest.approx(
        {"yaw": 0.5, "throttle": 0.5, "roll": -0.5, "pitch": 0.0}
    )
    inverted = touch_axes(
        touch, invert={"yaw": True, "throttle": True, "roll": True, "pitch": True}
    )
    assert inverted == pytest.approx(
        {"yaw": -0.5, "throttle": -0.5, "roll": 0.5, "pitch": 0.0}
    )
    # Inside the deadzone maps to neutral; NaN/inf become neutral.
    assert touch_axes({"left_x": 0.05, "right_y": float("nan")}) == {
        "yaw": 0.0,
        "throttle": 0.0,
        "roll": 0.0,
        "pitch": 0.0,
    }
    assert touch_axes({"left_y": float("inf")})["throttle"] == 0.0
    # Works with attribute-based objects (Pydantic TouchState).
    from kestrel_e88.web.schemas import TouchState

    state = TouchState(active=True, left_x=0.54, left_y=-0.54, right_x=0.54, right_y=0.54)
    assert touch_axes(state) == pytest.approx(
        {"yaw": 0.5, "throttle": -0.5, "roll": 0.5, "pitch": 0.5}
    )


def test_deadzone_and_throttle_helpers_are_finite() -> None:
    assert apply_stick_deadzone(float("nan")) == 0.0
    assert apply_stick_deadzone(1.5) == 1.0
    assert apply_stick_deadzone(-1.5) == -1.0
    assert apply_stick_deadzone(0.08, 0.08) == 0.0
    assert apply_stick_deadzone(0.5, 0.0) == 0.5
    assert next_latched_throttle(0.5, 1, 0.25, 0.4) == pytest.approx(0.6)
    assert next_latched_throttle(0.9, 1, 1.0, 0.4) == 1.0
    assert next_latched_throttle(0.1, -1, 1.0, 0.4) == 0.0
    # NaN current is treated as neutral before applying the ramp.
    assert next_latched_throttle(float("nan"), 1, 0.1) == pytest.approx(0.04)
    assert next_latched_throttle(float("nan"), 0, 0.1) == 0.0
    assert next_latched_throttle(0.5, 1, float("nan")) == 0.5
    assert next_latched_throttle(0.5, 1, float("inf")) == 0.5
    assert next_latched_throttle(0.5, 1, -0.1) == 0.5


def test_gamepad_axes_handle_non_finite_values_and_inversion() -> None:
    pad = {"axes": [float("nan"), float("inf"), 1.5, -0.54]}
    axes = gamepad_axes(pad)
    assert axes == pytest.approx(
        {"yaw": 0.0, "throttle": 0.0, "roll": 1.0, "pitch": 0.5}
    )
    inverted = gamepad_axes(
        pad, invert={"yaw": True, "throttle": True, "roll": True, "pitch": True}
    )
    assert inverted == pytest.approx(
        {"yaw": 0.0, "throttle": 0.0, "roll": -1.0, "pitch": -0.5}
    )
    assert gamepad_axes({"axes": ["bad", None]}) == {
        "yaw": 0.0,
        "throttle": 0.0,
        "roll": 0.0,
        "pitch": 0.0,
    }
    assert gamepad_button_value({"buttons": [{"value": float("nan")}]}, 0) == 0.0
    assert gamepad_button_value({"buttons": [{"value": 2.5}]}, 0) == 1.0
    assert gamepad_button_value({"buttons": [{"pressed": True, "value": 0.9}]}, 0) == 0.9
    assert gamepad_button_value({"buttons": []}, 3) == 0.0
