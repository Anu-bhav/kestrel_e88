from __future__ import annotations

from pathlib import Path

from kestrel_e88.services.capture import RecordingResult
from kestrel_e88.services.input_config import InputConfig
from kestrel_e88.web.ui import (
    _axes_text,
    _axis_box_html,
    _axis_pair_html,
    _format_size,
    enhanced_status_text,
    plugin_status_text,
    recording_stop_message,
    touch_release_text,
    video_is_live,
)


def test_axis_pair_html_centres_and_moves_dots() -> None:
    centred = _axis_pair_html({"roll": 0.0, "pitch": 0.0, "yaw": 0.0, "throttle": 0.0})
    assert centred.count('class="axis-box"') == 2
    assert centred.count("left:50.0%;top:50.0%") == 2
    assert "Move · Roll / Pitch" in centred
    assert "Turn / Alt · Yaw / Throttle" in centred

    moved = _axis_pair_html({"roll": 1.0, "pitch": 1.5, "yaw": -0.5, "throttle": 2.0})
    # Roll/pitch dot: full right, up (pitch clamped to +1). Yaw/throttle dot:
    # half left, up (throttle clamped to +1).
    assert moved.count("left:90.0%;top:10.0%") == 1
    assert moved.count("left:30.0%;top:10.0%") == 1


def test_axis_box_clamps_and_sanitises_non_finite_values() -> None:
    assert "left:50.0%;top:50.0%" in _axis_box_html(0.0, 0.0)
    assert "left:90.0%;top:10.0%" in _axis_box_html(5.0, 5.0)
    assert "left:10.0%;top:90.0%" in _axis_box_html(-5.0, -5.0)
    nan_box = _axis_box_html(float("nan"), float("-inf"))
    assert "left:50.0%;top:50.0%" in nan_box
    assert "nan" not in nan_box.lower() and "inf" not in nan_box.lower()


def test_video_is_live_handles_missing_fresh_and_stale_frames() -> None:
    assert video_is_live(0.0, 100.0) is False
    assert video_is_live(99.5, 100.0) is True
    assert video_is_live(99.0, 100.0) is True
    assert video_is_live(97.9, 100.0) is False
    assert video_is_live(float("nan"), 100.0) is False
    assert video_is_live(100.0, float("nan")) is False


def test_axes_text_and_size_formatting() -> None:
    text = _axes_text({"throttle": 0.5, "yaw": -0.25, "pitch": 1.0, "roll": -1.0})
    assert text == "T +0.50  Y -0.25  P +1.00  R -1.00"
    assert _format_size(0) == "0 B"
    assert _format_size(1023) == "1023 B"
    assert _format_size(1536) == "1.5 KB"
    assert _format_size(2 * 1024 * 1024 + 512 * 1024) == "2.5 MB"


def test_browser_input_script_pushes_snapshots_and_handles_safety() -> None:
    root = Path(__file__).resolve().parents[1]
    script = (root / "kestrel_e88" / "web" / "static" / "input.js").read_text(
        encoding="utf-8"
    )
    # Push input over /ws/ui with reconnect/backoff; no polling pull loop.
    assert "/ws/ui" in script
    assert "new WebSocket" in script
    assert "scheduleReconnect" in script
    assert "reconnectDelay" in script
    assert "sendSnapshot" in script
    # Active cadence ~30 Hz and ~10 Hz heartbeat.
    assert "active ? 33 : 100" in script
    # Snapshot contract fields.
    for field in ("client_id", "hidden", "keys", "gamepads", "touch", "commands", "seq", "ts"):
        assert f"{field}:" in script
    # Hidden/blur tabs release held inputs and touch pads.
    assert "visibilitychange" in script
    assert "document.hidden" in script
    assert 'addEventListener("blur"' in script
    assert "resetInputs" in script
    assert "resetTouch" in script
    # Space is an edge-triggered E-Stop, ignored while typing or repeating.
    assert 'event.code === "Space"' in script
    assert 'queueCommand("estop")' in script
    assert "!event.repeat" in script
    assert "isTypingTarget" in script
    # Touch pads use pointer events, deadzone-neutral reset on release.
    assert "pointerdown" in script
    assert "pointermove" in script
    assert "setPointerCapture" in script
    assert 'getElementById("touch-left")' in script or '"touch-left"' in script
    # Key bindings come from the server-provided input config.
    assert "window.e88InputConfig" in script
    assert 'fetch("/input/config"' in script


def test_touch_pads_markup_and_css_are_wired() -> None:
    root = Path(__file__).resolve().parents[1]
    ui_source = (root / "kestrel_e88" / "web" / "ui.py").read_text(encoding="utf-8")
    css = (root / "kestrel_e88" / "web" / "static" / "app.css").read_text(encoding="utf-8")
    console = (root / "kestrel_e88" / "web" / "static" / "console.js").read_text(
        encoding="utf-8"
    )
    assert 'id="touch-left"' in ui_source
    assert 'id="touch-right"' in ui_source
    assert 'data-pad="left"' in ui_source
    assert 'data-pad="right"' in ui_source
    assert "touch-overlay" in ui_source
    assert ".touch-pad" in css
    assert "touch-action: none" in css
    assert ".console-root.touch-mode .touch-overlay" in css
    # Controls drawer toggles via the edge handle and closes on Escape.
    assert "controls-toggle" in console
    assert "panel-open" in console
    assert "Escape" in console
    assert "inert" in console
    # Server-rendered UI includes arm/disarm, input tuning, captures and
    # diagnostics controls wired to the runtime services.
    for marker in (
        "def arm_drone",
        "def disarm_drone",
        "core.capture.save_photo",
        "core.capture.start_recording",
        "core.capture.delete",
        "core.input_config",
        "core.diagnostics.snapshot",
        "Input tuning",
        "Diagnostics",
        "Safety",
        "Capture",
    ):
        assert marker in ui_source, marker


def test_touch_release_text_describes_both_modes() -> None:
    assert "Hover" in touch_release_text(InputConfig(touch_release_mode="hover"))
    assert "byte 128" in touch_release_text(InputConfig(touch_release_mode="hover"))
    assert "Idle" in touch_release_text(InputConfig(touch_release_mode="idle"))
    assert "byte 0" in touch_release_text(InputConfig(touch_release_mode="idle"))


def test_plugin_status_text_formats_running_countdown_and_abort() -> None:
    assert plugin_status_text(None) == "Plugins disabled"
    assert plugin_status_text({}) == "Plugins: idle"
    assert (
        plugin_status_text({"running": ["TimedHoverPlugin"], "phases": {}})
        == "Plugins: TimedHoverPlugin running"
    )
    countdown = plugin_status_text(
        {
            "running": ["CircleManeuverPlugin"],
            "phases": {"CircleManeuverPlugin": "countdown"},
            "countdown_s": {"CircleManeuverPlugin": 2.34},
        }
    )
    assert countdown == "Plugins: CircleManeuverPlugin starts in 2.3 s"
    aborted = plugin_status_text(
        {
            "running": [],
            "phases": {},
            "last_abort": {"plugin": "Figure8Plugin", "reason": "video_stale"},
        }
    )
    assert aborted == "Plugins: idle (last abort: Figure8Plugin — video_stale)"


def test_enhanced_status_text_covers_health_states() -> None:
    disabled = enhanced_status_text(
        {"enhancer": {"state": "disabled"}, "enhanced": {}}
    )
    assert disabled == "Enhanced stream: disabled (raw only)"
    active = enhanced_status_text(
        {"enhancer": {"state": "active", "timeout_total": 0}, "enhanced": {}}
    )
    assert active == "Enhanced stream: active"
    fallback = enhanced_status_text(
        {
            "enhancer": {
                "state": "fallback",
                "last_failure_reason": "timeout",
                "timeout_total": 3,
            },
            "enhanced": {"stalled": True, "fallback": True},
        }
    )
    assert fallback == (
        "Enhanced stream: fallback | reason timeout | timeouts 3 | stalled"
        " | serving raw"
    )


def test_recording_stop_message_is_honest_about_failures() -> None:
    assert recording_stop_message(None) == ("Not recording", "warning")
    failed = recording_stop_message(
        RecordingResult(
            status="failed",
            filename=None,
            path=None,
            frames_written=0,
            frames_dropped=0,
            fps=0.0,
            fps_measured=False,
            error="No frames were captured",
        )
    )
    assert failed == ("Recording failed: No frames were captured", "negative")

    completed = recording_stop_message(
        RecordingResult(
            status="completed",
            filename="video_20260101_120000.avi",
            path=None,
            frames_written=75,
            frames_dropped=0,
            fps=25.0,
            fps_measured=True,
        )
    )
    message, kind = completed
    assert kind == "positive"
    assert "video_20260101_120000.avi" in message
    assert "75 frames" in message
    assert "25.0 fps" in message
    assert "estimated" not in message

    estimated = recording_stop_message(
        RecordingResult(
            status="completed",
            filename="short.avi",
            path=None,
            frames_written=1,
            frames_dropped=0,
            fps=15.0,
            fps_measured=False,
        )
    )
    message, kind = estimated
    assert kind == "positive"
    assert "1 frame" in message
    assert "(estimated)" in message


def test_console_page_wires_ownership_plugins_enhanced_and_tuning() -> None:
    root = Path(__file__).resolve().parents[1]
    ui_source = (root / "kestrel_e88" / "web" / "ui.py").read_text(encoding="utf-8")
    console_state = (
        root / "kestrel_e88" / "web" / "console_state.py"
    ).read_text(encoding="utf-8")
    for marker in (
        # Ownership visibility + take/release control buttons.
        "def take_control",
        "def release_control",
        "claim_control",
        "release_control",
        "ownership_text",
        # Touch lift-off mode toggle + label.
        "touch_release_text",
        "touch_release_toggle",
        # Photo freshness guard + honest recording results.
        "frame_is_live",
        "recording_stop_message",
        # Plugin status and enhanced-stream health + manual reset.
        "plugin_status_text",
        "enhanced_status_text",
        "reset_enhancement",
        # Input tuning reset / export / import.
        "reset_input_config",
        "parse_input_config_json",
        "/input/config/export",
        # Diagnostics client totals come from the health snapshot.
        "total_clients",
    ):
        assert marker in ui_source, marker
    # P0-1 lives in the pure state machine: rejected input resets local
    # intent and the display mirrors accepted controller axes.
    for marker in (
        "reset_local",
        "display_axes",
        "set_axes_from",
        "_rejection_notified",
        "touch_release_mode",
    ):
        assert marker in console_state, marker
    # The console state machine must stay NiceGUI-free so it stays testable.
    assert "nicegui" not in console_state
