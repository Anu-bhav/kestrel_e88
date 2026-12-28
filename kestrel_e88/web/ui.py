from __future__ import annotations

import os
import time
from typing import Any

from nicegui import ui

from kestrel_e88.runtime import get_core
from kestrel_e88.web.input import (
    GAMEPAD_DISCONNECT_GRACE_MS,
    THROTTLE_RATE,
    axes_from_pressed_keys,
    gamepad_axes,
    gamepad_short_label,
    held_throttle_dir,
    next_gamepad_command,
    next_latched_throttle,
    pick_gamepad,
)

_ZERO_AXES: dict[str, float] = {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0}
VIDEO_STALE_AFTER_S = 2.0
RAW_FEED_URL = "/mjpeg"
ENHANCED_FEED_URL = "/mjpeg/enhanced"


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


def _axis_box_html(x: float, y: float) -> str:
    """One cross-hair box with a dot at (x, y), both clamped to -1..+1."""
    x = max(-1.0, min(1.0, float(x)))
    y = max(-1.0, min(1.0, float(y)))
    left = 50.0 + x * 40.0
    top = 50.0 - y * 40.0
    return (
        '<div class="axis-box">'
        f'<div class="axis-dot" style="left:{left:.1f}%;top:{top:.1f}%"></div>'
        "</div>"
    )


def _axis_pair_html(axes: dict[str, float]) -> str:
    """The two axis quadrants: roll/pitch (move) and yaw/throttle (turn/alt)."""
    return (
        '<div class="axis-pair">'
        '<div class="axis-unit">'
        f'{_axis_box_html(axes["roll"], axes["pitch"])}'
        '<span class="axis-caption">Move · Roll / Pitch</span>'
        "</div>"
        '<div class="axis-unit">'
        f'{_axis_box_html(axes["yaw"], axes["throttle"])}'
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


@ui.page("/", viewport="width=device-width, initial-scale=1, viewport-fit=cover")
def index() -> None:
    core = get_core()
    ui.add_head_html(
        '<link rel="stylesheet" href="/static/app.css">'
        '<meta name="theme-color" content="#04070d">'
    )
    ui.add_body_html(
        '<script src="/static/input.js" defer></script>'
        '<script src="/static/console.js" defer></script>'
    )
    ui.dark_mode(True)

    state: dict[str, Any] = {
        "mode": "latched",
        "axes": dict(_ZERO_AXES),
        "throttle": 0.0,
        "keys": [],
        "hidden": False,
        "gamepad_connected": False,
        "gamepad_label": None,
        "last_gamepad_ts": 0.0,
        "prev_buttons": [],
        "pending_gamepad_auto": False,
        "video_live": False,
        "video_mode": "enhanced",
        "recording": False,
    }
    shown: dict[str, Any] = {}

    def show_text(element: Any, text: str, key: str) -> None:
        if shown.get(key) != text:
            shown[key] = text
            element.set_text(text)

    def show_html(element: Any, content: str, key: str) -> None:
        if shown.get(key) != content:
            shown[key] = content
            element.set_content(content)

    def set_mode(mode: str) -> None:
        if mode not in {"latched", "abs"} or mode == state["mode"]:
            return
        if mode == "abs" and not state["gamepad_connected"]:
            ui.notify(
                "No gamepad detected — connect the PS4 controller and press a button on it",
                type="warning",
            )
            return
        state["mode"] = mode
        core.controller.set_mode(mode)
        state["axes"] = dict(_ZERO_AXES)
        state["throttle"] = 0.0
        show_html(axis_indicators, _axis_pair_html(state["axes"]), "axis_pair")

    def set_video_mode(mode: str) -> None:
        """Switch the console between the enhanced and raw display streams."""
        if mode not in {"enhanced", "raw"} or mode == state["video_mode"]:
            return
        state["video_mode"] = mode
        url = ENHANCED_FEED_URL if mode == "enhanced" else RAW_FEED_URL
        video_feed.props(f'src="{url}"')

    def take_photo() -> None:
        frame = core.pipeline.latest_frame
        if frame is None:
            ui.notify("No video frame yet", type="warning")
            return
        os.makedirs(core.recorder.captures_dir, exist_ok=True)
        filename = f"photo_{time.strftime('%Y%m%d_%H%M%S')}.jpg"
        with open(os.path.join(core.recorder.captures_dir, filename), "wb") as fh:
            fh.write(frame)
        ui.notify(f"Saved {filename}", type="positive")

    def toggle_recording() -> None:
        if core.recorder.is_recording():
            path = core.recorder.stop()
            ui.notify(f"Stopped recording: {path}", type="positive")
        else:
            filename = f"video_{time.strftime('%Y%m%d_%H%M%S')}.avi"
            core.recorder.start(filename)
            ui.notify("Recording started", type="positive")

    def toggle_plugin(name: str) -> None:
        if core.plugins is None:
            return
        if name in core.plugins.running():
            core.plugins.stop(name)
        else:
            core.plugins.start(name)

    def stop_plugins_on_input() -> None:
        if core.plugins is not None and core.plugins.running():
            for name in list(core.plugins.running()):
                core.plugins.stop(name)

    with ui.element("div").classes("console-root"):
        with ui.element("div").classes("media-column") as media_column:
            # Simulated frame is shown until validated live frames arrive; the
            # live /mjpeg image then fades in on top and the placeholder hides.
            # The console defaults to the enhanced display stream; the Video
            # toggle switches back to the untouched raw /mjpeg feed.
            ui.element("img").classes("video-placeholder").props(
                'src="/static/fake_frame.svg" alt="" aria-hidden="true"'
            )
            video_feed = ui.element("img").classes("video-feed").props(
                f'src="{ENHANCED_FEED_URL}" alt="Live drone video feed"'
            )
            with ui.element("header").classes("status-overlay"):
                with ui.element("div").classes("status-left"):
                    ui.label("Kestrel E88").classes("brand")
                    status_mode_label = ui.label("").classes("status-pill mode-pill")
                with ui.element("div").classes("status-right"):
                    status_link_label = ui.label("").classes("status-pill link-pill")
                    status_gamepad_label = ui.label("").classes("status-pill gamepad-pill")
            axis_indicators = ui.html(_axis_pair_html(state["axes"]), sanitize=False).classes(
                "axis-overlay"
            )
            axes_label = ui.label("").classes("axes-readout")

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
                ui.label("Input").classes("section-label")
                mode_toggle = (
                    ui.toggle(
                        {"latched": "Keyboard", "abs": "Gamepad"},
                        value="latched",
                        on_change=lambda e: set_mode(e.value),
                    )
                    .classes("segmented mode-toggle")
                    .props("toggle-color=transparent")
                )

            with ui.element("section").classes("panel-section"):
                ui.label("Flight").classes("section-label")
                with ui.element("div").classes("btn-grid flight-grid"):
                    _action_button(
                        "Takeoff", lambda: core.controller.command("takeoff"), "takeoff-btn"
                    )
                    _action_button("Land", lambda: core.controller.command("land"), "land-btn")
                    _action_button(
                        "E-Stop", lambda: core.controller.command("estop"), "estop-btn"
                    )
                    _action_button(
                        "Headless", lambda: core.controller.command("toggle_headless")
                    )
                    _action_button("Calibrate", lambda: core.controller.command("calibrate"))

            with ui.element("section").classes("panel-section"):
                ui.label("Flight profile").classes("section-label")
                (
                    ui.toggle(
                        {"precise": "Precise", "normal": "Normal", "aggressive": "Aggressive"},
                        value="precise",
                        on_change=lambda e: core.model.set_profile(e.value),
                    )
                    .classes("segmented profile-toggle")
                    .props("toggle-color=transparent")
                )

            with ui.element("section").classes("panel-section"):
                ui.label("Video").classes("section-label")
                (
                    ui.toggle(
                        {"enhanced": "Enhanced", "raw": "Raw"},
                        value="enhanced",
                        on_change=lambda e: set_video_mode(e.value),
                    )
                    .classes("segmented video-toggle")
                    .props("toggle-color=transparent")
                )

            with ui.element("section").classes("panel-section"):
                ui.label("Capture").classes("section-label")
                with ui.element("div").classes("btn-grid capture-grid"):
                    _action_button("Photo", take_photo)
                    record_button = _action_button("Record", toggle_recording, "record-btn")

            if core.plugins is not None:
                with ui.element("section").classes("panel-section"):
                    ui.label("Plugins").classes("section-label")
                    with ui.element("div").classes("btn-grid"):
                        for plugin_name in core.plugins.available():
                            _action_button(
                                plugin_name,
                                lambda name=plugin_name: toggle_plugin(name),
                            )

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

    def handle_snapshot(snapshot: dict[str, Any]) -> None:
        if not snapshot:
            return
        state["hidden"] = bool(snapshot.get("hidden"))
        keys = list(snapshot.get("keys") or [])
        state["keys"] = keys
        gamepads = list(snapshot.get("gamepads") or [])
        pad = pick_gamepad(gamepads)
        now = time.monotonic()
        was_connected = state["gamepad_connected"]
        if pad is not None:
            state["gamepad_connected"] = True
            state["gamepad_label"] = gamepad_short_label(pad.get("id"))
            state["last_gamepad_ts"] = now
            if not was_connected:
                state["pending_gamepad_auto"] = True
        else:
            state["gamepad_connected"] = False
            state["gamepad_label"] = None
            state["pending_gamepad_auto"] = False

        if state["hidden"]:
            core.controller.reset_controls()
            state["axes"] = dict(_ZERO_AXES)
            state["throttle"] = 0.0
            return

        # Keep the backend control mode in sync with this page (a fresh page
        # starts in Keyboard mode even if a previous client left abs active).
        if core.controller.mode != state["mode"]:
            core.controller.set_mode(state["mode"])

        # Auto-select Gamepad input as soon as a controller appears (including
        # on page load). A manual switch back to Keyboard sticks until the pad
        # disconnects and reconnects.
        if pad is not None and state["pending_gamepad_auto"]:
            state["pending_gamepad_auto"] = False
            if state["mode"] != "abs":
                set_mode("abs")
                ui.notify("Gamepad detected — switched to Gamepad input", type="positive")

        if state["mode"] == "abs":
            if pad is None:
                state["axes"] = dict(_ZERO_AXES)
                state["throttle"] = 0.0
                core.controller.set_axes_from("ui", **state["axes"])
                if now - state["last_gamepad_ts"] > GAMEPAD_DISCONNECT_GRACE_MS / 1000:
                    set_mode("latched")
                return
            axes = gamepad_axes(pad)
            state["axes"] = axes
            command = next_gamepad_command(pad, state["prev_buttons"])
            if command:
                stop_plugins_on_input()
                core.controller.command(command)
            if any(abs(value) > 0.001 for value in axes.values()):
                stop_plugins_on_input()
            core.controller.set_axes_from("ui", **axes)
            return

        # Keyboard / latched mode
        axes = axes_from_pressed_keys(keys)
        direction = held_throttle_dir(keys)
        if direction != 0:
            state["throttle"] = next_latched_throttle(
                state["throttle"], direction, 1 / 30, THROTTLE_RATE
            )
        axes["throttle"] = state["throttle"]
        state["axes"] = axes
        if any(axes.values()):
            stop_plugins_on_input()
        core.controller.set_axes_from("ui", **axes)

    async def poll_input() -> None:
        try:
            snapshot = await ui.run_javascript(
                "return window.e88Snapshot ? window.e88Snapshot() : null"
            )
        except Exception:
            return
        if isinstance(snapshot, dict):
            handle_snapshot(snapshot)
            show_html(axis_indicators, _axis_pair_html(state["axes"]), "axis_pair")
            show_text(axes_label, _axes_text(state["axes"]), "axes")

    def update_status() -> None:
        show_text(status_mode_label, f"Mode: {state['mode']}", "mode")
        adapter = core.receiver.protocol
        fps = adapter.get_stats().get("fps", 0.0) if adapter is not None else 0.0
        show_text(
            status_link_label,
            f"Receiver: {'up' if core.receiver.is_running() else 'down'}"
            f" | Video: {fps} fps",
            "link",
        )
        if state["gamepad_connected"]:
            show_text(
                status_gamepad_label,
                f"Gamepad: {state['gamepad_label']} connected",
                "gamepad",
            )
        else:
            show_text(status_gamepad_label, "Gamepad: not detected", "gamepad")

        live = video_is_live(core.pipeline.latest_frame_ts, time.monotonic())
        if live != state["video_live"]:
            state["video_live"] = live
            if live:
                media_column.classes(add="video-live")
            else:
                media_column.classes(remove="video-live")

        recording = core.recorder.is_recording()
        show_text(record_button, "Stop" if recording else "Record", "record")
        if recording != state["recording"]:
            state["recording"] = recording
            if recording:
                record_button.classes(add="recording")
            else:
                record_button.classes(remove="recording")

        if mode_toggle.value != state["mode"]:
            mode_toggle.value = state["mode"]

    ui.timer(1 / 30, poll_input)
    ui.timer(0.2, update_status)
