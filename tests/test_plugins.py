from __future__ import annotations

import queue
import threading
import time

import pytest

from kestrel_e88.config import PluginSettings
from kestrel_e88.control.flight_controller import FlightController
from kestrel_e88.models.e88_rc import E88RcModel
from kestrel_e88.services.plugins import (
    PLUGIN_REGISTRY,
    Figure8Plugin,
    Plugin,
    PluginManager,
    SlowRotatePlugin,
    TimedHoverPlugin,
)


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


class RecordingPlugin(Plugin):
    """Test plugin that records axes and exits after a fixed number of ticks."""

    ticks: int = 3

    def _run(self) -> None:
        for _ in range(self.ticks):
            if not self.running:
                return
            self.fc.set_axes_from(self.source, 0.2, 0.0, 0.1, 0.0)
            time.sleep(0.01)


class BlockingPlugin(Plugin):
    started = threading.Event()

    def _run(self) -> None:
        type(self).started.set()
        while self.running:
            self.fc.set_axes_from(self.source, 0.25, 0.0, 0.0, 0.0)
            time.sleep(0.01)


def _manager(
    settings: PluginSettings | None = None,
    *,
    preflight=None,
    abort_check=None,
):
    controller = FlightController(E88RcModel(), FakeAdapter())
    frame_queue: queue.Queue = queue.Queue(maxsize=1)
    events: list[tuple[str, dict[str, object]]] = []
    # Keep unit tests fast; countdown behaviour has dedicated tests below.
    if settings is None:
        settings = PluginSettings(start_countdown_s=0.0)
    manager = PluginManager(
        controller,
        frame_queue,
        {
            "RecordingPlugin": RecordingPlugin,
            "BlockingPlugin": BlockingPlugin,
            "TimedHoverPlugin": TimedHoverPlugin,
            "SlowRotatePlugin": SlowRotatePlugin,
            "Figure8Plugin": Figure8Plugin,
        },
        settings=settings,
        event_sink=lambda event, **fields: events.append((event, fields)),
        preflight=preflight,
        abort_check=abort_check,
    )
    controller.set_plugin_stop_callback(manager.cancel_all)
    return controller, manager, frame_queue, events


def test_registry_contains_all_maneuver_plugins() -> None:
    assert {
        "CircleManeuverPlugin",
        "SquareManeuverPlugin",
        "TimedHoverPlugin",
        "SlowRotatePlugin",
        "Figure8Plugin",
    } <= set(PLUGIN_REGISTRY)


def test_plugin_requires_armed_controller() -> None:
    controller, manager, _queue, _events = _manager()
    with pytest.raises(RuntimeError, match="disarmed"):
        manager.start("RecordingPlugin")
    assert manager.running() == []
    assert controller.owner_source is None


def test_single_active_plugin_and_completion_cleanup() -> None:
    controller, manager, queue_obj, events = _manager()
    controller.arm()
    BlockingPlugin.started.clear()
    assert manager.start("BlockingPlugin") is True
    assert BlockingPlugin.started.wait(1.0)
    assert manager.running() == ["BlockingPlugin"]
    assert manager.start("RecordingPlugin") is False
    assert controller.owner_source == "plugin:BlockingPlugin"
    assert controller.snapshot()["plugins_allowed"] is True

    # Completion cleanup: a short plugin removes itself from the pool.
    assert manager.stop("BlockingPlugin") is True
    assert manager.running() == []
    assert queue_obj.qsize() == 0

    RecordingPlugin.ticks = 2
    assert manager.start("RecordingPlugin") is True
    deadline = time.monotonic() + 2.0
    while manager.running() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert manager.running() == []
    assert manager.pool == {}
    assert controller.owner_source is None
    assert controller.snapshot()["plugins_allowed"] is False
    names = [name for name, _ in events]
    assert "plugin_start" in names
    assert "plugin_stop" in names
    assert "plugin_complete" in names


def test_plugin_frames_are_latest_only_and_cleared_between_sessions() -> None:
    controller, manager, queue_obj, _events = _manager()
    controller.arm()
    # No active plugin: frames are ignored, never queued.
    manager.submit_frame("idle")
    assert queue_obj.qsize() == 0

    assert manager.start("BlockingPlugin") is True
    try:
        for index in range(5):
            manager.submit_frame(f"frame-{index}")
        assert queue_obj.qsize() == 1
        assert queue_obj.get_nowait() == "frame-4"
    finally:
        manager.stop("BlockingPlugin")
    # Stale frames from the previous session are drained.
    assert queue_obj.qsize() == 0


@pytest.mark.parametrize(
    "action",
    ["axes", "estop", "land", "takeoff", "calibrate", "toggle_headless"],
)
def test_manual_input_and_commands_cancel_running_plugin(action: str) -> None:
    controller, manager, _queue, _events = _manager()
    controller.arm()
    BlockingPlugin.started.clear()
    assert manager.start("BlockingPlugin") is True
    assert BlockingPlugin.started.wait(1.0)
    assert manager.running() == ["BlockingPlugin"]

    if action == "axes":
        assert controller.set_axes_from("ui:tab", 1.0, 0.0, 0.0, 0.0) is True
    elif action == "takeoff":
        controller.command("takeoff", source="ui:tab")
    else:
        controller.command(action, source="ui:tab")

    assert manager.running() == []
    assert manager.pool == {}
    assert controller.snapshot()["plugins_allowed"] is False
    # Even if the cancelled thread tries to write again, the controller
    # rejects plugin input until a new plugin is explicitly granted control.
    assert controller.set_axes_from("plugin:BlockingPlugin", 0.9, 0.0, 0.0, 0.0) is False
    if action in {"estop", "land"}:
        assert controller.armed is False


def test_neutral_latched_poll_does_not_cancel_plugin() -> None:
    controller, manager, _queue, _events = _manager()
    controller.arm()
    BlockingPlugin.started.clear()
    assert manager.start("BlockingPlugin") is True
    assert BlockingPlugin.started.wait(1.0)
    # A neutral latched poll is not pilot activity.
    assert controller.set_axes_from("ui:tab", 0.0, 0.0, 0.0, 0.0) is True
    assert manager.running() == ["BlockingPlugin"]
    # In abs/touch mode zero means hover, so it is real input and cancels.
    controller.set_mode("abs", source="ui:tab")
    assert manager.running() == []
    assert controller.snapshot()["plugins_allowed"] is False


def test_settings_drive_plugin_parameters() -> None:
    settings = PluginSettings(
        hover_duration_s=0.2, hover_throttle=0.4, start_countdown_s=0.0
    )
    controller, manager, _queue, _events = _manager(settings)
    controller.arm()
    assert manager.start("TimedHoverPlugin") is True
    deadline = time.monotonic() + 1.0
    seen_throttle = None
    while manager.running() and time.monotonic() < deadline:
        if controller.snapshot()["axes"]["throttle"] == 0.4:
            seen_throttle = 0.4
        time.sleep(0.005)
    assert manager.running() == []
    # During the hover the plugin commanded the throttle from settings.
    assert seen_throttle == 0.4
    # Completion releases control and neutralises the sticks.
    assert controller.owner_source is None
    assert controller.snapshot()["axes"]["throttle"] == 0.0


def test_duration_and_parameter_caps_in_plugin_settings() -> None:
    from kestrel_e88.config import Settings

    assert Settings().plugins.circle_duration_s <= 60.0
    assert Settings().plugins.figure8_leg_s <= 15.0


def _wait_until_stopped(manager: PluginManager, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while manager.running() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert manager.running() == []


def test_slow_rotate_uses_hover_and_yaw_settings() -> None:
    settings = PluginSettings(
        hover_throttle=0.35,
        rotate_yaw=-0.2,
        rotate_duration_s=0.12,
        start_countdown_s=0.0,
    )
    controller, manager, _queue, _events = _manager(settings)
    controller.arm()
    assert manager.start("SlowRotatePlugin") is True
    seen: list[tuple[float, float, float, float]] = []
    deadline = time.monotonic() + 0.3
    while manager.running() and time.monotonic() < deadline:
        axes = controller.snapshot()["axes"]
        seen.append((axes["throttle"], axes["yaw"], axes["pitch"], axes["roll"]))
        time.sleep(0.005)
    _wait_until_stopped(manager)
    assert any(
        abs(throttle - 0.35) < 1e-9
        and abs(yaw + 0.2) < 1e-9
        and pitch == 0.0
        and roll == 0.0
        for throttle, yaw, pitch, roll in seen
    ), seen
    assert controller.owner_source is None
    assert controller.snapshot()["axes"]["throttle"] == 0.0


def test_figure8_alternates_forward_legs_with_opposite_yaw() -> None:
    settings = PluginSettings(
        figure8_leg_s=0.08,
        figure8_turn_s=0.04,
        figure8_speed=0.25,
        figure8_yaw_speed=0.4,
        start_countdown_s=0.0,
    )
    controller, manager, _queue, events = _manager(settings)
    controller.arm()
    assert manager.start("Figure8Plugin") is True
    forward_yaws: set[float] = set()
    turn_yaws: set[float] = set()
    deadline = time.monotonic() + 2.0
    while manager.running() and time.monotonic() < deadline:
        axes = controller.snapshot()["axes"]
        if abs(axes["pitch"] - 0.25) < 1e-9 and axes["throttle"] == 0.0:
            forward_yaws.add(round(axes["yaw"], 6))
        if axes["pitch"] == 0.0 and abs(axes["yaw"]) > 1e-9:
            turn_yaws.add(round(axes["yaw"], 6))
        time.sleep(0.004)
    _wait_until_stopped(manager)
    assert forward_yaws == {0.4, -0.4}
    assert turn_yaws == {0.4, -0.4}
    assert controller.owner_source is None
    assert any(event == "plugin_complete" for event, _ in events)


def test_preflight_gate_rejects_without_taking_control() -> None:
    def preflight() -> dict[str, object]:
        return {"ready": False, "reasons": ["Video stream is not live"]}

    controller, manager, _queue, events = _manager(preflight=preflight)
    controller.arm()
    with pytest.raises(RuntimeError, match="Preflight failed: Video stream is not live"):
        manager.start("BlockingPlugin")
    assert manager.running() == []
    assert manager.has_active() is False
    assert controller.owner_source is None
    assert controller.snapshot()["plugins_allowed"] is False
    assert any(name == "plugin_start_rejected" for name, _ in events)


def test_countdown_allows_abort_and_reports_events() -> None:
    abort_reason: dict[str, str | None] = {"reason": None}

    def abort_check(_name: str) -> str | None:
        return abort_reason["reason"]

    settings = PluginSettings(start_countdown_s=0.25, hover_duration_s=1.0)
    controller, manager, _queue, events = _manager(
        settings, abort_check=abort_check
    )
    controller.arm()
    BlockingPlugin.started.clear()
    assert manager.start("BlockingPlugin") is True
    assert BlockingPlugin.started.wait(0.05) is False
    assert any(name == "plugin_countdown" for name, _ in events)
    abort_reason["reason"] = "owner_changed"
    deadline = time.monotonic() + 5.0
    while manager.running() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert manager.running() == []
    assert BlockingPlugin.started.is_set() is False
    assert controller.owner_source is None
    aborted = [fields for name, fields in events if name == "plugin_aborted"]
    assert aborted and aborted[0]["reason"] == "owner_changed"
    assert any(name == "plugin_complete" for name, _ in events)


def test_maneuver_aborts_on_stale_video_signal() -> None:
    abort_reason: dict[str, str | None] = {"reason": None}

    def abort_check(_name: str) -> str | None:
        return abort_reason["reason"]

    settings = PluginSettings(
        start_countdown_s=0.0, hover_duration_s=2.0, hover_throttle=0.0
    )
    controller, manager, _queue, events = _manager(
        settings, abort_check=abort_check
    )
    controller.arm()
    assert manager.start("TimedHoverPlugin") is True
    time.sleep(0.05)
    assert manager.running() == ["TimedHoverPlugin"]
    abort_reason["reason"] = "video_stale"
    deadline = time.monotonic() + 1.0
    while manager.running() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert manager.running() == []
    assert manager.has_active() is False
    assert controller.owner_source is None
    assert any(
        name == "plugin_aborted" and fields["reason"] == "video_stale"
        for name, fields in events
    )


def test_default_hover_throttle_is_centred_hover() -> None:
    settings = PluginSettings()
    assert settings.hover_throttle == 0.0
    assert settings.start_countdown_s == 2.0
    assert settings.as_dict()["hover_throttle"] == 0.0
    with pytest.raises(ValueError):
        PluginSettings(hover_throttle=1.5)
    with pytest.raises(ValueError):
        PluginSettings(hover_throttle=float("nan"))
    with pytest.raises(ValueError):
        PluginSettings(start_countdown_s=-0.1)
