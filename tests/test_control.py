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
    # Absolute sticks (gamepad/touch) get their own curve and gain cap:
    # precise is the most curved and most capped, aggressive the closest to
    # linear full authority.
    assert (
        presets["precise"].stick_expo
        > presets["normal"].stick_expo
        > presets["aggressive"].stick_expo
        >= 0.0
    )
    assert (
        presets["precise"].stick_scale
        < presets["normal"].stick_scale
        < presets["aggressive"].stick_scale
        <= 1.0
    )
    assert presets["precise"].stick_scale <= 0.5
    assert presets["normal"].stick_scale <= 0.7
    assert presets["aggressive"].stick_scale <= 0.9
    assert presets["precise"].stick_expo >= 0.85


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
    # Throttle keeps its full physical range (idle 128, max 200) around the
    # centred hover byte; cyclic sticks are capped by the precise profile's
    # stick_scale (0.45) even at full deflection.
    scale = E88RcModel.PRESETS["precise"].stick_scale
    model.update(0.04, {"throttle": -1.0, "yaw": 1.0, "pitch": -1.0, "roll": -1.0})
    assert model.throttle == 128
    assert scale == pytest.approx(0.45)
    assert model.yaw == pytest.approx(128 + scale * 72)
    assert model.pitch == pytest.approx(128 - scale * 78)
    assert model.roll == pytest.approx(128 - scale * 78)
    model.update(0.04, {"throttle": 1.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    assert model.throttle == 200


def test_direct_strategy_stick_curve_is_gentle_and_profile_ordered() -> None:
    def yaw_byte(profile: str, stick: float) -> float:
        model = E88RcModel(profile=profile)
        model.set_strategy(DirectStrategy())
        model.update(0.04, {"throttle": 0.0, "yaw": stick, "pitch": 0.0, "roll": 0.0})
        return model.yaw

    for stick in (0.25, 0.5, 1.0):
        precise = yaw_byte("precise", stick)
        normal = yaw_byte("normal", stick)
        aggressive = yaw_byte("aggressive", stick)
        assert 128 < precise < normal < aggressive <= 200
    # Half stick in precise must stay clearly below half authority: the
    # profile's expo curve plus scale make small stick movements gentle.
    # Indoor retune: 0.5^1.9 * 0.45 ≈ 0.121.
    half_precise = (yaw_byte("precise", 0.5) - 128) / 72
    assert half_precise < 0.13
    quarter_precise = (yaw_byte("precise", 0.25) - 128) / 72
    assert quarter_precise < 0.04
    # Full deflection is still useful, just capped (0.45 of full authority).
    assert (yaw_byte("precise", 1.0) - 128) / 72 == pytest.approx(0.45)
    # Every profile was reduced for indoor flying: Normal 0.65, Aggressive 0.85.
    assert (yaw_byte("normal", 1.0) - 128) / 72 == pytest.approx(0.65)
    assert (yaw_byte("aggressive", 1.0) - 128) / 72 == pytest.approx(0.85)
    # Throttle keeps full range in every profile.
    for profile in ("precise", "normal", "aggressive"):
        model = E88RcModel(profile=profile)
        model.set_strategy(DirectStrategy())
        model.update(0.04, {"throttle": 1.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
        assert model.throttle == 200


def test_stick_sensitivity_scales_cyclic_and_yaw_only() -> None:
    model = E88RcModel(profile="precise")
    model.set_strategy(DirectStrategy())
    axes = {"throttle": 1.0, "yaw": 1.0, "pitch": -1.0, "roll": 1.0}
    model.set_stick_sensitivity(1.0)
    model.update(0.04, axes)
    full_yaw = model.yaw - 128
    full_pitch = model.pitch - 128
    full_roll = model.roll - 128
    scale = E88RcModel.PRESETS["precise"].stick_scale
    assert full_yaw == pytest.approx(scale * 72)
    assert full_pitch == pytest.approx(-scale * 78)
    assert model.throttle == 200

    model.set_stick_sensitivity(0.5)
    model.update(0.04, axes)
    assert model.yaw - 128 == pytest.approx(full_yaw * 0.5)
    assert model.pitch - 128 == pytest.approx(full_pitch * 0.5)
    assert model.roll - 128 == pytest.approx(full_roll * 0.5)
    # Throttle authority is never clipped by the cyclic/yaw gain.
    assert model.throttle == 200

    # Out-of-range and non-finite values are clamped/ignored defensively.
    model.set_stick_sensitivity(-2.0)
    assert model.stick_sensitivity == 0.0
    model.set_stick_sensitivity(float("nan"))
    assert model.stick_sensitivity == 1.0
    model.set_stick_sensitivity(5.0)
    assert model.stick_sensitivity == 1.0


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
    roll_expected = (
        128 + (0.5 ** (1 + model.stick_expo)) * model.stick_scale * 72
    )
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
