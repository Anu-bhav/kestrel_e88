from __future__ import annotations

import math
import time

import pytest

from kestrel_e88.control.axes import clamp_axis
from kestrel_e88.control.flight_controller import FlightController
from kestrel_e88.control.strategies import DirectStrategy
from kestrel_e88.models.e88_rc import E88RcModel


class FakeAdapter:
    def __init__(self) -> None:
        self.sent: list[bytes] = []
        self.fail_next = False

    def build_control_packet(self, model) -> bytes:
        return bytes([0x66, 0x80, 0x80, 0x80, 0x80, 0x00, 0x80, 0x99])

    def send_control_packet(self, packet: bytes) -> bool:
        if self.fail_next:
            self.fail_next = False
            return False
        self.sent.append(packet)
        return True

    def get_stats(self) -> dict[str, object]:
        return {"packets_sent": len(self.sent)}

    def stop(self) -> None:
        return None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0.5, 0.5),
        (2.0, 1.0),
        (-3.0, -1.0),
        (float("nan"), 0.0),
        (float("inf"), 0.0),
        (float("-inf"), 0.0),
        ("not-a-number", 0.0),
        (None, 0.0),
        (True, 1.0),
    ],
)
def test_clamp_axis_is_finite_and_bounded(value: object, expected: float) -> None:
    result = clamp_axis(value)
    assert math.isfinite(result)
    assert result == pytest.approx(expected)


def test_clamp_axis_custom_default() -> None:
    assert clamp_axis(float("nan"), default=-0.5) == -0.5


def test_disarmed_gates_motion_takeoff_and_plugins_but_allows_safe_commands() -> None:
    model = E88RcModel()
    controller = FlightController(model, FakeAdapter())
    assert controller.armed is False

    assert controller.set_axes_from("ui:tab", 1.0, 1.0, 1.0, 1.0) is False
    with pytest.raises(RuntimeError, match="disarmed"):
        controller.command("takeoff")
    with pytest.raises(RuntimeError, match="disarmed"):
        controller.begin_plugin("TimedHoverPlugin")

    controller.command("toggle_headless")
    assert model.headless_flag is True
    controller.command("calibrate")
    assert model.calibration_flag is True
    controller.command("estop")
    assert model.stop_flag is True
    assert controller.armed is False

    controller.arm(source="ui:tab")
    assert controller.armed is True
    assert controller.snapshot()["axes"] == {
        "throttle": 0.0,
        "yaw": 0.0,
        "pitch": 0.0,
        "roll": 0.0,
    }
    controller.command("land")
    assert model.land_flag is True
    assert controller.armed is False


def test_single_owner_lease_and_per_source_release() -> None:
    model = E88RcModel()
    controller = FlightController(model, FakeAdapter())
    controller.arm()

    assert controller.set_axes_from("ui:a", 0.5, 0.0, 0.0, 0.0) is True
    assert controller.owner_source == "ui:a"
    assert controller.set_axes_from("ui:b", 0.7, 0.0, 0.0, 0.0) is False
    assert controller.snapshot()["axes"]["throttle"] == 0.5

    # Releasing a non-owner is a no-op and must not neutralise the owner.
    assert controller.release_source("ui:b") is False
    assert controller.owner_source == "ui:a"
    assert controller.snapshot()["axes"]["throttle"] == 0.5

    assert controller.release_source("ui:a") is True
    assert controller.owner_source is None
    assert controller.snapshot()["axes"]["throttle"] == 0.0
    assert controller.armed is True

    assert controller.set_axes_from("ui:b", 0.7, 0.0, 0.0, 0.0) is True
    assert controller.owner_source == "ui:b"


def test_mode_switch_rejected_while_another_source_owns_lease() -> None:
    model = E88RcModel()
    controller = FlightController(model, FakeAdapter())
    controller.arm()
    assert controller.set_axes_from("ui:a", 0.5, 0.0, 0.0, 0.0) is True
    assert controller.set_mode("abs", source="ui:b") is False
    assert controller.mode == "latched"
    assert controller.set_mode("abs", source="ui:a") is True
    assert controller.mode == "abs"
    assert isinstance(model.strategy, DirectStrategy)


def test_timeout_selection_and_ui_lease_expiry_failsafe() -> None:
    model = E88RcModel()
    controller = FlightController(
        model,
        FakeAdapter(),
        update_rate=100.0,
        frontend_timeout_s=0.05,
        source_timeout_s=0.3,
    )
    assert controller._timeout_for("ui:tab") == 0.05
    assert controller._timeout_for("ws:1") == 0.05
    assert controller._timeout_for("frontend") == 0.05
    assert controller._timeout_for("plugin:hover") == 0.3

    events: list[tuple[str, dict[str, object]]] = []
    controller._event_sink = lambda event, **fields: events.append((event, fields))
    controller.arm()
    controller.start()
    try:
        assert controller.set_axes_from("ui:tab", 1.0, 0.0, 0.0, 0.0) is True
        time.sleep(0.02)
        assert controller.owner_source == "ui:tab"
        time.sleep(0.15)
        assert controller.owner_source is None
        assert controller.last_control_source == "failsafe"
        assert controller.armed is False
        assert controller.snapshot()["axes"]["throttle"] == 0.0
        assert any(name == "failsafe" for name, _ in events)
    finally:
        controller.stop()


def test_takeoff_hover_persists_until_pilot_changes_throttle() -> None:
    model = E88RcModel()
    controller = FlightController(model, FakeAdapter())
    controller.arm()
    controller.command("takeoff", source="ui:tab")
    assert controller.throttle_dir == 0.5

    # Neutral latched polls after takeoff must not overwrite hover.
    assert controller.set_axes_from("ui:tab", 0.0, 0.0, 0.0, 0.0) is True
    assert controller.throttle_dir == 0.5
    # Cyclic input with the hover throttle held keeps hover.
    assert controller.set_axes_from("ui:tab", 0.5, 0.0, 1.0, 0.0) is True
    assert controller.throttle_dir == 0.5
    assert controller.pitch_dir == 1.0

    # A pilot throttle change clears the takeoff hover latch.
    assert controller.set_axes_from("ui:tab", 0.6, 0.0, 0.0, 0.0) is True
    assert controller.throttle_dir == 0.6
    assert controller.set_axes_from("ui:tab", 0.0, 0.0, 0.0, 0.0) is True
    assert controller.throttle_dir == 0.0


def test_loop_metrics_and_send_error_accounting() -> None:
    model = E88RcModel()
    adapter = FakeAdapter()
    controller = FlightController(model, adapter, update_rate=50.0)
    controller.arm()  # armed → regular 25/50 Hz frames (not idle snap cadence)
    controller.start()
    try:
        time.sleep(0.15)
        adapter.fail_next = True
        time.sleep(0.2)
        metrics = controller.metrics()
        assert metrics["loop_running"] is True
        assert metrics["target_hz"] == 50.0
        assert metrics["ticks_total"] >= 8
        assert metrics["packets_sent"] >= 5
        assert metrics["packet_send_errors"] >= 1
        assert 20.0 <= metrics["loop_hz"] <= 90.0
        assert metrics["jitter_ms"] < 30.0
        assert metrics["last_packet_age_s"] is not None
        assert metrics["protocol"] == {"packets_sent": len(adapter.sent)}
    finally:
        controller.stop()
    assert controller.is_running() is False


def test_controller_emits_lifecycle_events() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    controller = FlightController(
        E88RcModel(),
        FakeAdapter(),
        event_sink=lambda event, **fields: events.append((event, fields)),
    )
    controller.arm(source="api")
    controller.set_mode("abs", source="api")
    controller.command("toggle_headless", source="api")
    controller.reset_controls()
    names = [name for name, _ in events]
    assert names == ["arm", "mode", "command", "failsafe"]
    assert events[0][1]["source"] == "api"
    assert events[1][1]["mode"] == "abs"
    assert events[2][1]["command"] == "toggle_headless"
