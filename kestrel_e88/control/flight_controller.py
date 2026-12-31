from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from kestrel_e88.control.axes import clamp_axis
from kestrel_e88.control.commands import COMMANDS, SAFETY_COMMANDS, canonical_command
from kestrel_e88.control.strategies import DirectStrategy, LatchedThrottleStrategy
from kestrel_e88.models.base_rc import BaseRCModel

logger = logging.getLogger(__name__)

DEFAULT_CONTROL_RATE_HZ = 25.0
FRONTEND_TIMEOUT_S = 0.5
DEFAULT_SOURCE_TIMEOUT_S = 1.0
TAKEOFF_HOVER_THROTTLE = 0.5
# Stock app idles with the `AA … 55` snap packet every ~750 ms when the drone
# is unlocked/disarmed (RESUME state), instead of 25 Hz `0x66` idle frames.
IDLE_SNAP_INTERVAL_S = 0.75

ControlMode = Literal["latched", "abs", "touch"]
_EPSILON = 1e-6
_PASSIVE_SOURCES = {
    "failsafe",
    "init",
    "mode-switch",
    "armed",
    "released",
    "disarmed",
    "plugin-stop",
}
# One-shot model flags that the protocol adapter converts into timed pulses.
# They count as pending work before the first packet is built so a command
# issued while disarmed is not delayed to the next idle-snap tick.
_ONE_SHOT_MODEL_FLAGS = (
    "takeoff_flag",
    "land_flag",
    "stop_flag",
    "calibration_flag",
    "flip_flag",
)

EventSink = Callable[..., None]


@dataclass(frozen=True)
class ControlResult:
    """Structured outcome for control-plane mutations."""

    accepted: bool
    reason: str = "ok"
    message: str | None = None
    owner: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "reason": self.reason,
            "message": self.message,
            "owner": self.owner,
        }


class FlightController:
    """Single-writer 25 Hz control loop with source leases, arming and plugins.

    All mutable control state is protected by one re-entrant lock. External
    sources (UI pages, WebSocket clients, plugins) write through the public
    methods; the control loop is the only place that updates the RC model and
    builds/sends UDP packets. Sending happens outside the lock.
    """

    def __init__(
        self,
        model: BaseRCModel,
        protocol,
        update_rate: float = DEFAULT_CONTROL_RATE_HZ,
        frontend_timeout_s: float = FRONTEND_TIMEOUT_S,
        source_timeout_s: float = DEFAULT_SOURCE_TIMEOUT_S,
        *,
        log_controls: bool = True,
        event_sink: EventSink | None = None,
    ) -> None:
        self.model = model
        self.protocol = protocol
        self.update_interval = 1.0 / update_rate
        self.mode: ControlMode = "latched"
        self.running = True
        self.armed = False

        self.frontend_timeout_s = frontend_timeout_s
        self.source_timeout_s = max(frontend_timeout_s, source_timeout_s)
        self.throttle_dir = 0.0
        self.yaw_dir = 0.0
        self.pitch_dir = 0.0
        self.roll_dir = 0.0
        self.last_axes_ts = 0.0
        self.last_control_source = "init"
        self.owner_source: str | None = None
        self.log_controls = log_controls
        # Feature gates (wired from Settings by the runtime).
        self.enable_flip = False
        # Stock-app idle: send `AA … 55` snap packets while disarmed.
        self.idle_snap = True
        self._event_sink = event_sink

        self._lock = threading.RLock()
        self._plugins_allowed = False
        self._plugin_source: str | None = None
        self._plugin_stop_callback: Callable[[], None] | None = None
        self._takeoff_hover = False
        self._last_failsafe_log = 0.0
        self._last_log_time = 0.0

        # Loop metrics (updated by the control thread, read by status).
        self._loop_hz = 0.0
        self._loop_jitter_ms = 0.0
        self._ticks_total = 0
        self._last_tick_ts = 0.0
        self._last_packet_ts = 0.0
        self._packets_sent = 0
        self._packet_errors = 0

        self.control_thread: threading.Thread | None = None

    # ------------------------------------------------------------------ events
    def _emit(self, event: str, **fields: object) -> None:
        sink = self._event_sink
        if sink is None:
            return
        try:
            sink(event, **fields)
        except Exception:  # pragma: no cover - diagnostics must never break control
            logger.debug("[control] event sink failed", exc_info=True)

    def set_plugin_stop_callback(self, callback: Callable[[], None] | None) -> None:
        with self._lock:
            self._plugin_stop_callback = callback

    # ------------------------------------------------------------- lifecycle
    def start(self) -> None:
        with self._lock:
            if self.control_thread and self.control_thread.is_alive():
                return
            self.running = True
            self.control_thread = threading.Thread(
                target=self._control_loop, name="FlightControl", daemon=True
            )
            self.control_thread.start()

    def stop(self) -> None:
        with self._lock:
            self.running = False
            was_allowed = self._revoke_plugin_locked()
        if was_allowed:
            self._run_plugin_stop_callback()
        thread = self.control_thread
        if thread and thread.is_alive():
            thread.join(timeout=1.0)
        stop = getattr(self.protocol, "stop", None)
        if callable(stop):
            stop()

    def is_running(self) -> bool:
        return bool(self.control_thread and self.control_thread.is_alive())

    # --------------------------------------------------------------- helpers
    def _timeout_for(self, source: str) -> float:
        if source.startswith(("ui:", "ws:")) or source in {"frontend", "ui"}:
            return self.frontend_timeout_s
        return self.source_timeout_s

    def _owner_active_locked(self, now: float) -> bool:
        owner = self.owner_source
        if owner is None or owner in _PASSIVE_SOURCES:
            return False
        if self.last_axes_ts <= 0.0:
            return False
        return (now - self.last_axes_ts) <= self._timeout_for(owner)

    def _restore_strategy_locked(self, *, neutral_abs: bool = False) -> None:
        if self.mode == "latched":
            self.model.set_strategy(LatchedThrottleStrategy())
        elif neutral_abs:
            # On failsafe/reset in abs/touch mode use idle mapping until fresh
            # pilot input arrives so a lost client cannot command hover.
            self.model.set_strategy(LatchedThrottleStrategy())
        else:
            self.model.set_strategy(DirectStrategy())

    def _neutralise_locked(
        self, source_label: str, *, keep_hover: bool = False
    ) -> None:
        self.throttle_dir = 0.0
        self.yaw_dir = 0.0
        self.pitch_dir = 0.0
        self.roll_dir = 0.0
        self.model.reset()
        if keep_hover and self.armed and self.mode in {"abs", "touch"}:
            # Explicit touch-stick release in hover mode keeps centred direct
            # mapping (byte 128) instead of dropping to latched idle (byte 0).
            self.model.set_strategy(DirectStrategy())
        else:
            self._restore_strategy_locked(neutral_abs=True)
        self.owner_source = None
        self.last_control_source = source_label
        self.last_axes_ts = time.monotonic()
        self._takeoff_hover = False

    def _other_active_pilot_locked(self, source: str, now: float) -> str | None:
        """Return another pilot source currently owning controls, if any.

        Plugins are not pilots: manual commands/input are allowed to cancel a
        plugin. Passive sources and an empty/expired lease never block.
        """
        owner = self.owner_source
        if owner is None or owner in _PASSIVE_SOURCES or owner == source:
            return None
        if owner.startswith("plugin:"):
            return None
        if not self._owner_active_locked(now):
            return None
        return owner

    def _revoke_plugin_locked(self) -> bool:
        if not self._plugins_allowed and self._plugin_source is None:
            return False
        source = self._plugin_source
        self._plugins_allowed = False
        self._plugin_source = None
        if source is not None and self.owner_source == source:
            self.owner_source = None
        if isinstance(self.model.strategy, DirectStrategy):
            self._restore_strategy_locked()
        return True

    def _run_plugin_stop_callback(self) -> None:
        with self._lock:
            callback = self._plugin_stop_callback
        if callback is None:
            return
        try:
            callback()
        except Exception:
            logger.exception("[control] plugin stop callback failed")

    def _sync_protocol_armed_locked(self) -> None:
        """Mirror armed state into the protocol adapter (idle-snap packets)."""
        set_armed = getattr(self.protocol, "set_armed", None)
        if callable(set_armed):
            with contextlib.suppress(Exception):
                set_armed(self.armed)

    # ---------------------------------------------------------------- modes
    def set_mode(self, mode: ControlMode, source: str = "ui") -> bool:
        """Switch the control strategy and reset the stick model safely."""
        if mode not in {"latched", "abs", "touch"}:
            raise ValueError(f"Unsupported control mode: {mode!r}")
        was_allowed = False
        changed = False
        with self._lock:
            now = time.monotonic()
            if mode == self.mode:
                return True
            if (
                not self._plugins_allowed
                and self._owner_active_locked(now)
                and self.owner_source != source
            ):
                return False
            was_allowed = self._revoke_plugin_locked()
            self.mode = mode
            self.model.reset()
            self._restore_strategy_locked()
            self.owner_source = None
            self.last_control_source = "mode-switch"
            self.last_axes_ts = now
            self._takeoff_hover = False
            changed = True
        if was_allowed:
            self._run_plugin_stop_callback()
        if changed:
            self._emit("mode", mode=mode, source=source)
        return True

    def set_profile(self, name: str, source: str = "ui") -> bool:
        if name not in getattr(self.model, "PRESETS", {}):
            raise ValueError(f"Unknown profile: {name!r}")
        with self._lock:
            current = getattr(getattr(self.model, "profile", None), "name", None)
            if current == name:
                return True
            if self._other_active_pilot_locked(source, time.monotonic()) is not None:
                return False
            self.model.set_profile(name)
        self._emit("profile", profile=name, source=source)
        return True

    # ------------------------------------------------------------------ axes
    def set_axes_from(
        self,
        source: str,
        throttle: float,
        yaw: float,
        pitch: float,
        roll: float,
    ) -> bool:
        """Update all four stick axes atomically for *source*.

        Returns ``False`` when the input was rejected (disarmed, another pilot
        owns the active lease, or a plugin without permission tried to write).
        """
        values = (
            clamp_axis(throttle),
            clamp_axis(yaw),
            clamp_axis(pitch),
            clamp_axis(roll),
        )
        throttle_v, yaw_v, pitch_v, roll_v = values
        any_nonzero = any(abs(v) > _EPSILON for v in values)
        is_plugin = source.startswith("plugin:")
        now = time.monotonic()
        was_allowed = False
        accepted = False

        with self._lock:
            if is_plugin:
                if not self._plugins_allowed or source != self._plugin_source:
                    return False
                if self.owner_source not in (None, source):
                    return False
                self._assign_axes_locked(throttle_v, yaw_v, pitch_v, roll_v)
                self.owner_source = source
                self.last_axes_ts = now
                self.last_control_source = source
                return True

            if not self.armed:
                return False

            if self._plugins_allowed:
                # A latched all-zero neutral poll is not pilot activity and
                # must not cancel a running plugin. Any real input (or any
                # abs/touch message, where zero means hover) does.
                manual_activity = any_nonzero or self.mode in {"abs", "touch"}
                if not manual_activity:
                    return True
                was_allowed = self._revoke_plugin_locked()

            if (
                self.mode == "latched"
                and not any_nonzero
                and not self._takeoff_hover
            ):
                if self.owner_source == source:
                    self._neutralise_locked("released")
                accepted = True
            elif (
                self.mode == "latched"
                and self._takeoff_hover
                and not any_nonzero
            ):
                # Ignore the next neutral UI poll after Takeoff; hold hover
                # until the pilot actually changes throttle or presses Land.
                if self.owner_source in (None, source):
                    self._assign_axes_locked(
                        TAKEOFF_HOVER_THROTTLE, 0.0, 0.0, 0.0
                    )
                    self.owner_source = source
                    self.last_axes_ts = now
                    self.last_control_source = source
                accepted = True
            else:
                if (
                    self.owner_source is not None
                    and self.owner_source != source
                    and self._owner_active_locked(now)
                ):
                    accepted = False
                else:
                    if self._takeoff_hover and abs(throttle_v - TAKEOFF_HOVER_THROTTLE) > _EPSILON:
                        self._takeoff_hover = False
                    self._assign_axes_locked(throttle_v, yaw_v, pitch_v, roll_v)
                    if self.mode in {"abs", "touch"} and not isinstance(
                        self.model.strategy, DirectStrategy
                    ):
                        # Fresh gamepad/touch input re-enables absolute mapping
                        # after a failsafe/command neutralised the controls.
                        self.model.set_strategy(DirectStrategy())
                    self.owner_source = source
                    self.last_axes_ts = now
                    self.last_control_source = source
                    accepted = True

        if was_allowed:
            self._run_plugin_stop_callback()
            self._emit("plugin_cancelled", reason="manual_input", source=source)
        return accepted

    def _assign_axes_locked(
        self, throttle: float, yaw: float, pitch: float, roll: float
    ) -> None:
        self.throttle_dir = throttle
        self.yaw_dir = yaw
        self.pitch_dir = pitch
        self.roll_dir = roll

    def release_source(self, source: str, *, keep_hover: bool = False) -> bool:
        """Release *source*'s pilot lease; no-op when another source owns it.

        ``keep_hover`` is used by explicit touch-pad release: in abs/touch mode
        it keeps the centred DirectStrategy (hover) instead of dropping to the
        latched idle mapping. Hidden-tab/disconnect/failsafe paths keep the
        safe idle default.
        """
        if source.startswith("plugin:"):
            self.end_plugin(source.removeprefix("plugin:"))
            return True
        was_allowed = False
        released = False
        with self._lock:
            if self.owner_source != source:
                return False
            was_allowed = self._revoke_plugin_locked()
            self._neutralise_locked("released", keep_hover=keep_hover)
            released = True
        if was_allowed:
            self._run_plugin_stop_callback()
        return released

    def claim_control(self, source: str) -> ControlResult:
        """Explicitly take the pilot lease for *source* (Take control).

        This is the deliberate user override for a stuck/foreign lease or a
        running plugin: the previous plugin is cancelled and sticks are
        centred for the new owner. Arbitrary implicit takeovers via
        ``set_axes_from`` remain rejected while another pilot is active.
        """
        if (
            not source
            or source in _PASSIVE_SOURCES
            or source.startswith("plugin:")
        ):
            return ControlResult(False, "invalid_source", "Invalid control source")
        was_allowed = False
        previous: str | None = None
        with self._lock:
            if not self.armed:
                return ControlResult(
                    False, "disarmed", "Drone is disarmed; arm before taking control"
                )
            previous = self.owner_source
            was_allowed = self._revoke_plugin_locked()
            now = time.monotonic()
            self.model.reset()
            self._restore_strategy_locked()
            self._assign_axes_locked(0.0, 0.0, 0.0, 0.0)
            self.owner_source = source
            self.last_control_source = source
            self.last_axes_ts = now
            self._takeoff_hover = False
        if was_allowed:
            self._run_plugin_stop_callback()
            self._emit("plugin_cancelled", reason="control_claim", source=source)
        self._emit("control_claim", source=source, previous=previous)
        return ControlResult(True, "ok", owner=source)

    def release_control(self, source: str, *, keep_hover: bool = False) -> ControlResult:
        """Structured counterpart to :meth:`release_source`."""
        if source.startswith("plugin:"):
            name = source.removeprefix("plugin:")
            self.end_plugin(name)
            return ControlResult(True, "ok", owner=self.owner_source)
        if not self.release_source(source, keep_hover=keep_hover):
            return ControlResult(
                False,
                "not_owner",
                "This client does not own the active control lease",
                owner=self.owner_source,
            )
        self._emit("control_release", source=source)
        return ControlResult(True, "ok", owner=self.owner_source)

    def ownership(self) -> dict[str, Any]:
        """Current ownership visibility for the UI/API."""
        now = time.monotonic()
        with self._lock:
            owner = self.owner_source
            active = self._owner_active_locked(now)
            return {
                "owner": owner,
                "owner_active": active,
                "owner_is_plugin": bool(owner and owner.startswith("plugin:")),
                "armed": self.armed,
                "mode": self.mode,
                "last_control_source": self.last_control_source,
                "plugins_allowed": self._plugins_allowed,
            }

    def reset_controls(self) -> None:
        """Neutralise globally (failsafe/internal use) and stop plugins."""
        with self._lock:
            was_allowed = self._revoke_plugin_locked()
            self._neutralise_locked("failsafe")
            self.armed = False
            self._sync_protocol_armed_locked()
        if was_allowed:
            self._run_plugin_stop_callback()
        self._emit("failsafe", reason="reset_controls")

    # --------------------------------------------------------------- arming
    def arm(self, source: str = "ui") -> bool:
        """Arm the controller from a neutral state (preflight is caller's job)."""
        with self._lock:
            if self.armed:
                return True
            self.model.reset()
            self._assign_axes_locked(0.0, 0.0, 0.0, 0.0)
            self.owner_source = None
            self.last_control_source = "armed"
            self.last_axes_ts = time.monotonic()
            self._takeoff_hover = False
            self._restore_strategy_locked()
            self.armed = True
            self._sync_protocol_armed_locked()
        self._emit("arm", source=source)
        return True

    def disarm(self, source: str = "ui") -> None:
        with self._lock:
            was_allowed = self._revoke_plugin_locked()
            self._neutralise_locked("disarmed")
            self.armed = False
            self._sync_protocol_armed_locked()
        if was_allowed:
            self._run_plugin_stop_callback()
        self._emit("disarm", source=source)

    # -------------------------------------------------------------- plugins
    def begin_plugin(self, name: str) -> str:
        """Grant a plugin exclusive control; raises when unsafe."""
        source = f"plugin:{name}"
        with self._lock:
            if not self.armed:
                raise RuntimeError("Drone is disarmed; arm before starting a plugin")
            if self._plugins_allowed and self._plugin_source != source:
                raise RuntimeError("Another plugin is already running")
            now = time.monotonic()
            if (
                self.owner_source is not None
                and self.owner_source != source
                and self._owner_active_locked(now)
            ):
                raise RuntimeError("Another client is actively controlling")
            self._plugins_allowed = True
            self._plugin_source = source
            self.owner_source = source
            self.last_axes_ts = now
            self.last_control_source = source
            self._takeoff_hover = False
            self.model.reset()
            # Plugins command normalised amplitudes directly: keep their
            # legacy mapping untouched by pilot stick shaping/sensitivity.
            self.model.set_strategy(DirectStrategy(shaped=False))
            self._assign_axes_locked(0.0, 0.0, 0.0, 0.0)
        self._emit("plugin_begin", plugin=name)
        return source

    def end_plugin(self, name: str) -> None:
        source = f"plugin:{name}"
        with self._lock:
            owns_plugin = self._plugin_source == source
            if owns_plugin:
                self._plugins_allowed = False
                self._plugin_source = None
            if self.owner_source == source:
                self._assign_axes_locked(0.0, 0.0, 0.0, 0.0)
                self.model.reset()
                self._restore_strategy_locked()
                self.owner_source = None
                self.last_control_source = "plugin-stop"
                self.last_axes_ts = time.monotonic()
                self._takeoff_hover = False
        if owns_plugin:
            self._emit("plugin_end", plugin=name)

    # ------------------------------------------------------------- commands
    def try_command(self, name: str, source: str = "ui") -> ControlResult:
        """Trigger a one-shot command and return a structured outcome.

        Flight-affecting commands (takeoff/calibrate/toggle_headless) are
        rejected while another pilot actively owns the controls. Safety
        commands (land/estop) are always accepted from any source.
        """
        name = canonical_command(name)
        if name not in COMMANDS:
            raise ValueError(f"Unknown command: {name!r}")
        was_allowed = False
        result: ControlResult
        with self._lock:
            now = time.monotonic()
            other = self._other_active_pilot_locked(source, now)
            if name == "flip" and not self.enable_flip:
                result = ControlResult(
                    False,
                    "flip_disabled",
                    "Flip is disabled; enable FLIP_ENABLED to allow it",
                    owner=self.owner_source,
                )
            elif name in {"takeoff", "flip"} and not self.armed:
                result = ControlResult(
                    False,
                    "disarmed",
                    f"Drone is disarmed; arm before {name}",
                    owner=self.owner_source,
                )
            elif name not in SAFETY_COMMANDS and other is not None:
                result = ControlResult(
                    False,
                    "owned_by_other",
                    f"Another client ({other}) is actively controlling",
                    owner=other,
                )
            else:
                was_allowed = self._revoke_plugin_locked()
                if name == "takeoff":
                    hover_throttle = (
                        TAKEOFF_HOVER_THROTTLE if self.mode == "latched" else 0.0
                    )
                    self.model.reset()
                    self._restore_strategy_locked()
                    self._assign_axes_locked(hover_throttle, 0.0, 0.0, 0.0)
                    self.owner_source = source
                    self.last_axes_ts = now
                    self.last_control_source = source
                    self._takeoff_hover = self.mode == "latched"
                    self.model.takeoff()
                elif name == "flip":
                    # Stock app holds 0x08 for ~2 s around a full-stick
                    # deflection; the adapter pulses it for FLIP_TICKS.
                    self.model.flip()
                elif name == "land":
                    self._neutralise_locked("land")
                    self.armed = False
                    self._sync_protocol_armed_locked()
                    self.model.land()
                elif name == "estop":
                    self._neutralise_locked("estop")
                    self.armed = False
                    self._sync_protocol_armed_locked()
                    self.model.emergency_stop()
                elif name == "calibrate":
                    self._neutralise_locked("calibrate")
                    self.model.calibrate_gyro()
                elif name == "toggle_headless":
                    self.model.toggle_headless()
                result = ControlResult(True, "ok", owner=self.owner_source)
        if was_allowed:
            self._run_plugin_stop_callback()
            self._emit("plugin_cancelled", reason=f"command:{name}", source=source)
        if result.accepted:
            self._emit("command", command=name, source=source)
        return result

    def command(self, name: str, source: str = "ui") -> None:
        """Trigger a one-shot command; raises RuntimeError when rejected."""
        result = self.try_command(name, source=source)
        if not result.accepted:
            raise RuntimeError(result.message or result.reason)

    # --------------------------------------------------------------- status
    def snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            return {
                "mode": self.mode,
                "armed": self.armed,
                "source": self.last_control_source,
                "owner": self.owner_source,
                "owner_active": self._owner_active_locked(now),
                "owner_is_plugin": bool(
                    self.owner_source and self.owner_source.startswith("plugin:")
                ),
                "plugins_allowed": self._plugins_allowed,
                "plugin": (
                    self._plugin_source.removeprefix("plugin:")
                    if self._plugin_source
                    else None
                ),
                "frontend_timeout_s": self.frontend_timeout_s,
                "source_timeout_s": self.source_timeout_s,
                "last_axes_age_s": (
                    round(now - self.last_axes_ts, 2)
                    if self.last_axes_ts > 0
                    else None
                ),
                "axes": {
                    "throttle": round(self.throttle_dir, 3),
                    "yaw": round(self.yaw_dir, 3),
                    "pitch": round(self.pitch_dir, 3),
                    "roll": round(self.roll_dir, 3),
                },
            }

    def metrics(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            protocol_stats: dict[str, Any] = {}
            get_stats = getattr(self.protocol, "get_stats", None)
            if callable(get_stats):
                try:
                    protocol_stats = dict(get_stats())
                except Exception:  # pragma: no cover - stats only
                    protocol_stats = {}
            return {
                "loop_running": self.is_running(),
                "target_hz": round(1.0 / self.update_interval, 2),
                "loop_hz": round(self._loop_hz, 2),
                "jitter_ms": round(self._loop_jitter_ms, 2),
                "ticks_total": self._ticks_total,
                "packets_sent": self._packets_sent,
                "packet_send_errors": self._packet_errors,
                "last_packet_age_s": (
                    round(now - self._last_packet_ts, 2)
                    if self._last_packet_ts > 0
                    else None
                ),
                "protocol": protocol_stats,
            }

    # ----------------------------------------------------------- control loop
    def _control_loop(self) -> None:
        interval = self.update_interval
        previous = time.monotonic()
        next_deadline = previous
        snap_ticks = max(1, round(IDLE_SNAP_INTERVAL_S / interval)) if interval > 0 else 1
        tick_number = 0
        while self.running:
            tick_start = time.monotonic()
            dt = max(0.0, min(tick_start - previous, 0.5))
            previous = tick_start
            tick_number += 1

            was_allowed = False
            timed_out_source: str | None = None
            with self._lock:
                now = tick_start
                owner = self.owner_source
                if (
                    owner is not None
                    and owner not in _PASSIVE_SOURCES
                    and self.last_axes_ts > 0.0
                    and now - self.last_axes_ts > self._timeout_for(owner)
                ):
                    timed_out_source = owner
                    was_allowed = self._revoke_plugin_locked()
                    self._neutralise_locked("failsafe")
                    self.armed = False
                    self._sync_protocol_armed_locked()
                    if now - self._last_failsafe_log >= 5.0:
                        self._last_failsafe_log = now
                        logger.warning(
                            "[RC] %s input timeout (%.1fs) - axes neutralised",
                            owner,
                            self._timeout_for(owner),
                        )
                self.model.update(
                    dt,
                    {
                        "throttle": self.throttle_dir,
                        "yaw": self.yaw_dir,
                        "pitch": self.pitch_dir,
                        "roll": self.roll_dir,
                    },
                )
                packet: bytes | None = None
                # Stock-app idle: while disarmed, only send the `AA … 55` snap
                # packet every ~750 ms instead of 25 Hz `0x66` idle frames —
                # except while a one-shot flag pulse still needs to drain.
                idle_snapping = self.idle_snap and not self.armed
                draining = False
                if idle_snapping:
                    pending = getattr(self.protocol, "has_pending_pulses", None)
                    draining = (
                        callable(pending) and bool(pending())
                    ) or any(
                        bool(getattr(self.model, attr, False))
                        for attr in _ONE_SHOT_MODEL_FLAGS
                    )
                if not idle_snapping or draining or tick_number % snap_ticks == 0:
                    try:
                        packet = self.protocol.build_control_packet(self.model)
                    except Exception:  # pragma: no cover - transport hiccup
                        logger.debug("[RC] control packet build failed", exc_info=True)

            if timed_out_source is not None:
                self._emit("failsafe", reason="input_timeout", source=timed_out_source)
                if was_allowed:
                    self._run_plugin_stop_callback()
                    self._emit(
                        "plugin_cancelled", reason="failsafe", source=timed_out_source
                    )

            if packet is not None:
                try:
                    sent = self.protocol.send_control_packet(packet)
                    ok = sent is not False
                except Exception:  # pragma: no cover - transport hiccup
                    ok = False
                    logger.debug("[RC] control packet send failed", exc_info=True)
                with self._lock:
                    if ok:
                        self._packets_sent += 1
                        self._last_packet_ts = time.monotonic()
                    else:
                        self._packet_errors += 1

            # Loop timing metrics (exponential moving average).
            with self._lock:
                self._ticks_total += 1
                if self._last_tick_ts > 0.0:
                    actual_dt = tick_start - self._last_tick_ts
                    if actual_dt > 0.0:
                        instant_hz = 1.0 / actual_dt
                        if self._loop_hz <= 0.0:
                            self._loop_hz = instant_hz
                        else:
                            self._loop_hz = self._loop_hz * 0.9 + instant_hz * 0.1
                        jitter_ms = abs(actual_dt - interval) * 1000.0
                        if self._loop_jitter_ms <= 0.0:
                            self._loop_jitter_ms = jitter_ms
                        else:
                            self._loop_jitter_ms = (
                                self._loop_jitter_ms * 0.9 + jitter_ms * 0.1
                            )
                self._last_tick_ts = tick_start

            if self.log_controls and tick_start - self._last_log_time >= 0.5:
                self._last_log_time = tick_start
                try:
                    with self._lock:
                        state = self.model.get_control_state()
                        logger.debug(
                            "[RC-Loop] src=%-14s T=%+.2f Y=%+.2f P=%+.2f R=%+.2f | raw=%s",
                            self.last_control_source,
                            self.throttle_dir,
                            self.yaw_dir,
                            self.pitch_dir,
                            self.roll_dir,
                            state,
                        )
                except Exception:  # pragma: no cover - logging only
                    logger.debug("[RC-Loop] state log failed", exc_info=True)

            # Deadline-based 25 Hz scheduling (no cumulative drift).
            next_deadline += interval
            after = time.monotonic()
            sleep_for = next_deadline - after
            if sleep_for > 0.0:
                time.sleep(sleep_for)
            elif sleep_for < -interval:
                # We fell more than one period behind (e.g. host pause); reset
                # the deadline instead of bursting to catch up.
                next_deadline = after
