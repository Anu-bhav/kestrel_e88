from __future__ import annotations

import asyncio
import json
import math
import time
import uuid
from typing import Any, Literal

from nicegui import background_tasks, ui

from kestrel_e88.control.axes import clamp_axis
from kestrel_e88.services.input_config import (
    INPUT_ACTIONS,
    InputConfig,
    parse_input_config_json,
)
from kestrel_e88.services.video import frame_is_live
from kestrel_e88.web.console_state import MODE_LABELS, ConsoleInput

VIDEO_STALE_AFTER_S = 2.0
RAW_FEED_URL = "/mjpeg"
ENHANCED_FEED_URL = "/mjpeg/enhanced"
KEY_OPTIONS = [
    "w",
    "a",
    "s",
    "d",
    "q",
    "e",
    "r",
    "f",
    "i",
    "j",
    "k",
    "l",
    "u",
    "o",
    "p",
    "ArrowUp",
    "ArrowDown",
    "ArrowLeft",
    "ArrowRight",
]
ACTION_LABELS = {
    "pitch_up": "Pitch up",
    "pitch_down": "Pitch down",
    "roll_left": "Roll left",
    "roll_right": "Roll right",
    "yaw_left": "Yaw left",
    "yaw_right": "Yaw right",
    "throttle_up": "Throttle up",
    "throttle_down": "Throttle down",
}
SHORTCUT_KEY_LABELS = {
    "ArrowUp": "↑",
    "ArrowDown": "↓",
    "ArrowLeft": "←",
    "ArrowRight": "→",
}


def _shortcut_text(config: InputConfig) -> str:
    """Compact keyboard legend derived from the active key bindings."""

    def key(action: str) -> str:
        keys = config.key_bindings.get(action) or []
        raw = keys[0] if keys else "?"
        return SHORTCUT_KEY_LABELS.get(raw, raw.upper() if len(raw) == 1 else raw)

    return (
        f"Move {key('pitch_up')}{key('roll_left')}{key('pitch_down')}{key('roll_right')}"
        f" · Yaw {key('yaw_left')}/{key('yaw_right')}"
        f" · Throttle {key('throttle_up')}/{key('throttle_down')}"
        " · Space E-Stop"
    )


def _axes_text(axes: dict[str, float]) -> str:
    return (
        f"T {axes['throttle']:+.2f}  Y {axes['yaw']:+.2f}  "
        f"P {axes['pitch']:+.2f}  R {axes['roll']:+.2f}"
    )


def video_is_live(
    latest_frame_ts: float,
    now: float,
    stale_after_s: float = VIDEO_STALE_AFTER_S,
) -> bool:
    """Return True when a frame arrived recently enough to show live video."""
    return latest_frame_ts > 0.0 and (now - latest_frame_ts) <= stale_after_s


def touch_release_text(config: InputConfig) -> str:
    """Human-readable description of the configured touch lift-off behaviour."""
    if config.touch_release_mode == "hover":
        return "Touch lift-off: Hover — centred sticks stay at hover (byte 128)"
    return "Touch lift-off: Idle — sticks drop to latched idle (byte 0)"


def plugin_status_text(status: dict[str, Any] | None) -> str:
    """Format PluginManager.status() for the console's plugin line."""
    if status is None:
        return "Plugins disabled"
    running = list(status.get("running") or [])
    phases = status.get("phases") or {}
    countdowns = status.get("countdown_s") or {}
    if running:
        parts: list[str] = []
        for name in running:
            if phases.get(name) == "countdown":
                remaining = float(countdowns.get(name, 0.0))
                parts.append(f"{name} starts in {remaining:.1f} s")
            else:
                parts.append(f"{name} running")
        return "Plugins: " + "; ".join(parts)
    last = status.get("last_abort")
    if isinstance(last, dict) and last.get("plugin"):
        return (
            f"Plugins: idle (last abort: {last['plugin']} — {last.get('reason')})"
        )
    return "Plugins: idle"


def enhanced_status_text(health: dict[str, Any]) -> str:
    """Format VideoPipeline.health_snapshot() enhancer state for the console."""
    enhancer = health.get("enhancer") or {}
    enhanced = health.get("enhanced") or {}
    state = str(enhancer.get("state", "disabled"))
    if state == "disabled":
        return "Enhanced stream: disabled (raw only)"
    parts = [f"Enhanced stream: {state}"]
    if state in {"fallback", "degraded"}:
        reason = enhancer.get("last_failure_reason") or "unknown"
        parts.append(f"reason {reason}")
    if int(enhancer.get("timeout_total", 0) or 0) > 0:
        parts.append(f"timeouts {enhancer['timeout_total']}")
    if enhanced.get("stalled"):
        parts.append("stalled")
    if enhanced.get("fallback"):
        parts.append("serving raw")
    return " | ".join(parts)


def recording_stop_message(
    result: Any,
) -> tuple[str, Literal["positive", "negative", "warning"]]:
    """Return ``(message, notify_kind)`` for a RecordingResult (or None)."""
    if result is None:
        return "Not recording", "warning"
    if getattr(result, "status", None) == "failed":
        error = getattr(result, "error", None) or "unknown error"
        return f"Recording failed: {error}", "negative"
    fps_text = f"{result.fps:.1f} fps"
    if not result.fps_measured:
        fps_text += " (estimated)"
    frames = "frame" if result.frames_written == 1 else "frames"
    return (
        f"Stopped recording: {result.filename} "
        f"({result.frames_written} {frames}, {fps_text})",
        "positive",
    )


def _axis_box_html(x: float, y: float, kind: str = "move") -> str:
    """One HUD pad with a dot at (x, y), both clamped to -1..+1.

    ``kind`` selects the accent tint (``move`` = emerald, ``turn`` = sky) and
    ``--axis-mag`` scales the dot's glow with stick deflection.
    """
    x = clamp_axis(x)
    y = clamp_axis(y)
    # 32% travel keeps the glowing puck (and its halo ring) inside the pad's
    # rounded corners even at full diagonal deflection.
    left = 50.0 + x * 32.0
    top = 50.0 - y * 32.0
    mag = min(1.0, math.hypot(x, y))
    return (
        f'<div class="axis-box axis-box--{kind}" style="--axis-mag:{mag:.2f}">'
        '<span class="axis-chevron axis-chevron--n"></span>'
        '<span class="axis-chevron axis-chevron--e"></span>'
        '<span class="axis-chevron axis-chevron--s"></span>'
        '<span class="axis-chevron axis-chevron--w"></span>'
        '<span class="axis-ring"></span>'
        f'<div class="axis-dot" style="left:{left:.1f}%;top:{top:.1f}%"></div>'
        "</div>"
    )


def _axis_pair_html(axes: dict[str, float]) -> str:
    """The two axis quadrants: roll/pitch (move) and yaw/throttle (turn/alt)."""
    return (
        '<div class="axis-pair">'
        '<div class="axis-unit">'
        f'{_axis_box_html(axes["roll"], axes["pitch"], "move")}'
        '<span class="axis-caption">Move · Roll / Pitch</span>'
        "</div>"
        '<div class="axis-unit">'
        f'{_axis_box_html(axes["yaw"], axes["throttle"], "turn")}'
        '<span class="axis-caption">Turn / Alt · Yaw / Throttle</span>'
        "</div>"
        "</div>"
    )


def _action_button(
    text: str,
    on_click: Any,
    *extra_classes: str,
) -> Any:
    button = ui.button(text, on_click=on_click, color=None).classes("ctl-btn")
    if extra_classes:
        button.classes(" ".join(extra_classes))
    return button.props("unelevated no-caps rounded")


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def register_ui(app: Any) -> None:
    """Register the NiceGUI console page, reading core from app.state at request time."""

    @ui.page("/", viewport="width=device-width, initial-scale=1, viewport-fit=cover")
    def index() -> None:
        core = getattr(app.state, "core", None)
        if core is None:
            ui.label("Kestrel E88 is starting…")
            return
        _render_console(core)


def _render_console(core: Any) -> None:
    client_id = uuid.uuid4().hex[:16]
    source = f"ui:{client_id}"
    initial_config: InputConfig = core.input_config.get()
    config_json = json.dumps(initial_config.model_dump()).replace("</", "<\\/")
    input_state = ConsoleInput(
        core.controller, source, initial_config, arm=core.arm
    )
    input_state.sync_from_controller()
    ui.add_head_html(
        '<link rel="stylesheet" href="/static/app.css">'
        '<meta name="theme-color" content="#04070d">'
        f"<script>window.e88ClientId={json.dumps(client_id)};"
        f"window.e88InputConfig={config_json};</script>"
    )
    ui.add_body_html(
        '<script src="/static/input.js" defer></script>'
        '<script src="/static/console.js" defer></script>'
    )
    ui.dark_mode(True)

    state: dict[str, Any] = {
        "hidden": False,
        "video_live": False,
        "video_mode": "raw",
        "recording": False,
        "last_poll_ts": time.monotonic(),
        "input_config": initial_config,
        "profile": initial_config.profile,
        "armed": False,
        "armed_ui": None,
        "ready_ui": None,
        "link_warn_ui": None,
        "plugins_ui": (),
        "updating_ui": False,
        "status_tick": 0,
        "captures_cache": None,
        "plugin_buttons": {},
        "rendered_mode": input_state.mode,
    }
    shown: dict[str, Any] = {}
    invert_switches: dict[str, Any] = {}
    binding_selects: dict[str, Any] = {}

    def show_text(element: Any, text: str, key: str) -> None:
        if shown.get(key) != text:
            shown[key] = text
            element.set_text(text)

    def show_html(element: Any, content: str, key: str) -> None:
        if shown.get(key) != content:
            shown[key] = content
            element.set_content(content)

    def render_axes() -> None:
        show_html(
            axis_indicators,
            _axis_pair_html(input_state.display_axes),
            "axis_pair",
        )
        show_text(axes_label, _axes_text(input_state.display_axes), "axes")

    def sync_mode_ui() -> None:
        if input_state.mode == state["rendered_mode"]:
            return
        state["rendered_mode"] = input_state.mode
        state["updating_ui"] = True
        try:
            mode_toggle.value = input_state.mode
        finally:
            state["updating_ui"] = False
        # Toggle in the browser so NiceGUI never rewrites console-root's class
        # attribute and drops the client-managed "panel-open" drawer state.
        touch_mode = "true" if input_state.mode == "touch" else "false"
        background_tasks.create(
            ui.run_javascript(
                "document.querySelector('.console-root')"
                f"?.classList.toggle('touch-mode', {touch_mode});"
            )
        )

    def release_lease(*, keep_hover: bool = False) -> None:
        input_state.release_lease(keep_hover=keep_hover)
        render_axes()
        sync_mode_ui()

    def push_input_config_to_browser() -> None:
        payload = json.dumps(state["input_config"].model_dump()).replace("</", "<\\/")
        background_tasks.create(
            ui.run_javascript(f"window.e88InputConfig = {payload};")
        )

    def refresh_input_controls() -> None:
        """Mirror the saved input config into every tuning widget."""
        cfg: InputConfig = state["input_config"]
        state["updating_ui"] = True
        try:
            profile_toggle.value = cfg.profile
            deadzone_label.set_text(f"Deadzone: {cfg.deadzone:.2f}")
            deadzone_slider.value = cfg.deadzone
            stick_sensitivity_label.set_text(
                f"Stick sensitivity (cyclic/yaw): {cfg.stick_sensitivity:.2f}"
            )
            stick_sensitivity_slider.value = cfg.stick_sensitivity
            for axis, switch in invert_switches.items():
                switch.value = bool(getattr(cfg, f"invert_{axis}"))
            for axis, slider in trim_sliders.items():
                slider.value = int(getattr(cfg, f"trim_{axis}"))
            touch_release_toggle.value = cfg.touch_release_mode
            for action, select in binding_selects.items():
                keys = cfg.key_bindings.get(action) or ["w"]
                current = keys[0]
                select.set_options(
                    sorted(set(KEY_OPTIONS) | {current}), value=current
                )
        finally:
            state["updating_ui"] = False
        show_text(touch_release_label, touch_release_text(cfg), "touch-release")
        show_text(shortcut_label, _shortcut_text(cfg), "shortcut-legend")

    def apply_config_changes(changes: dict[str, Any]) -> None:
        data = state["input_config"].model_dump()
        data.update(changes)
        try:
            saved = core.update_input_config(data, source=source)
        except Exception as exc:
            ui.notify(f"Invalid input config: {exc}", type="negative")
            refresh_input_controls()
            return
        state["input_config"] = saved
        state["profile"] = saved.profile
        input_state.set_config(saved)
        refresh_input_controls()
        push_input_config_to_browser()
        update_status()

    def set_profile(profile: str) -> None:
        if state["updating_ui"]:
            return
        apply_config_changes({"profile": profile})

    def set_deadzone(value: float) -> None:
        if state["updating_ui"]:
            return
        apply_config_changes({"deadzone": round(float(value), 3)})

    def set_stick_sensitivity(value: float) -> None:
        if state["updating_ui"]:
            return
        apply_config_changes({"stick_sensitivity": round(float(value), 2)})

    def set_invert(axis: str, value: bool) -> None:
        if state["updating_ui"]:
            return
        apply_config_changes({f"invert_{axis}": bool(value)})

    def set_touch_release_mode(mode: str) -> None:
        if state["updating_ui"]:
            return
        apply_config_changes({"touch_release_mode": mode})

    def set_trim(axis: str, value: float) -> None:
        if state["updating_ui"]:
            return
        apply_config_changes({f"trim_{axis}": round(float(value))})

    def set_key_binding(action: str, key: str) -> None:
        if state["updating_ui"]:
            return
        bindings = {
            name: list(keys)
            for name, keys in state["input_config"].key_bindings.items()
        }
        bindings[action] = [key]
        apply_config_changes({"key_bindings": bindings})

    def reset_input_config() -> None:
        try:
            saved = core.reset_input_config(source=source)
        except Exception as exc:
            ui.notify(f"Reset failed: {exc}", type="negative")
            return
        state["input_config"] = saved
        state["profile"] = saved.profile
        input_state.set_config(saved)
        refresh_input_controls()
        push_input_config_to_browser()
        ui.notify("Input tuning reset to defaults", type="positive")
        update_status()

    async def import_input_config(event: Any) -> None:
        try:
            payload = await event.file.read()
            config = parse_input_config_json(payload)
            saved = await asyncio.to_thread(core.update_input_config, config, source)
        except Exception as exc:
            ui.notify(f"Import failed: {exc}", type="negative")
            return
        state["input_config"] = saved
        state["profile"] = saved.profile
        input_state.set_config(saved)
        refresh_input_controls()
        push_input_config_to_browser()
        ui.notify("Input tuning imported", type="positive")
        update_status()

    def send_command(command: str, *, notify_errors: bool = True) -> bool:
        try:
            accepted, notice = input_state.send_command(
                command, notify_errors=notify_errors
            )
        except Exception as exc:
            if notify_errors:
                ui.notify(f"Command failed: {exc}", type="negative")
            input_state.sync_from_controller()
            render_axes()
            return False
        if notice is not None and notify_errors:
            ui.notify(notice.message, type=notice.kind)
        render_axes()
        sync_mode_ui()
        if accepted:
            update_status()
        return accepted

    def arm_drone() -> None:
        send_command("arm")

    def disarm_drone() -> None:
        core.disarm(source=source)
        input_state.reset_local()
        input_state.sync_from_controller()
        render_axes()
        ui.notify("Disarmed", type="positive")
        update_status()

    def take_control() -> None:
        result = input_state.claim_control()
        if result.accepted:
            ui.notify("You now have control", type="positive")
        else:
            ui.notify(result.message or "Could not take control", type="warning")
        render_axes()
        sync_mode_ui()
        update_status()

    def release_control() -> None:
        result = input_state.release_control()
        if result.accepted:
            ui.notify("Control released", type="positive")
        else:
            ui.notify(result.message or "You do not own control", type="warning")
        render_axes()
        sync_mode_ui()
        update_status()

    def set_mode(mode: str) -> None:
        if state["updating_ui"]:
            return
        ok, notice = input_state.set_mode(mode)
        if notice is not None:
            ui.notify(notice.message, type=notice.kind)
        if not ok:
            # Snap the toggle back to the controller's actual mode.
            state["updating_ui"] = True
            try:
                mode_toggle.value = input_state.mode
            finally:
                state["updating_ui"] = False
        render_axes()
        sync_mode_ui()
        update_status()

    def set_video_mode(mode: str) -> None:
        """Switch the console between the enhanced and raw display streams."""
        if mode not in {"enhanced", "raw"} or mode == state["video_mode"]:
            return
        state["video_mode"] = mode
        url = ENHANCED_FEED_URL if mode == "enhanced" else RAW_FEED_URL
        video_feed.props(f'src="{url}"')

    async def reset_enhancement() -> None:
        ok = await asyncio.to_thread(core.pipeline.reset_enhancement)
        if ok:
            ui.notify("Enhanced stream reset", type="positive")
        else:
            ui.notify("Enhancement is disabled", type="warning")
        update_status()

    def rotate_camera_feed() -> None:
        """Stock-app `Bx` video-port command (flips the camera image)."""
        try:
            sent = core.receiver.send_camera_command("rotate")
        except Exception as exc:  # pragma: no cover - defensive UI guard
            sent = False
            ui.notify(f"Rotate failed: {exc}", type="negative")
        if sent:
            ui.notify("Rotate command sent", type="positive")
        else:
            ui.notify("Video receiver is not running", type="warning")

    async def take_photo() -> None:
        frame = core.pipeline.latest_frame
        if frame is None:
            ui.notify("No video frame yet", type="warning")
            return
        if not frame_is_live(core.pipeline.latest_frame_ts, time.monotonic()):
            ui.notify("Video stream is stale — photo not saved", type="warning")
            return
        filename = await asyncio.to_thread(core.capture.save_photo, frame)
        ui.notify(f"Saved {filename}", type="positive")
        await refresh_captures()

    async def toggle_recording() -> None:
        if core.capture.is_recording():
            result = await asyncio.to_thread(core.capture.stop_recording)
            message, kind = recording_stop_message(result)
            ui.notify(message, type=kind)
        else:
            try:
                await asyncio.to_thread(core.capture.start_recording)
            except RuntimeError as exc:
                ui.notify(str(exc), type="warning")
            else:
                ui.notify("Recording started", type="positive")
        update_status()
        await refresh_captures()

    async def delete_capture(name: str) -> None:
        try:
            deleted = await asyncio.to_thread(core.capture.delete, name)
        except RuntimeError as exc:
            ui.notify(str(exc), type="warning")
            return
        if deleted:
            ui.notify(f"Deleted {name}", type="positive")
        await refresh_captures()

    async def refresh_captures() -> None:
        captures = await asyncio.to_thread(core.capture.list_captures)
        if captures == state["captures_cache"]:
            return
        state["captures_cache"] = captures
        capture_list.clear()
        with capture_list:
            if not captures:
                ui.label("No captures yet").classes("capture-empty")
                return
            for item in captures:
                with ui.element("div").classes("capture-row"):
                    with ui.element("div").classes("capture-meta"):
                        ui.label(item["name"]).classes("capture-name")
                        ui.label(_format_size(int(item["size_bytes"]))).classes(
                            "capture-size"
                        )
                    with ui.element("div").classes("capture-actions"):
                        ui.link("Download", item["url"]).classes("capture-download").props(
                            "download"
                        )
                        ui.button(
                            "Delete",
                            on_click=lambda name=item["name"]: delete_capture(name),
                            color=None,
                        ).classes("capture-delete").props("flat dense no-caps")

    async def toggle_plugin(name: str) -> None:
        if core.plugins is None:
            return
        try:
            if name in core.plugins.running():
                await asyncio.to_thread(core.plugins.stop, name)
            else:
                await asyncio.to_thread(core.plugins.start, name)
        except Exception as exc:
            ui.notify(str(exc), type="warning")
        input_state.sync_from_controller()
        render_axes()
        update_status()

    root_classes = (
        "console-root touch-mode" if input_state.mode == "touch" else "console-root"
    )
    with ui.element("div").classes(root_classes):
        with ui.element("div").classes("media-column") as media_column:
            # Simulated frame is shown until validated live frames arrive; the
            # live /mjpeg image then fades in on top and the placeholder hides.
            # The console defaults to the untouched raw /mjpeg feed; the Video
            # toggle can switch to the opt-in enhanced /mjpeg/enhanced stream.
            ui.element("img").classes("video-placeholder").props(
                'src="/static/fake_frame.svg" alt="" aria-hidden="true"'
            )
            video_feed = ui.element("img").classes("video-feed").props(
                f'src="{RAW_FEED_URL}" alt="Live drone video feed"'
            )
            with ui.element("header").classes("status-overlay"):
                with ui.element("div").classes("status-left"):
                    ui.label("Kestrel E88").classes("brand")
                    status_mode_label = ui.label("").classes("status-pill mode-pill")
                    status_rec_label = ui.label("REC").classes(
                        "status-pill aux-pill rec-pill"
                    ).props('role="status" aria-label="Recording in progress"')
                    status_plugin_label = ui.label("").classes(
                        "status-pill aux-pill plugin-pill"
                    ).props('role="status"')
                with ui.element("div").classes("status-center"):
                    axes_label = ui.label("").classes("axes-readout")
                with ui.element("div").classes("status-right"):
                    status_safety_label = ui.label("DISARMED").classes(
                        "status-pill safety-pill"
                    ).props('role="status" aria-live="polite"')
                    ui.label("Input offline").classes("status-pill input-pill").props(
                        'role="status"'
                    )
                    status_link_label = ui.label("").classes("status-pill link-pill")
                    status_gamepad_label = ui.label("").classes(
                        "status-pill gamepad-pill"
                    )
            axis_indicators = ui.html(
                _axis_pair_html(input_state.display_axes), sanitize=False
            ).classes("axis-overlay")
            ui.html(
                '<div class="touch-pads" role="group" aria-label="Touch joysticks">'
                '<div class="touch-pad" id="touch-left" data-pad="left" '
                'role="group" aria-label="Yaw and throttle joystick">'
                '<div class="touch-knob"></div>'
                '<span class="touch-caption">Yaw / Throttle</span></div>'
                '<div class="touch-pad" id="touch-right" data-pad="right" '
                'role="group" aria-label="Roll and pitch joystick">'
                '<div class="touch-knob"></div>'
                '<span class="touch-caption">Roll / Pitch</span></div>'
                "</div>",
                sanitize=False,
            ).classes("touch-overlay")

        ui.element("div").classes("panel-backdrop").props('aria-hidden="true"')

        with ui.element("aside").classes("controls-panel").props(
            'id="controls-panel" aria-label="Flight controls"'
        ):
            with ui.element("div").classes("panel-head"):
                ui.label("Controls").classes("panel-title")
                with ui.element("button").classes("panel-close").props(
                    'type="button" id="controls-close" aria-label="Hide controls"'
                ):
                    ui.html("&times;", sanitize=False).classes("close-glyph")

            with ui.element("section").classes("panel-section"):
                ui.label("Safety").classes("section-label")
                safety_label = ui.label("Disarmed").classes("safety-state")
                safety_preflight_label = ui.label("").classes("preflight-text")
                with ui.element("div").classes("btn-grid safety-grid"):
                    _action_button("Arm", arm_drone, "arm-btn")
                    _action_button("Disarm", disarm_drone, "disarm-btn")

            with ui.element("section").classes("panel-section"):
                ui.label("Input").classes("section-label")
                mode_toggle = (
                    ui.toggle(
                        {
                            "latched": "Keyboard",
                            "abs": "Gamepad",
                            "touch": "Touch",
                        },
                        value=input_state.mode,
                        on_change=lambda e: set_mode(e.value),
                    )
                    .classes("segmented mode-toggle")
                    .props("toggle-color=transparent")
                )
                owner_label = ui.label("").classes("owner-line")
                with ui.element("div").classes("btn-grid owner-grid"):
                    _action_button("Take control", take_control, "take-control-btn")
                    _action_button(
                        "Release control", release_control, "release-control-btn"
                    )
                shortcut_label = ui.label("").classes("shortcut-legend")
                show_text(shortcut_label, _shortcut_text(initial_config), "shortcut-legend")

            with ui.element("section").classes("panel-section"):
                ui.label("Flight").classes("section-label")
                with ui.element("div").classes("btn-grid flight-grid"):
                    _action_button(
                        "Takeoff",
                        lambda: send_command("takeoff"),
                        "takeoff-btn",
                    )
                    _action_button("Land", lambda: send_command("land"), "land-btn")
                    _action_button("E-Stop", lambda: send_command("estop"), "estop-btn")
                    _action_button("Headless", lambda: send_command("toggle_headless"))
                    _action_button("Calibrate", lambda: send_command("calibrate"))
                    if getattr(core.controller, "enable_flip", False):
                        _action_button("Flip", lambda: send_command("flip"))

            with ui.element("section").classes("panel-section"):
                ui.label("Flight profile").classes("section-label")
                profile_toggle = (
                    ui.toggle(
                        {
                            "precise": "Precise",
                            "normal": "Normal",
                            "aggressive": "Aggressive",
                        },
                        value=initial_config.profile,
                        on_change=lambda e: set_profile(e.value),
                    )
                    .classes("segmented profile-toggle")
                    .props("toggle-color=transparent")
                )

            with ui.element("section").classes("panel-section"):
                ui.label("Video").classes("section-label")
                (
                    ui.toggle(
                        {"raw": "Raw", "enhanced": "Enhanced"},
                        value="raw",
                        on_change=lambda e: set_video_mode(e.value),
                    )
                    .classes("segmented video-toggle")
                    .props("toggle-color=transparent")
                )
                enhanced_status_label = ui.label("").classes("diag-line enhanced-status")
                _action_button(
                    "Reset enhanced", reset_enhancement, "reset-enhanced-btn"
                )
                _action_button("Rotate feed", rotate_camera_feed, "rotate-feed-btn")

            with ui.element("section").classes("panel-section"):
                ui.label("Capture").classes("section-label")
                with ui.element("div").classes("btn-grid capture-grid"):
                    _action_button("Photo", take_photo)
                    record_button = _action_button("Record", toggle_recording, "record-btn")
                capture_list = ui.column().classes("capture-list")

            if core.plugins is not None:
                with ui.element("section").classes("panel-section"):
                    ui.label("Plugins").classes("section-label")
                    plugin_status_label = ui.label("").classes("diag-line plugin-status")
                    with ui.element("div").classes("btn-grid plugin-grid"):
                        for plugin_name in core.plugins.available():
                            state["plugin_buttons"][plugin_name] = _action_button(
                                plugin_name,
                                lambda name=plugin_name: toggle_plugin(name),
                            )

            with ui.element("details").classes("panel-section collapsible"):
                with ui.element("summary").classes("section-label collapsible-summary"):
                    ui.label("Input tuning")
                deadzone_label = ui.label(
                    f"Deadzone: {initial_config.deadzone:.2f}"
                ).classes("tuning-label")
                deadzone_slider = ui.slider(
                    min=0.0,
                    max=0.4,
                    step=0.01,
                    value=initial_config.deadzone,
                    on_change=lambda e: set_deadzone(e.value),
                ).classes("tuning-slider")
                stick_sensitivity_label = ui.label(
                    "Stick sensitivity (cyclic/yaw): "
                    f"{initial_config.stick_sensitivity:.2f}"
                ).classes("tuning-label")
                stick_sensitivity_slider = ui.slider(
                    min=0.3,
                    max=1.0,
                    step=0.05,
                    value=initial_config.stick_sensitivity,
                    on_change=lambda e: set_stick_sensitivity(e.value),
                ).classes("tuning-slider")
                with ui.element("div").classes("switch-grid"):
                    for axis, label in (
                        ("throttle", "Invert throttle"),
                        ("yaw", "Invert yaw"),
                        ("pitch", "Invert pitch"),
                        ("roll", "Invert roll"),
                    ):
                        invert_switches[axis] = ui.switch(
                            label,
                            value=bool(getattr(initial_config, f"invert_{axis}")),
                            on_change=lambda e, axis=axis: set_invert(axis, e.value),
                        ).classes("tuning-switch")
                ui.label("Trims (stock finetune ±15)").classes("tuning-label")
                trim_sliders: dict[str, Any] = {}
                for axis, label in (
                    ("yaw", "Yaw trim"),
                    ("roll", "Roll trim"),
                    ("pitch", "Pitch trim"),
                ):
                    with ui.element("div").classes("binding-row"):
                        ui.label(label).classes("binding-label")
                        trim_sliders[axis] = ui.slider(
                            min=-15,
                            max=15,
                            step=1,
                            value=int(getattr(initial_config, f"trim_{axis}")),
                            on_change=lambda e, axis=axis: set_trim(axis, e.value),
                        ).classes("tuning-slider trim-slider")
                ui.label("Touch lift-off").classes("tuning-label")
                touch_release_toggle = (
                    ui.toggle(
                        {"hover": "Hover", "idle": "Idle"},
                        value=initial_config.touch_release_mode,
                        on_change=lambda e: set_touch_release_mode(e.value),
                    )
                    .classes("segmented touch-release-toggle")
                    .props("toggle-color=transparent")
                )
                touch_release_label = ui.label(
                    touch_release_text(initial_config)
                ).classes("tuning-label touch-release-label")
                for action in INPUT_ACTIONS:
                    current_keys = initial_config.key_bindings.get(action, ["w"])
                    current = current_keys[0]
                    options = sorted(set(KEY_OPTIONS) | {current})
                    with ui.element("div").classes("binding-row"):
                        ui.label(ACTION_LABELS.get(action, action)).classes("binding-label")
                        binding_selects[action] = ui.select(
                            options,
                            value=current,
                            on_change=lambda e, action=action: set_key_binding(action, e.value),
                        ).classes("binding-select").props("dense options-dense")
                with ui.element("div").classes("tuning-actions"):
                    _action_button("Reset tuning", reset_input_config, "reset-input-btn")
                    ui.link("Export JSON", "/input/config/export").classes(
                        "tuning-export"
                    ).props("download")
                ui.upload(
                    label="Import JSON",
                    on_upload=import_input_config,
                    auto_upload=True,
                    max_file_size=64 * 1024,
                ).classes("tuning-upload").props('accept=".json,application/json" flat dense')

            with ui.element("details").classes("panel-section collapsible"):
                with ui.element("summary").classes("section-label collapsible-summary"):
                    ui.label("Diagnostics")
                diag_loop_label = ui.label("").classes("diag-line")
                diag_video_label = ui.label("").classes("diag-line")
                diag_enhance_label = ui.label("").classes("diag-line")
                diag_events_label = ui.label("").classes("diag-line")
                ui.link("Download diagnostics", "/diagnostics/export").classes(
                    "diag-download"
                ).props("download")

        with ui.element("button").classes("controls-handle").props(
            'type="button" id="controls-toggle" aria-controls="controls-panel" '
            'aria-expanded="false" aria-label="Toggle controls"'
        ):
            ui.html(
                '<span class="handle-icon" aria-hidden="true">'
                "<span></span><span></span><span></span></span>"
                '<span class="handle-label">Controls</span>',
                sanitize=False,
            ).classes("handle-content")

    def poll_input() -> None:
        now = time.monotonic()
        latest = core.ui_input.latest(client_id, now)
        if latest is None:
            state["last_poll_ts"] = now
            if input_state.release_on_no_snapshot():
                render_axes()
                sync_mode_ui()
            return
        snapshot, _age = latest
        outcome = input_state.poll(
            snapshot, now=now, last_poll_ts=state["last_poll_ts"]
        )
        state["last_poll_ts"] = now
        for notice in outcome.notices:
            ui.notify(notice.message, type=notice.kind)
        render_axes()
        sync_mode_ui()

    def update_status() -> None:
        input_state.sync_from_controller()
        sync_mode_ui()
        render_axes()
        armed = input_state.armed
        state["armed"] = armed
        mode_label = MODE_LABELS.get(input_state.mode, input_state.mode)
        profile_label = str(state["profile"]).title()
        show_text(
            status_mode_label,
            f"{mode_label} · {profile_label}",
            "mode",
        )
        adapter = core.receiver.protocol
        link = adapter.get_stats() if adapter is not None else {}
        fps = link.get("fps", 0.0)
        receiver_up = core.receiver.is_running()
        show_text(
            status_link_label,
            f"Receiver: {'up' if receiver_up else 'down'}"
            f" | Video: {fps} fps",
            "link",
        )
        link_warn = not receiver_up or fps <= 0
        if link_warn != state["link_warn_ui"]:
            state["link_warn_ui"] = link_warn
            if link_warn:
                status_link_label.classes(add="is-warn")
            else:
                status_link_label.classes(remove="is-warn")
        if input_state.gamepad_connected:
            show_text(
                status_gamepad_label,
                f"Gamepad: {input_state.gamepad_label} connected",
                "gamepad",
            )
        else:
            show_text(status_gamepad_label, "Gamepad: not detected", "gamepad")
        show_text(owner_label, input_state.ownership_text(), "owner")

        preflight = core.preflight()
        ready = (not armed) and bool(preflight["ready"])
        if armed != state["armed_ui"] or ready != state["ready_ui"]:
            state["armed_ui"] = armed
            state["ready_ui"] = ready
            if armed:
                status_safety_label.classes(add="is-armed", remove="is-ready")
                safety_label.classes(add="is-armed")
            else:
                status_safety_label.classes(remove="is-armed")
                safety_label.classes(remove="is-armed")
                if ready:
                    status_safety_label.classes(add="is-ready")
                else:
                    status_safety_label.classes(remove="is-ready")
        show_text(
            safety_label,
            "Armed" if armed else "Disarmed",
            "safety",
        )
        if armed:
            safety_text = "Motors enabled — keep clear"
        elif preflight["ready"]:
            safety_text = "Preflight passed — ready to arm"
        else:
            safety_text = "Preflight: " + "; ".join(preflight["reasons"])
        show_text(safety_preflight_label, safety_text, "preflight")
        show_text(
            status_safety_label,
            "ARMED" if armed else "DISARMED",
            "safety-pill",
        )

        live = video_is_live(core.pipeline.latest_frame_ts, time.monotonic())
        if live != state["video_live"]:
            state["video_live"] = live
            if live:
                media_column.classes(add="video-live")
            else:
                media_column.classes(remove="video-live")

        recording = core.capture.is_recording()
        show_text(record_button, "Stop" if recording else "Record", "record")
        if recording != state["recording"]:
            state["recording"] = recording
            if recording:
                record_button.classes(add="recording")
                status_rec_label.classes(add="is-active")
            else:
                record_button.classes(remove="recording")
                status_rec_label.classes(remove="is-active")

        running_plugins = set(core.plugins.running()) if core.plugins is not None else set()
        plugin_names = tuple(sorted(running_plugins))
        if plugin_names != state["plugins_ui"]:
            state["plugins_ui"] = plugin_names
            if plugin_names:
                pill_text = "Plugin: " + plugin_names[0]
                if len(plugin_names) > 1:
                    pill_text += f" +{len(plugin_names) - 1}"
                show_text(status_plugin_label, pill_text, "plugin-pill")
                status_plugin_label.classes(add="is-active")
            else:
                status_plugin_label.classes(remove="is-active")
        for plugin_name, button in state["plugin_buttons"].items():
            show_text(
                button,
                f"Stop {plugin_name}" if plugin_name in running_plugins else plugin_name,
                f"plugin-{plugin_name}",
            )
        if core.plugins is not None:
            show_text(
                plugin_status_label,
                plugin_status_text(core.plugins.status()),
                "plugin-status",
            )

        health = core.pipeline.health_snapshot()
        show_text(
            enhanced_status_label,
            enhanced_status_text(health),
            "enhanced-status",
        )

        state["status_tick"] += 1
        if state["status_tick"] % 5 == 0:
            metrics = core.controller.metrics()
            enhancement = core.pipeline.enhancement_stats()
            diagnostics = core.diagnostics.snapshot(limit=0)
            raw_health = health["raw"]
            enh_health = health["enhanced"]
            enhancer = health["enhancer"]
            show_text(
                diag_loop_label,
                f"Loop: {metrics['loop_hz']} Hz | jitter {metrics['jitter_ms']} ms"
                f" | packets {metrics['packets_sent']} | errors {metrics['packet_send_errors']}",
                "diag-loop",
            )
            show_text(
                diag_video_label,
                f"Video: {fps} fps | dropped {link.get('drop_pct_recent', 0.0)}%"
                f" | cam {link.get('camera_type_name', 'unknown')}"
                f" | clients {health['total_clients']}"
                f" (raw {raw_health['clients']}, enhanced {enh_health['clients']})"
                f" | stalled {raw_health['stalled']}",
                "diag-video",
            )
            stages = enhancement.get("stages_ms") or {}
            stage_text = (
                f" | stages D{stages.get('decode', 0)}/N{stages.get('denoise', 0)}"
                f"/S{stages.get('sharpen', 0)}/C{stages.get('color', 0)}"
                f"/E{stages.get('encode', 0)} ms"
                if stages
                else ""
            )
            show_text(
                diag_enhance_label,
                f"Enhance: {enhancer['state']}"
                f" | {enhancer.get('processing_ms', 0)} ms"
                f" | p95 {enhancer.get('p95_ms', 0)} ms"
                f" | timeouts {enhancer.get('timeout_total', 0)}"
                f" | fallback {enhancer.get('fallback', False)}{stage_text}",
                "diag-enhance",
            )
            show_text(
                diag_events_label,
                f"Events: {diagnostics['events_total']} total"
                f" | {diagnostics['events_dropped']} dropped"
                f" | {diagnostics['log_size_bytes']} bytes",
                "diag-events",
            )

    ui.timer(1 / 30, poll_input)
    ui.timer(0.2, update_status)
    ui.timer(2.0, refresh_captures)
