from __future__ import annotations

import time

import pytest

from kestrel_e88.control.flight_controller import FlightController
from kestrel_e88.control.strategies import DirectStrategy, LatchedThrottleStrategy
from kestrel_e88.models.e88_rc import E88RcModel


class CaptureAdapter:
    def __init__(self) -> None:
        self.sent: list[bytes] = []

    def build_control_packet(self, model) -> bytes:
        return bytes(8)

    def send_control_packet(self, packet: bytes) -> None:
        self.sent.append(packet)

    def stop(self) -> None:
        return None


def test_default_profile_is_precise_and_presets_are_gentle() -> None:
    model = E88RcModel()
    assert model.profile.name == "precise"
    presets = E88RcModel.PRESETS
    assert (
        presets["precise"].accel_ratio
        < presets["normal"].accel_ratio
        < presets["aggressive"].accel_ratio
    )
    assert (
        presets["precise"].expo_factor
        < presets["normal"].expo_factor
        < presets["aggressive"].expo_factor
    )
    assert (
        presets["precise"].immediate_ratio
        < presets["normal"].immediate_ratio
        < presets["aggressive"].immediate_ratio
    )
    # Tuned down for small-room flying.
    assert presets["precise"].accel_ratio <= 0.45
    assert presets["normal"].accel_ratio <= 0.7
    assert presets["aggressive"].accel_ratio <= 1.1
    # Decel stays high so sticks still spring back promptly on release.
    assert presets["precise"].decel_ratio >= 5.0
    assert presets["normal"].decel_ratio >= 4.0
    assert presets["aggressive"].decel_ratio >= 3.0


def test_latched_throttle_ramps_and_holds() -> None:
    model = E88RcModel()
    model.set_strategy(LatchedThrottleStrategy())
    model.update(0.04, {"throttle": 0.5, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    assert 128 < model.throttle < 200
    # With lower acceleration, needs more iterations to reach hover
    for _ in range(80):
        model.update(0.04, {"throttle": 0.5, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    assert model.throttle >= 155  # close to hover position
    model.update(0.04, {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    for _ in range(60):
        model.update(0.04, {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    assert model.throttle <= 130  # near idle (128)


def test_direct_strategy_maps_throttle_and_cyclic() -> None:
    model = E88RcModel()
    model.set_strategy(DirectStrategy())
    model.update(0.04, {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    assert model.throttle == 164
    model.update(0.04, {"throttle": -1.0, "yaw": 1.0, "pitch": -1.0, "roll": -1.0})
    assert model.throttle == 128
    assert model.yaw == 200
    assert model.pitch == 50
    assert model.roll == 50


def test_controller_mode_switch_resets_model() -> None:
    model = E88RcModel()
    controller = FlightController(model, CaptureAdapter())
    controller.set_mode("abs")
    assert isinstance(model.strategy, DirectStrategy)
    model.update(0.04, {"throttle": 1.0, "yaw": 1.0, "pitch": 1.0, "roll": 1.0})
    controller.set_mode("latched")
    assert model.throttle == 128
    assert model.yaw == 128
    assert model.pitch == 128
    assert model.roll == 128


def test_takeoff_uses_mode_specific_hover_throttle() -> None:
    model = E88RcModel()
    adapter = CaptureAdapter()
    controller = FlightController(model, adapter)
    with pytest.raises(RuntimeError, match="disarmed"):
        controller.command("takeoff")
    controller.arm()
    controller.command("takeoff")
    assert model.takeoff_flag is True
    assert controller.throttle_dir == 0.5

    controller.set_mode("abs")
    controller.command("takeoff")
    assert model.takeoff_flag is True
    assert controller.throttle_dir == 0.0


def test_land_and_estop_reset_controls() -> None:
    model = E88RcModel()
    controller = FlightController(model, CaptureAdapter())
    controller.arm()
    assert controller.set_axes_from("ui", 1.0, 1.0, 1.0, 1.0) is True
    controller.command("land")
    assert model.throttle == 128
    assert model.yaw == 128
    assert model.pitch == 128
    assert model.roll == 128
    assert model.land_flag is True
    assert controller.armed is False

    controller.arm()
    controller.set_axes_from("ui", 1.0, 1.0, 1.0, 1.0)
    controller.command("estop")
    assert model.throttle == 128
    assert model.stop_flag is True
    assert controller.armed is False


def test_abs_failsafe_falls_back_to_idle_not_hover() -> None:
    model = E88RcModel()
    controller = FlightController(model, CaptureAdapter())
    controller.arm()
    controller.set_mode("abs")
    controller.set_axes_from("ui", 0.0, 0.0, 0.0, 0.5)
    model.update(0.04, {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.5})
    assert model.throttle == 164  # gamepad centre = hover
    roll_expected = 128 + (0.5 ** (1 + model.expo_factor)) * 72
    assert model.roll == pytest.approx(roll_expected, abs=1e-6)

    controller.reset_controls()
    for _ in range(5):
        model.update(0.04, {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    assert model.throttle == 128  # idle, not hover
    assert model.roll == 128
    assert controller.mode == "abs"
    assert controller.armed is False

    # Fresh gamepad input after re-arming restores direct absolute mapping.
    controller.arm()
    controller.set_axes_from("ui", 0.0, 0.0, 0.0, 0.5)
    model.update(0.04, {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.5})
    assert isinstance(model.strategy, DirectStrategy)
    assert model.throttle == 164
    assert model.roll == pytest.approx(roll_expected, abs=1e-6)


def test_controller_failsafe_neutralises_sticks() -> None:
    model = E88RcModel()
    adapter = CaptureAdapter()
    controller = FlightController(model, adapter)
    controller.arm()
    controller.start()
    try:
        controller.set_axes_from("ui", 1.0, 1.0, 1.0, 1.0)
        time.sleep(0.2)
        assert model.throttle > 128
        time.sleep(0.6)
        assert controller.last_control_source == "failsafe"
        assert model.throttle == 128
        assert model.yaw == 128
        assert controller.armed is False
    finally:
        controller.stop()
