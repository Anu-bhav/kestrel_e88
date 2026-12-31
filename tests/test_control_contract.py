"""Contract tests: ownership policy, touch release and wire-byte goldens."""

from __future__ import annotations

import time

import pytest

from kestrel_e88.control.flight_controller import FlightController
from kestrel_e88.control.strategies import DirectStrategy, LatchedThrottleStrategy
from kestrel_e88.models.e88_rc import E88RcModel
from kestrel_e88.protocol.e88_rc import E88RcProtocolAdapter


class FakeAdapter:
    def __init__(self) -> None:
        self.sent: list[bytes] = []

    def build_control_packet(self, model) -> bytes:
        return bytes(8)

    def send_control_packet(self, packet: bytes) -> bool:
        self.sent.append(packet)
        return True

    def stop(self) -> None:
        return None


def _protocol() -> E88RcProtocolAdapter:
    protocol = E88RcProtocolAdapter(drone_ip="127.0.0.1", control_port=0)
    # These tests inspect armed control frames (disarmed → stock idle snap).
    protocol.set_armed(True)
    return protocol


# ------------------------------------------------------- protocol byte goldens
@pytest.mark.parametrize(
    ("throttle", "expected_raw", "expected_byte"),
    [
        (0.0, 164.0, 128),  # DirectStrategy hover: centred stick → byte 128
        # Precise stick_expo 0.70: 0.5^1.7 ≈ 0.3078 → (1 + 0.3078) / 2 = 0.6539
        # → raw 128 + 0.6539 * 72 = 175.08 → throttle byte round(0.6539 * 255)
        # = 167 (gentler near hover, while full deflection still reaches 255
        # and idle reaches 0).
        (0.5, 175.0803, 167),
        (1.0, 200.0, 255),
        (-1.0, 128.0, 0),
    ],
)
def test_direct_strategy_wire_bytes_golden(
    throttle: float, expected_raw: float, expected_byte: int
) -> None:
    protocol = _protocol()
    try:
        model = E88RcModel()
        model.set_strategy(DirectStrategy())
        model.update(
            0.04,
            {"throttle": throttle, "yaw": 0.0, "pitch": 0.0, "roll": 0.0},
        )
        packet = protocol.build_control_packet(model)
        assert model.throttle == pytest.approx(expected_raw)
        assert packet[0] == 0x66 and packet[7] == 0x99
        assert packet[3] == expected_byte
        # Centred cyclic sticks map to protocol centre 128.
        assert packet[1] == 128 and packet[2] == 128 and packet[4] == 128
    finally:
        protocol.stop()


def test_latched_idle_wire_byte_is_zero() -> None:
    protocol = _protocol()
    try:
        model = E88RcModel()
        model.set_strategy(LatchedThrottleStrategy())
        model.update(
            0.04,
            {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0},
        )
        assert model.throttle == 128
        packet = protocol.build_control_packet(model)
        assert packet[3] == 0
    finally:
        protocol.stop()


# -------------------------------------------------------------- touch release
def _touch_controller(
    protocol: E88RcProtocolAdapter | None = None,
) -> tuple[FlightController, E88RcModel]:
    model = E88RcModel()
    controller = FlightController(
        model, protocol or FakeAdapter(), log_controls=False
    )
    controller.arm(source="ui:t")
    controller.set_mode("touch", source="ui:t")
    assert controller.set_axes_from("ui:t", 0.0, 0.5, 0.0, 0.0) is True
    assert controller.owner_source == "ui:t"
    return controller, model


def test_touch_release_hover_keeps_centred_direct_strategy() -> None:
    protocol = _protocol()
    try:
        controller, model = _touch_controller(protocol)
        assert isinstance(model.strategy, DirectStrategy)
        assert controller.release_source("ui:t", keep_hover=True) is True
        assert controller.owner_source is None
        assert isinstance(model.strategy, DirectStrategy)
        model.update(
            0.04,
            {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0},
        )
        assert model.throttle == 164
        assert model.yaw == 128
        assert protocol.build_control_packet(model)[3] == 128
    finally:
        protocol.stop()


def test_touch_release_idle_drops_to_latched_idle() -> None:
    protocol = _protocol()
    try:
        controller, model = _touch_controller(protocol)
        # Default release (hidden tab, disconnect, failsafe) stays safe idle.
        assert controller.release_source("ui:t") is True
        assert controller.owner_source is None
        assert isinstance(model.strategy, LatchedThrottleStrategy)
        model.update(
            0.04,
            {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0},
        )
        assert model.throttle == 128
        assert protocol.build_control_packet(model)[3] == 0
    finally:
        protocol.stop()


def test_keep_hover_only_applies_to_armed_abs_or_touch_owner() -> None:
    # Latched mode: keep_hover cannot turn keyboard idle into hover.
    model = E88RcModel()
    controller = FlightController(model, FakeAdapter(), log_controls=False)
    controller.arm(source="ui:k")
    assert controller.set_axes_from("ui:k", 0.4, 0.0, 0.0, 0.0) is True
    assert controller.release_source("ui:k", keep_hover=True) is True
    assert isinstance(model.strategy, LatchedThrottleStrategy)
    assert controller.owner_source is None

    # Disarmed touch lease (e.g. after failsafe): falls back to idle.
    controller2, model2 = _touch_controller()
    controller2.armed = False
    assert controller2.release_source("ui:t", keep_hover=True) is True
    assert isinstance(model2.strategy, LatchedThrottleStrategy)

    # Non-owner release is ignored and does not change the active strategy.
    controller3, model3 = _touch_controller()
    assert controller3.release_source("ui:other", keep_hover=False) is False
    assert controller3.owner_source == "ui:t"
    assert isinstance(model3.strategy, DirectStrategy)


# ----------------------------------------------------------- ownership policy
def test_flight_commands_and_profile_blocked_by_another_active_pilot() -> None:
    model = E88RcModel()
    controller = FlightController(model, FakeAdapter(), log_controls=False)
    controller.arm(source="ui:a")
    assert controller.set_axes_from("ui:a", 0.3, 0.0, 0.0, 0.0) is True

    for command in ("takeoff", "calibrate", "toggle_headless"):
        result = controller.try_command(command, source="ui:b")
        assert result.accepted is False
        assert result.reason == "owned_by_other"
        assert result.owner == "ui:a"
        assert str(result.message).startswith("Another client (ui:a)")
        with pytest.raises(RuntimeError, match="Another client"):
            controller.command(command, source="ui:b")

    assert controller.set_profile("aggressive", source="ui:b") is False
    assert model.profile.name == "precise"
    # The active pilot itself is not blocked.
    assert controller.try_command("toggle_headless", source="ui:a").accepted is True
    assert model.headless_flag is True
    assert controller.set_profile("aggressive", source="ui:a") is True
    assert model.profile.name == "aggressive"

    # Safety commands are global: another client can always land or e-stop.
    landed = controller.try_command("land", source="ui:b")
    assert landed.accepted is True
    assert controller.armed is False
    assert model.land_flag is True

    controller.arm(source="ui:a")
    assert controller.set_axes_from("ui:a", 0.3, 0.0, 0.0, 0.0) is True
    stopped = controller.try_command("emergency_stop", source="ui:b")
    assert stopped.accepted is True
    assert model.stop_flag is True
    assert controller.armed is False


def test_plugin_owner_does_not_block_manual_commands_and_is_cancelled() -> None:
    model = E88RcModel()
    controller = FlightController(model, FakeAdapter(), log_controls=False)
    stopped: list[bool] = []
    events: list[tuple[str, dict[str, object]]] = []
    controller.set_plugin_stop_callback(lambda: stopped.append(True))
    controller._event_sink = lambda event, **fields: events.append((event, fields))
    controller.arm(source="plugin:TimedHoverPlugin")
    source = controller.begin_plugin("TimedHoverPlugin")
    assert source == "plugin:TimedHoverPlugin"
    assert controller.owner_source == source

    # A plugin owning control is not a pilot: manual flight commands run and
    # cancel the plugin instead of being rejected.
    result = controller.try_command("takeoff", source="ui:b")
    assert result.accepted is True
    assert stopped == [True]
    assert controller.snapshot()["plugins_allowed"] is False
    assert controller.owner_source == "ui:b"
    assert controller.throttle_dir == 0.5
    assert any(
        name == "plugin_cancelled" and fields.get("reason") == "command:takeoff"
        for name, fields in events
    )

    # Profile changes are also allowed while a plugin is active.
    controller.end_plugin("TimedHoverPlugin")
    controller.release_source("ui:b")
    controller.begin_plugin("TimedHoverPlugin")
    assert controller.set_profile("normal", source="ui:b") is True
    assert model.profile.name == "normal"


def test_passive_and_expired_owners_do_not_block_commands() -> None:
    model = E88RcModel()
    controller = FlightController(
        model,
        FakeAdapter(),
        frontend_timeout_s=0.05,
        source_timeout_s=0.05,
        log_controls=False,
    )
    controller.arm(source="ui:a")
    assert controller.set_axes_from("ui:a", 0.4, 0.0, 0.0, 0.0) is True
    time.sleep(0.08)  # Let the lease expire without running the loop.
    expired = controller.try_command("toggle_headless", source="ui:b")
    assert expired.accepted is True
    assert model.headless_flag is True

    # Internal passive labels never count as an active pilot.
    for passive in ("failsafe", "init", "mode-switch", "released"):
        controller.owner_source = passive
        assert controller.try_command("calibrate", source="ui:b").accepted is True
        controller.owner_source = passive
        assert controller.set_profile("normal", source="ui:b") is True


def test_claim_and_release_control_lifecycle() -> None:
    model = E88RcModel()
    controller = FlightController(model, FakeAdapter(), log_controls=False)
    stopped: list[bool] = []
    events: list[tuple[str, dict[str, object]]] = []
    controller.set_plugin_stop_callback(lambda: stopped.append(True))
    controller._event_sink = lambda event, **fields: events.append((event, fields))

    # Invalid sources and disarmed state are rejected.
    assert controller.claim_control("").reason == "invalid_source"
    assert controller.claim_control("failsafe").reason == "invalid_source"
    assert controller.claim_control("plugin:TimedHoverPlugin").reason == "invalid_source"
    disarmed = controller.claim_control("ui:b")
    assert disarmed.accepted is False
    assert disarmed.reason == "disarmed"
    assert controller.owner_source is None

    controller.arm(source="ui:a")
    controller.set_mode("touch", source="ui:a")
    assert controller.set_axes_from("ui:a", 0.6, 0.4, 0.0, 0.0) is True
    assert controller.owner_source == "ui:a"

    # Explicit take-control overrides the active pilot and centres the sticks.
    claimed = controller.claim_control("ui:b")
    assert claimed.accepted is True
    assert claimed.owner == "ui:b"
    assert controller.owner_source == "ui:b"
    snap = controller.snapshot()
    assert snap["axes"] == {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0}
    assert isinstance(model.strategy, DirectStrategy)
    ownership = controller.ownership()
    assert ownership["owner"] == "ui:b"
    assert ownership["owner_active"] is True
    assert ownership["owner_is_plugin"] is False
    assert ownership["armed"] is True
    assert ownership["mode"] == "touch"

    # Only the owner can release; releasing another source is a conflict.
    non_owner = controller.release_control("ui:a")
    assert non_owner.accepted is False
    assert non_owner.reason == "not_owner"
    assert non_owner.owner == "ui:b"
    released = controller.release_control("ui:b")
    assert released.accepted is True
    assert released.owner is None
    assert controller.owner_source is None

    # Explicit take-control cancels any running plugin.
    controller.begin_plugin("TimedHoverPlugin")
    assert controller.ownership()["owner_is_plugin"] is True
    claimed_plugin = controller.claim_control("ui:c")
    assert claimed_plugin.accepted is True
    assert stopped == [True]
    assert controller.owner_source == "ui:c"
    assert controller.snapshot()["plugins_allowed"] is False
    assert any(
        name == "plugin_cancelled" and fields.get("reason") == "control_claim"
        for name, fields in events
    )

    # Releasing a plugin source delegates to end_plugin.
    controller.release_control("ui:c")
    source = controller.begin_plugin("TimedHoverPlugin")
    plugin_release = controller.release_control(source)
    assert plugin_release.accepted is True
    assert plugin_release.owner is None
    assert controller.snapshot()["plugins_allowed"] is False
    assert controller.owner_source is None
