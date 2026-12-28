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


def _axes_text(axes: dict[str, float]) -> str:
    return (
        f"T {axes['throttle']:+.2f}  Y {axes['yaw']:+.2f}  "
        f"P {axes['pitch']:+.2f}  R {axes['roll']:+.2f}"
    )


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


@ui.page("/")
def index() -> None:
    core = get_core()
    ui.add_head_html('<link rel="stylesheet" href="/static/app.css">')
    ui.add_body_html('<script src="/static/input.js" defer></script>')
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

    with ui.row().classes("w-full h-full gap-4 p-4"):
        with ui.column().classes("media-column flex-1 min-w-0 h-full gap-2 relative"):
            with ui.row().classes("items-center gap-2 absolute top-0 left-0 z-10"):
                ui.label("Kestrel E88").classes("text-2xl font-bold")
                status_mode_label = ui.label("").classes("text-sm text-gray-300")
            with ui.row().classes("items-center gap-4 absolute top-0 right-0 z-10"):
                status_link_label = ui.label("").classes("text-sm text-gray-300")
                status_gamepad_label = ui.label("").classes("text-sm text-gray-300")
            ui.image("/mjpeg").classes("w-full h-full object-contain absolute top-0 left-0")
            axis_indicators = ui.html(_axis_pair_html(state["axes"]), sanitize=False).classes(
                "pointer-events-none absolute bottom-4 left-4"
            )
            axes_label = ui.label("").classes("text-sm text-gray-300 text-center absolute bottom-4 left-0 right-0 mx-auto")

        with ui.column().classes("w-96 shrink-0 gap-2"):
            ui.label("Controls").classes("text-xl font-semibold")
            mode_toggle = ui.toggle(
                {"latched": "Keyboard", "abs": "Gamepad"},
                value="latched",
                on_change=lambda e: set_mode(e.value),
            )
            with ui.row():
                ui.button("Takeoff", on_click=lambda: core.controller.command("takeoff"))
                ui.button("Land", on_click=lambda: core.controller.command("land"))
                ui.button("E-Stop", on_click=lambda: core.controller.command("estop"))
            with ui.row():
                ui.button("Headless", on_click=lambda: core.controller.command("toggle_headless"))
                ui.button("Calibrate", on_click=lambda: core.controller.command("calibrate"))
            ui.select(
                {"normal": "Normal", "precise": "Precise", "aggressive": "Aggressive"},
                value="precise",
                on_change=lambda e: core.model.set_profile(e.value),
            ).props("label=Flight profile")
            with ui.row():
                ui.button("Photo", on_click=take_photo)
                record_button = ui.button("Record", on_click=toggle_recording)
            if core.plugins is not None:
                ui.label("Plugins").classes("text-lg font-semibold mt-2")
                for plugin_name in core.plugins.available():
                    ui.button(
                        plugin_name,
                        on_click=lambda name=plugin_name: toggle_plugin(name),
                    )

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
            show_text(
                status_gamepad_label,
                "Gamepad: not detected (press a button on the controller with this page focused)",
                "gamepad",
            )
        show_text(
            record_button,
            "Stop" if core.recorder.is_recording() else "Record",
            "record",
        )
        if mode_toggle.value != state["mode"]:
            mode_toggle.value = state["mode"]

    ui.timer(1 / 30, poll_input)
    ui.timer(0.2, update_status)
