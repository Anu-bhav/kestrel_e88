"""Single runtime context shared by the web UI and HTTP API."""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Any

from kestrel_e88.config import Settings
from kestrel_e88.control.flight_controller import FlightController
from kestrel_e88.models.cooingdv_rc import CooingdvRcModel
from kestrel_e88.protocol.legacy_rc import LegacyRcProtocolAdapter
from kestrel_e88.services.enhance import FrameEnhancer
from kestrel_e88.services.plugins import PLUGIN_REGISTRY, PluginManager
from kestrel_e88.services.video import FrameHub, VideoPipeline, VideoReceiverService, VideoRecorder

logger = logging.getLogger(__name__)


@dataclass
class AppState:
    """All long-lived services in one place."""

    settings: Settings
    model: CooingdvRcModel
    controller: FlightController
    receiver: VideoReceiverService
    frame_hub: FrameHub
    recorder: VideoRecorder
    pipeline: VideoPipeline
    plugins: PluginManager | None
    started_at: float = 0.0

    def start(self) -> None:
        loop = asyncio.get_running_loop()
        self.receiver.start()
        self.controller.start()
        self.pipeline.start(loop)
        if self.plugins is not None:
            logger.info("[plugins] enabled")
        self.started_at = time.monotonic()

    def stop(self) -> None:
        if self.plugins is not None:
            self.plugins.stop_all()
        self.pipeline.stop()
        self.controller.stop()
        self.receiver.stop()


_CORE: AppState | None = None


def build_core(settings: Settings) -> AppState:
    """Create, but do not start, the full runtime stack."""
    model = CooingdvRcModel()
    rc_adapter = LegacyRcProtocolAdapter(settings.drone_ip, settings.control_port)
    controller = FlightController(
        model,
        rc_adapter,
        update_rate=settings.control_rate,
        frontend_timeout_s=settings.frontend_timeout_s,
        source_timeout_s=settings.source_timeout_s,
    )
    receiver = VideoReceiverService(settings.drone_ip, settings.control_port, settings.video_port)
    frame_hub = FrameHub()
    enhanced_hub = FrameHub()
    recorder = VideoRecorder(settings.captures_dir)
    plugin_queue: queue.Queue | None = None
    plugins: PluginManager | None = None
    if settings.plugins_enabled:
        plugin_queue = queue.Queue(maxsize=100)
        overlay_queue: queue.Queue = queue.Queue(maxsize=100)
        plugins = PluginManager(controller, plugin_queue, overlay_queue, PLUGIN_REGISTRY)
    enhancer = FrameEnhancer(settings.enhancement) if settings.enhancement.enabled else None
    pipeline = VideoPipeline(
        receiver,
        frame_hub,
        recorder,
        plugin_queue=plugin_queue,
        enhanced_hub=enhanced_hub,
        enhancer=enhancer,
    )
    return AppState(
        settings=settings,
        model=model,
        controller=controller,
        receiver=receiver,
        frame_hub=frame_hub,
        recorder=recorder,
        pipeline=pipeline,
        plugins=plugins,
    )


def set_core(core: AppState | None) -> None:
    global _CORE
    _CORE = core


def get_core() -> AppState:
    if _CORE is None:
        raise RuntimeError("kestrel_e88 core is not initialised")
    return _CORE


def try_get_core() -> AppState | None:
    return _CORE


def core_status() -> dict[str, Any]:
    core = _CORE
    if core is None:
        return {"status": "not-running"}
    return {
        "status": "ok",
        "drone_type": "e88 (wifi_cam)",
        "started_at": core.started_at,
        "receiver_running": core.receiver.is_running(),
        "controller_running": core.controller.running,
        "plugins": core.plugins.available() if core.plugins else [],
        "thread": threading.current_thread().name,
    }
