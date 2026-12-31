"""Pure console input state machine shared by the UI and unit tests.

The browser pushes snapshots over ``/ws/ui``; this module turns the latest
snapshot into controller writes and keeps the console's local input state in
sync with the controller (the single source of truth for arming, mode,
ownership and accepted axes).

No NiceGUI imports belong here so the full input path can be exercised with a
real :class:`~kestrel_e88.control.flight_controller.FlightController`.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from kestrel_e88.control.commands import canonical_command
from kestrel_e88.services.input_config import InputConfig
from kestrel_e88.web.input import (
    GAMEPAD_DISCONNECT_GRACE_MS,
    TAKEOFF_THROTTLE,
    THROTTLE_RATE,
    axes_from_pressed_keys,
    gamepad_axes,
    gamepad_short_label,
    held_throttle_dir,
    next_gamepad_command,
    next_latched_throttle,
    pick_gamepad,
    touch_axes,
)
from kestrel_e88.web.schemas import UiInputSnapshot

AXIS_KEYS = ("throttle", "yaw", "pitch", "roll")
MODE_LABELS = {"latched": "Keyboard", "abs": "Gamepad", "touch": "Touch"}

_REJECTED_INPUT_MESSAGE = (
    "Input rejected — the drone is disarmed, another controller is active, "
    "or a plugin owns control"
)
_NO_GAMEPAD_MESSAGE = (
    "No gamepad detected — connect the PS4 controller and press a button on it"
)
_OTHER_OWNER_MESSAGE = "Another client is actively controlling"


def zero_axes() -> dict[str, float]:
    return {axis: 0.0 for axis in AXIS_KEYS}


NoticeKind = Literal["positive", "negative", "warning", "info"]
# Runtime arm hook: AppState.arm(source) -> (armed, preflight reasons).
ArmHandler = Callable[[str], tuple[bool, list[str]]]


@dataclass(frozen=True)
class InputNotice:
    message: str
    kind: NoticeKind = "warning"


@dataclass
class SnapshotOutcome:
    """User-visible side effects produced while handling one snapshot."""

    notices: list[InputNotice] = field(default_factory=list)
    released: bool = False
    touch_lifted: bool = False
    rejected: bool = False
    accepted: bool | None = None


class ConsoleInput:
    """Console-side input state bound to one browser client and controller."""

    def __init__(
        self,
        controller: Any,
        source: str,
        config: InputConfig,
        *,
        arm: ArmHandler | None = None,
    ) -> None:
        self.controller = controller
        self.source = source
        self.config = config
        # AppState.arm runs the safety preflight; without it the console can
        # still fly an already-armed controller but cannot arm.
        self._arm_handler = arm
        self.mode = str(controller.mode) if hasattr(controller, "mode") else "latched"
        self.axes = zero_axes()  # local intent (only meaningful when accepted)
        self.display_axes = zero_axes()  # accepted controller axes for the UI
        self.throttle = 0.0  # latched keyboard throttle
        self.keys: list[str] = []
        self.armed = False
        self.owner: str | None = None
        self.owner_active = False
        self.owner_is_plugin = False
        self.plugin: str | None = None
        self.hidden = False
        self.had_snapshot = False
        self.last_seq: int | None = None
        self.gamepad_connected = False
        self.gamepad_label: str | None = None
        self.last_gamepad_ts = 0.0
        self.prev_buttons: list[bool] = []
        self.pending_gamepad_auto = False
        self._rejection_notified = False

    # ------------------------------------------------------------- helpers
    def set_config(self, config: InputConfig) -> None:
        self.config = config

    def reset_local(self) -> None:
        """Drop all local input intent (latched throttle, axes, keys)."""
        self.axes = zero_axes()
        self.throttle = 0.0
        self.keys = []

    def sync_from_controller(self, snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
        """Mirror controller state and reset local inputs when disarmed."""
        snap = snapshot if snapshot is not None else self.controller.snapshot()
        new_mode = str(snap["mode"])
        if new_mode != self.mode:
            self.mode = new_mode
            self.reset_local()
        armed = bool(snap["armed"])
        if not armed:
            # Never keep a latched throttle or held keys across a disarmed
            # transition (or while disarmed); re-arming starts from neutral.
            self.reset_local()
        elif not self.armed:
            # Re-arming transition: input can be accepted again, so a future
            # rejection may warn once more.
            self._rejection_notified = False
        self.armed = armed
        self.owner = snap.get("owner")
        self.owner_active = bool(snap.get("owner_active"))
        self.owner_is_plugin = bool(snap.get("owner_is_plugin"))
        self.plugin = snap.get("plugin")
        raw_axes = snap.get("axes") or {}
        self.display_axes = {
            axis: float(raw_axes.get(axis, 0.0)) for axis in AXIS_KEYS
        }
        return snap

    def ownership_text(self) -> str:
        owner = self.owner
        if owner is None:
            return "Control: free (no active pilot)"
        if self.owner_is_plugin:
            name = self.plugin or owner.removeprefix("plugin:")
            return f"Control: plugin {name} is flying"
        if owner == self.source:
            return "Control: this console"
        state = "" if self.owner_active else " (idle lease)"
        return f"Control: another client ({owner}){state}"

    # ----------------------------------------------------------- lifecycle
    def release_lease(self, *, keep_hover: bool = False) -> bool:
        released = bool(
            self.controller.release_source(self.source, keep_hover=keep_hover)
        )
        self.reset_local()
        self.sync_from_controller()
        return released

    def claim_control(self) -> Any:
        result = self.controller.claim_control(self.source)
        self.reset_local()
        if result.accepted:
            self._rejection_notified = False
        self.sync_from_controller()
        return result

    def release_control(self) -> Any:
        result = self.controller.release_control(self.source)
        self.reset_local()
        self.sync_from_controller()
        return result

    # ------------------------------------------------------------ commands
    def _arm(self, *, notify: bool) -> tuple[bool, InputNotice | None]:
        """Run the preflight-gated arm hook (R1 / console Arm button)."""
        self.sync_from_controller()
        if self.armed:
            return True, None
        if self._arm_handler is None:
            notice = (
                InputNotice("Arming is not available from this console", "warning")
                if notify
                else None
            )
            return False, notice
        armed, reasons = self._arm_handler(self.source)
        self.sync_from_controller()
        if not armed:
            self.reset_local()
            if not notify:
                return False, None
            detail = "; ".join(str(reason) for reason in reasons) or "preflight failed"
            return False, InputNotice(f"Cannot arm: {detail}", "warning")
        self._rejection_notified = False
        return True, InputNotice("Armed", "positive") if notify else None

    def send_command(
        self, command: str, *, notify_errors: bool = True
    ) -> tuple[bool, InputNotice | None]:
        canonical = canonical_command(command)
        if canonical == "arm":
            return self._arm(notify=notify_errors)
        result = self.controller.try_command(canonical, source=self.source)
        if not result.accepted:
            self.reset_local()
            self.sync_from_controller()
            notice = (
                InputNotice(result.message or result.reason or "Command rejected")
                if notify_errors
                else None
            )
            return False, notice
        if canonical == "takeoff" and self.mode == "latched":
            # Match the controller's takeoff hover so the next neutral poll
            # does not immediately drop back to idle.
            self.throttle = TAKEOFF_THROTTLE
        elif canonical in {"land", "estop", "calibrate"}:
            self.reset_local()
        self._rejection_notified = False
        self.sync_from_controller()
        return True, None

    # ---------------------------------------------------------------- mode
    def set_mode(self, mode: str) -> tuple[bool, InputNotice | None]:
        if mode not in MODE_LABELS:
            return False, None
        if mode == self.mode and self.controller.mode == mode:
            return True, None
        if mode == "abs" and not self.gamepad_connected:
            return False, InputNotice(_NO_GAMEPAD_MESSAGE)
        if not self.controller.set_mode(mode, source=self.source):
            self.sync_from_controller()
            return False, InputNotice(_OTHER_OWNER_MESSAGE)
        self.mode = mode
        self.reset_local()
        self.sync_from_controller()
        return True, None

    # ------------------------------------------------------------ snapshot
    def _push_axes(
        self, axes: dict[str, float], outcome: SnapshotOutcome
    ) -> bool:
        accepted = bool(
            self.controller.set_axes_from(
                self.source,
                axes["throttle"],
                axes["yaw"],
                axes["pitch"],
                axes["roll"],
            )
        )
        if accepted:
            self.axes = {axis: float(axes[axis]) for axis in AXIS_KEYS}
            self._rejection_notified = False
        else:
            # A rejected push must clear local intent so the stale latched
            # throttle/axes are never re-sent once control is available again.
            self.reset_local()
            if not self._rejection_notified:
                self._rejection_notified = True
                outcome.notices.append(InputNotice(_REJECTED_INPUT_MESSAGE))
        self.sync_from_controller()
        return accepted

    def handle_snapshot(
        self,
        snapshot: UiInputSnapshot,
        *,
        now: float | None = None,
        last_poll_ts: float = 0.0,
    ) -> SnapshotOutcome:
        current = time.monotonic() if now is None else now
        outcome = SnapshotOutcome()
        self.had_snapshot = True
        self.hidden = bool(snapshot.hidden)
        self.keys = list(snapshot.keys)

        pads = [pad.model_dump() for pad in snapshot.gamepads]
        pad = pick_gamepad(pads)
        was_connected = self.gamepad_connected
        if pad is not None:
            self.gamepad_connected = True
            self.gamepad_label = gamepad_short_label(pad.get("id"))
            self.last_gamepad_ts = current
            if not was_connected:
                self.pending_gamepad_auto = True
        else:
            self.gamepad_connected = False
            self.gamepad_label = None
            self.pending_gamepad_auto = False
            self.prev_buttons = []

        if self.hidden:
            # Hidden tabs are a safety path: always drop to safe idle.
            self.release_lease()
            outcome.released = True
            return outcome

        # Commands are consumed once per snapshot sequence number.
        if snapshot.seq != self.last_seq:
            self.last_seq = snapshot.seq
            for command in snapshot.commands:
                try:
                    _accepted, notice = self.send_command(command, notify_errors=True)
                except Exception as exc:  # pragma: no cover - defensive UI guard
                    outcome.notices.append(InputNotice(f"Command failed: {exc}", "negative"))
                    continue
                if notice is not None:
                    outcome.notices.append(notice)

        self.sync_from_controller()

        # Auto-select Gamepad input as soon as a controller appears. This also
        # runs while disarmed so R1 can arm the drone. A manual switch back to
        # Keyboard sticks until the pad disconnects/reconnects.
        if pad is not None and self.pending_gamepad_auto:
            self.pending_gamepad_auto = False
            if self.mode != "abs":
                ok, notice = self.set_mode("abs")
                if ok:
                    outcome.notices.append(
                        InputNotice(
                            "Gamepad detected — switched to Gamepad input",
                            "positive",
                        )
                    )
                elif notice is not None:
                    outcome.notices.append(notice)

        if self.mode == "abs" and pad is None:
            # Gamepad disappeared: release the lease immediately and fall back
            # to Keyboard after the grace period (works disarmed too).
            self.release_lease()
            outcome.released = True
            if (
                current - self.last_gamepad_ts
                > GAMEPAD_DISCONNECT_GRACE_MS / 1000
            ):
                _ok, notice = self.set_mode("latched")
                if notice is not None:
                    outcome.notices.append(notice)
            return outcome

        # Gamepad buttons are edge-triggered in Gamepad (abs) mode and handled
        # even while disarmed so R1 can arm through the safety preflight.
        was_armed = self.armed
        if self.mode == "abs" and pad is not None:
            command = next_gamepad_command(pad, self.prev_buttons)
            if command:
                try:
                    _accepted, notice = self.send_command(
                        command, notify_errors=True
                    )
                except Exception as exc:  # pragma: no cover - defensive UI guard
                    notice = InputNotice(f"Command failed: {exc}", "negative")
                if notice is not None:
                    outcome.notices.append(notice)
                self.sync_from_controller()
                if self.armed != was_armed:
                    # Arming or a safety stop changed the state this snapshot:
                    # reset local intent and wait for the next snapshot rather
                    # than grabbing the lease with this snapshot's sticks.
                    self.reset_local()
                    return outcome

        if not self.armed:
            # Never ramp or push input while disarmed.
            self.reset_local()
            if self.source == self.owner:
                self.controller.release_source(self.source)
                self.sync_from_controller()
            return outcome

        cfg = self.config
        invert = {
            "throttle": cfg.invert_throttle,
            "yaw": cfg.invert_yaw,
            "pitch": cfg.invert_pitch,
            "roll": cfg.invert_roll,
        }

        if self.mode == "abs":
            assert pad is not None  # pad-less abs snapshots returned above
            axes = gamepad_axes(pad, deadzone=cfg.deadzone, invert=invert)
            accepted = self._push_axes(axes, outcome)
            outcome.accepted = accepted
            outcome.rejected = not accepted
            return outcome

        if self.mode == "touch":
            if not snapshot.touch.active:
                outcome.touch_lifted = True
                if (
                    cfg.touch_release_mode == "hover"
                    and self.owner == self.source
                ):
                    # Hover lift-off holds centred DirectStrategy (byte 128) by
                    # pushing neutral axes under the *existing lease*. Keeping
                    # the lease is what lets the hidden-tab/disconnect/failsafe
                    # paths still drop to safe idle (byte 0) if this console
                    # disappears.
                    accepted = self._push_axes(zero_axes(), outcome)
                    outcome.accepted = accepted
                    outcome.rejected = not accepted
                    return outcome
                # Idle mode (or when this console does not own the lease):
                # release to the safe latched-idle mapping.
                self.reset_local()
                outcome.released = self.release_lease()
                return outcome
            axes = touch_axes(snapshot.touch, deadzone=cfg.deadzone, invert=invert)
            accepted = self._push_axes(axes, outcome)
            outcome.accepted = accepted
            outcome.rejected = not accepted
            return outcome

        # Keyboard / latched mode
        axes = axes_from_pressed_keys(self.keys, cfg.key_bindings, invert=invert)
        direction = held_throttle_dir(
            self.keys, cfg.key_bindings, invert=cfg.invert_throttle
        )
        if direction != 0:
            dt = max(0.0, min(0.25, current - last_poll_ts))
            self.throttle = next_latched_throttle(
                self.throttle, direction, dt, THROTTLE_RATE
            )
        axes["throttle"] = self.throttle
        accepted = self._push_axes(axes, outcome)
        outcome.accepted = accepted
        outcome.rejected = not accepted
        return outcome

    def poll(
        self, snapshot: UiInputSnapshot, *, now: float | None = None, last_poll_ts: float = 0.0
    ) -> SnapshotOutcome:
        """Handle a snapshot and refresh the controller mirror."""
        outcome = self.handle_snapshot(snapshot, now=now, last_poll_ts=last_poll_ts)
        self.sync_from_controller()
        return outcome

    def release_on_no_snapshot(self) -> bool:
        """Called when the browser heartbeat stops (stale/missing snapshot)."""
        if not self.had_snapshot:
            return False
        self.had_snapshot = False
        self.release_lease()
        return True
