"""Unit tests for the console input state machine (web/console_state.py)."""

from __future__ import annotations

import pytest

from kestrel_e88.control.flight_controller import FlightController
from kestrel_e88.control.strategies import DirectStrategy, LatchedThrottleStrategy
from kestrel_e88.models.e88_rc import E88RcModel
from kestrel_e88.services.input_config import InputConfig
from kestrel_e88.web.console_state import ArmHandler, ConsoleInput
from kestrel_e88.web.schemas import GamepadButton, GamepadState, TouchState, UiInputSnapshot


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


def _console(
    *,
    armed: bool = True,
    config: InputConfig | None = None,
    arm: ArmHandler | None = None,
) -> tuple[ConsoleInput, FlightController, E88RcModel]:
    model = E88RcModel()
    controller = FlightController(model, FakeAdapter(), log_controls=False)
    state = ConsoleInput(controller, "ui:tab", config or InputConfig(), arm=arm)
    state.sync_from_controller()
    if armed:
        controller.arm(source="ui:tab")
        state.sync_from_controller()
    return state, controller, model


def _pad(
    axes: list[float] | None = None,
    pressed: tuple[int, ...] = (),
) -> GamepadState:
    return GamepadState(
        id="DualShock 4 (STANDARD GAMEPAD)",
        axes=axes or [0.0, 0.0, 0.0, 0.0],
        buttons=[
            GamepadButton(pressed=index in pressed, value=1.0 if index in pressed else 0.0)
            for index in range(18)
        ],
    )


# ------------------------------------------------------- P0-1: disarmed/reset
def test_disarmed_never_ramps_or_pushes_and_resets_local() -> None:
    state, controller, _model = _console(armed=False)
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["r"], seq=1), now=10.0, last_poll_ts=9.5
    )
    assert controller.armed is False
    assert controller.owner_source is None
    assert out.accepted is None  # nothing was pushed
    assert state.throttle == 0.0
    assert state.keys == []
    assert state.display_axes["throttle"] == 0.0
    # Takeoff via the command queue is rejected with a notice.
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", commands=["takeoff"], seq=2), now=10.1
    )
    assert controller.armed is False
    assert any("disarmed" in n.message.lower() for n in out.notices)


def test_rejected_push_resets_latched_throttle_and_notifies_once() -> None:
    state, controller, _model = _console()
    state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["r"], seq=1), now=10.0, last_poll_ts=9.75
    )
    assert controller.owner_source == "ui:tab"
    assert state.throttle == pytest.approx(0.1)

    # Another console takes over with an active lease.
    assert controller.claim_control("ui:other").accepted is True

    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["r"], seq=2), now=10.1, last_poll_ts=10.0
    )
    assert out.rejected is True
    assert state.throttle == 0.0
    assert len(out.notices) == 1
    assert "rejected" in out.notices[0].message.lower()

    # The rejection notice is throttled: no repeat while still rejected.
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["r"], seq=3), now=10.2, last_poll_ts=10.1
    )
    assert out.rejected is True
    assert [n.message for n in out.notices if "rejected" in n.message.lower()] == []
    # The stale latched throttle was never re-sent after the takeover.
    assert controller.snapshot()["axes"]["throttle"] == 0.0

    # Once the other pilot releases, the console pushes neutral (not the
    # stale throttle) and starts from zero.
    controller.release_source("ui:other")
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=[], seq=4), now=10.3, last_poll_ts=10.2
    )
    assert out.accepted is True
    assert state.throttle == 0.0
    assert controller.snapshot()["axes"]["throttle"] == 0.0


def test_display_axes_mirror_accepted_controller_state() -> None:
    state, controller, _model = _console()
    state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["w", "d"], seq=1), now=10.0
    )
    # Local intent and the controller's accepted axes agree.
    snap = controller.snapshot()["axes"]
    assert state.display_axes == {
        "throttle": 0.0,
        "yaw": 0.0,
        "pitch": 1.0,
        "roll": 1.0,
    }
    assert snap["pitch"] == 1.0 and snap["roll"] == 1.0

    # Failsafe from the controller side (e.g. another tool disarms) resets the
    # local inputs and the display on the next poll.
    controller.disarm(source="external")
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["w", "d", "r"], seq=2), now=10.1
    )
    assert out.accepted is None
    assert state.throttle == 0.0
    assert state.keys == []
    assert state.display_axes["pitch"] == 0.0


def test_latched_takeoff_hover_and_pilot_throttle_change() -> None:
    state, controller, _model = _console()
    accepted, notice = state.send_command("takeoff")
    assert accepted is True and notice is None
    assert controller.throttle_dir == pytest.approx(0.5)
    assert state.throttle == pytest.approx(0.5)

    # Neutral polls keep the takeoff hover instead of dropping to idle.
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=[], seq=1), now=11.0, last_poll_ts=10.9
    )
    assert out.accepted is True
    assert controller.throttle_dir == pytest.approx(0.5)
    assert controller.owner_source == "ui:tab"

    # A real throttle change clears the hover latch and keeps the lease.
    state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["r"], seq=2), now=11.1, last_poll_ts=11.0
    )
    assert controller.throttle_dir == pytest.approx(0.54)
    assert controller._takeoff_hover is False
    assert controller.owner_source == "ui:tab"
    # Throttling down then lands via the Land command (or E-Stop).
    state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["f"], seq=3), now=11.2, last_poll_ts=11.1
    )
    assert controller.throttle_dir == pytest.approx(0.50)
    accepted, _notice = state.send_command("land")
    assert accepted is True
    assert controller.armed is False
    assert state.throttle == 0.0


def test_estop_disarms_and_resets_console_state() -> None:
    state, controller, _model = _console()
    state.send_command("takeoff")
    state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["r"], seq=1), now=10.0, last_poll_ts=9.75
    )
    assert controller.armed is True

    accepted, notice = state.send_command("emergency_stop")  # wire alias
    assert accepted is True and notice is None
    assert controller.armed is False
    assert state.throttle == 0.0
    assert state.axes == {k: 0.0 for k in state.axes}
    assert state.display_axes["throttle"] == 0.0
    assert controller.snapshot()["axes"]["throttle"] == 0.0


def test_hidden_snapshot_releases_lease_to_safe_idle() -> None:
    state, controller, _model = _console()
    state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["r"], seq=1), now=10.0, last_poll_ts=9.75
    )
    assert controller.owner_source == "ui:tab"
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["r"], hidden=True, seq=2), now=10.1
    )
    assert out.released is True
    assert controller.owner_source is None
    assert state.throttle == 0.0
    assert state.keys == []
    assert controller.armed is True  # hidden tab releases, never disarms
    assert isinstance(controller.model.strategy, LatchedThrottleStrategy)


def test_commands_are_consumed_once_per_seq() -> None:
    state, controller, model = _console()
    snapshot = UiInputSnapshot(client_id="tab", commands=["takeoff"], seq=7)
    state.handle_snapshot(snapshot, now=10.0)
    assert model.takeoff_flag is True
    assert controller.owner_source == "ui:tab"
    # Replaying the same seq must not run the command again.
    model.takeoff_flag = False
    state.handle_snapshot(snapshot, now=10.1)
    assert model.takeoff_flag is False
    # A new seq runs the new command.
    state.handle_snapshot(
        UiInputSnapshot(client_id="tab", commands=["toggle_headless"], seq=8), now=10.2
    )
    assert model.headless_flag is True


# ------------------------------------------------------------- touch release
def _touch_active(state: ConsoleInput, controller: FlightController, now: float) -> None:
    if controller.mode != "touch":
        assert controller.set_mode("touch", source=state.source) is True
        state.sync_from_controller()
    out = state.handle_snapshot(
        UiInputSnapshot(
            client_id="tab",
            touch=TouchState(active=True, left_x=0.5, right_y=0.4),
            seq=100,
        ),
        now=now,
    )
    assert out.accepted is True


def test_touch_liftoff_hover_holds_lease_with_centred_sticks() -> None:
    state, controller, model = _console()
    _touch_active(state, controller, 10.0)
    assert controller.owner_source == "ui:tab"
    # Deadzone rescaling: (0.5 - 0.08) / (1 - 0.08).
    assert controller.yaw_dir == pytest.approx((0.5 - 0.08) / 0.92)
    assert isinstance(model.strategy, DirectStrategy)

    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", touch=TouchState(active=False), seq=101),
        now=10.1,
    )
    assert out.touch_lifted is True
    assert out.released is False  # lease is kept so failsafe still protects
    assert out.accepted is True
    assert controller.owner_source == "ui:tab"
    assert controller.snapshot()["axes"] == {
        "throttle": 0.0,
        "yaw": 0.0,
        "pitch": 0.0,
        "roll": 0.0,
    }
    assert isinstance(model.strategy, DirectStrategy)
    model.update(0.04, {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    assert model.throttle == 164  # centred direct mapping = hover

    # A later hidden-tab snapshot still drops the console to safe idle.
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", hidden=True, seq=102), now=10.2
    )
    assert out.released is True
    assert controller.owner_source is None
    assert isinstance(model.strategy, LatchedThrottleStrategy)
    model.update(0.04, {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    assert model.throttle == 128


def test_touch_liftoff_idle_releases_lease() -> None:
    config = InputConfig(touch_release_mode="idle")
    state, controller, model = _console(config=config)
    _touch_active(state, controller, 10.0)
    assert controller.owner_source == "ui:tab"

    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", touch=TouchState(active=False), seq=101),
        now=10.1,
    )
    assert out.touch_lifted is True
    assert out.released is True
    assert controller.owner_source is None
    assert isinstance(model.strategy, LatchedThrottleStrategy)
    model.update(0.04, {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    assert model.throttle == 128


def test_touch_liftoff_without_ownership_is_a_noop() -> None:
    state, controller, _model = _console()
    assert controller.set_mode("touch", source=state.source) is True
    state.sync_from_controller()
    # Lift-off before any touch: no lease to release, no rejection noise.
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", touch=TouchState(active=False), seq=1),
        now=10.0,
    )
    assert out.touch_lifted is True
    assert out.released is False
    assert controller.owner_source is None


# ------------------------------------------------------------------ gamepad
def test_gamepad_auto_switch_and_disconnect_grace() -> None:
    state, controller, _model = _console()
    out = state.handle_snapshot(
        UiInputSnapshot(
            client_id="tab",
            gamepads=[_pad([0.2, -0.4, 0.0, 0.6])],
            seq=1,
        ),
        now=100.0,
    )
    assert out.accepted is True
    assert controller.mode == "abs"
    assert any("Gamepad detected" in n.message for n in out.notices)
    snap = controller.snapshot()["axes"]
    # Controller snapshots round axes to 3 decimals; gamepad pitch is inverted.
    assert snap["yaw"] == pytest.approx(round((0.2 - 0.08) / 0.92, 3))
    assert snap["throttle"] == pytest.approx(round((0.4 - 0.08) / 0.92, 3))
    assert snap["pitch"] == pytest.approx(round(-(0.6 - 0.08) / 0.92, 3))

    # Gamepad disappears: the lease is released immediately.
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", gamepads=[], seq=2), now=100.2
    )
    assert out.released is True
    assert controller.owner_source is None
    assert controller.mode == "abs"  # still within the 500 ms grace

    # After the grace the console falls back to Keyboard mode.
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", gamepads=[], seq=3), now=100.7
    )
    assert controller.mode == "latched"
    assert state.mode == "latched"
    assert isinstance(controller.model.strategy, LatchedThrottleStrategy)

    # Reconnecting the pad auto-selects Gamepad again.
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", gamepads=[_pad()], seq=4), now=101.0
    )
    assert controller.mode == "abs"
    assert state.gamepad_label == "PS4"


def test_r1_arms_while_disarmed_through_preflight_hook() -> None:
    calls: list[str] = []

    def arm(source: str) -> tuple[bool, list[str]]:
        calls.append(source)
        controller.arm(source=source)
        return True, []

    state, controller, model = _console(armed=False, arm=arm)
    # First snapshot with R1 held: the pad auto-selects Gamepad mode even
    # while disarmed, and R1 runs the preflight-gated arm hook.
    out = state.handle_snapshot(
        UiInputSnapshot(
            client_id="tab", gamepads=[_pad(pressed=(5,))], seq=1
        ),
        now=100.0,
    )
    assert controller.mode == "abs"
    assert controller.armed is True
    assert calls == ["ui:tab"]
    assert any(n.message == "Armed" and n.kind == "positive" for n in out.notices)
    # Arming never grabs the lease or pushes this snapshot's sticks: the next
    # snapshot starts clean.
    assert out.accepted is None
    assert controller.owner_source is None
    assert model.headless_flag is False

    # Holding R1 is edge-triggered: no repeat arm call, and normal axes push
    # resumes on the next snapshot.
    out = state.handle_snapshot(
        UiInputSnapshot(
            client_id="tab", gamepads=[_pad(pressed=(5,))], seq=2
        ),
        now=100.1,
    )
    assert calls == ["ui:tab"]
    assert out.accepted is True
    assert controller.owner_source == "ui:tab"
    assert model.headless_flag is False

    # Releasing and pressing R1 again while already armed is a quiet no-op.
    state.handle_snapshot(
        UiInputSnapshot(client_id="tab", gamepads=[_pad()], seq=3), now=100.2
    )
    out = state.handle_snapshot(
        UiInputSnapshot(
            client_id="tab", gamepads=[_pad(pressed=(5,))], seq=4
        ),
        now=100.3,
    )
    assert calls == ["ui:tab"]
    assert not any(n.message == "Armed" for n in out.notices)
    assert controller.armed is True


def test_r1_arm_failure_reports_preflight_reason() -> None:
    calls: list[str] = []

    def arm(source: str) -> tuple[bool, list[str]]:
        calls.append(source)
        return False, ["Video stream is not live"]

    state, controller, _model = _console(armed=False, arm=arm)
    out = state.handle_snapshot(
        UiInputSnapshot(
            client_id="tab", gamepads=[_pad(pressed=(5,))], seq=1
        ),
        now=100.0,
    )
    assert calls == ["ui:tab"]
    assert controller.armed is False
    assert controller.owner_source is None
    assert out.accepted is None
    assert any(
        n.message == "Cannot arm: Video stream is not live"
        and n.kind == "warning"
        for n in out.notices
    )


def test_r1_without_arm_hook_stays_disarmed_with_notice() -> None:
    state, controller, _model = _console(armed=False)
    out = state.handle_snapshot(
        UiInputSnapshot(
            client_id="tab", gamepads=[_pad(pressed=(5,))], seq=1
        ),
        now=100.0,
    )
    assert controller.armed is False
    assert controller.mode == "abs"  # auto-switched so R1 was processed
    assert any("Arming is not available" in n.message for n in out.notices)


def test_direct_arm_command_uses_the_same_hook() -> None:
    calls: list[str] = []

    def arm(source: str) -> tuple[bool, list[str]]:
        calls.append(source)
        controller.arm(source=source)
        return True, []

    state, controller, _model = _console(armed=False, arm=arm)
    accepted, notice = state.send_command("arm")
    assert accepted is True
    assert notice is not None and notice.message == "Armed"
    assert controller.armed is True
    assert calls == ["ui:tab"]
    # Already armed -> silent success, no duplicate preflight/event.
    accepted, notice = state.send_command("arm")
    assert accepted is True and notice is None
    assert calls == ["ui:tab"]


def test_mode_change_resets_latched_throttle() -> None:
    state, controller, _model = _console()
    state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["r"], seq=1), now=10.0, last_poll_ts=9.75
    )
    assert state.throttle > 0.0
    # The controller switches mode underneath the console (mode switch by the
    # owner clears the lease): the next poll detects it, resets local intent,
    # and — because no gamepad is connected — falls back to Keyboard.
    assert controller.set_mode("abs", source="ui:tab") is True
    out = state.handle_snapshot(
        UiInputSnapshot(client_id="tab", keys=["r"], gamepads=[], seq=2), now=10.1
    )
    assert state.throttle == 0.0
    assert out.released is True
    assert controller.owner_source is None
    assert state.mode == "latched"
    assert controller.mode == "latched"
    assert isinstance(controller.model.strategy, LatchedThrottleStrategy)


# ------------------------------------------------------- ownership helpers
def test_claim_release_and_ownership_text() -> None:
    state, controller, _model = _console(armed=False)
    result = state.claim_control()
    assert result.accepted is False
    assert result.reason == "disarmed"
    assert state.ownership_text() == "Control: free (no active pilot)"

    controller.arm(source="ui:tab")
    state.sync_from_controller()
    result = state.claim_control()
    assert result.accepted is True
    assert state.ownership_text() == "Control: this console"
    assert controller.owner_source == "ui:tab"

    assert controller.set_axes_from("ui:tab", 0.3, 0.0, 0.0, 0.0) is True
    released = state.release_control()
    assert released.accepted is True
    assert controller.owner_source is None
    assert state.ownership_text() == "Control: free (no active pilot)"
    assert state.throttle == 0.0
    assert controller.snapshot()["axes"]["throttle"] == 0.0

    source = controller.begin_plugin("TimedHoverPlugin")
    state.sync_from_controller()
    assert state.ownership_text() == "Control: plugin TimedHoverPlugin is flying"
    # Another console holding a lease shows as another client.
    controller.end_plugin("TimedHoverPlugin")
    controller.claim_control("ui:other")
    state.sync_from_controller()
    assert state.ownership_text() == "Control: another client (ui:other)"
    # Releasing while not owner is an honest rejection.
    result = state.release_control()
    assert result.accepted is False
    assert result.reason == "not_owner"
    assert controller.owner_source == "ui:other"
    del source


def test_rejected_command_carries_controller_reason() -> None:
    state, controller, _model = _console()
    controller.claim_control("ui:other")
    state.sync_from_controller()
    accepted, notice = state.send_command("takeoff")
    assert accepted is False
    assert notice is not None
    assert "Another client (ui:other)" in notice.message
