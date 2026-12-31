"""Runtime application state shared by the web UI and HTTP API."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from kestrel_e88.config import Settings
from kestrel_e88.control.flight_controller import FlightController
from kestrel_e88.models.e88_rc import E88RcModel
from kestrel_e88.protocol.e88_rc import E88RcProtocolAdapter
from kestrel_e88.services.capture import CaptureService
from kestrel_e88.services.diagnostics import DiagnosticsRecorder
from kestrel_e88.services.enhance import FrameEnhancer
from kestrel_e88.services.input_config import InputConfig, InputConfigStore
from kestrel_e88.services.plugins import PLUGIN_REGISTRY, PluginManager
from kestrel_e88.services.video import (
    STREAM_STALL_TIMEOUT_S,
    FrameHub,
    VideoPipeline,
    VideoReceiverService,
    frame_is_live,
)
from kestrel_e88.web.ui_input import UiInputRegistry

logger = logging.getLogger(__name__)

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


@dataclass
class AppState:
    """All long-lived services in one place (stored on ``app.state.core``)."""

    settings: Settings
    model: E88RcModel
    controller: FlightController
    receiver: VideoReceiverService
    frame_hub: FrameHub
    enhanced_hub: FrameHub
    capture: CaptureService
    pipeline: VideoPipeline
    plugins: PluginManager | None
    diagnostics: DiagnosticsRecorder
    input_config: InputConfigStore
    ui_input: UiInputRegistry = field(default_factory=UiInputRegistry)
    # Wall-clock Unix timestamp (for API clients) plus monotonic baseline for
    # an accurate uptime that is immune to clock changes.
    started_at: float = 0.0
    started_monotonic: float = 0.0
    _sampler_stop: threading.Event = field(default_factory=threading.Event)
    _sampler_thread: threading.Thread | None = None

    def uptime_s(self) -> float:
        if self.started_monotonic <= 0.0:
            return 0.0
        return max(0.0, time.monotonic() - self.started_monotonic)

    # -------------------------------------------------------------- lifecycle
    def start(self) -> None:
        loop = asyncio.get_running_loop()
        if self.settings.web_host not in LOOPBACK_HOSTS:
            logger.warning(
                "[security] WEB_HOST=%s is not loopback and the app has no authentication; "
                "only expose it on a trusted network",
                self.settings.web_host,
            )
        self.receiver.start()
        self.controller.start()
        self.pipeline.start(loop)
        self._sampler_stop.clear()
        self._sampler_thread = threading.Thread(
            target=self._sampler_loop, name="DiagnosticsSampler", daemon=True
        )
        self._sampler_thread.start()
        if self.plugins is not None:
            logger.info("[plugins] enabled: %s", ", ".join(self.plugins.available()))
        self.started_at = time.time()
        self.started_monotonic = time.monotonic()
        self.diagnostics.record(
            "startup",
            drone_ip=self.settings.drone_ip,
            web_host=self.settings.web_host,
            web_port=self.settings.web_port,
        )

    def stop(self) -> None:
        self._sampler_stop.set()
        if self._sampler_thread and self._sampler_thread.is_alive():
            self._sampler_thread.join(timeout=1.0)
        if self.plugins is not None:
            self.plugins.stop_all()
        self.pipeline.stop()
        self.controller.stop()
        self.receiver.stop()
        self.capture.close()
        self.diagnostics.record("shutdown")
        self.diagnostics.close()

    # ---------------------------------------------------------------- safety
    def preflight(self) -> dict[str, Any]:
        now = time.monotonic()
        snap = self.controller.snapshot()
        axes = snap["axes"]
        video_live = frame_is_live(self.pipeline.latest_frame_ts, now)
        checks = {
            "controller_running": self.controller.is_running(),
            "receiver_running": self.receiver.is_running(),
            "video_live": video_live,
            "axes_neutral": all(abs(float(v)) <= 1e-6 for v in axes.values()),
            "plugins_idle": self.plugins is None or not self.plugins.has_active(),
        }
        reasons: list[str] = []
        if not checks["controller_running"]:
            reasons.append("Control loop is not running")
        if not checks["receiver_running"]:
            reasons.append("Video receiver is not running")
        if not checks["video_live"]:
            reasons.append("Video stream is not live")
        if not checks["axes_neutral"]:
            reasons.append("Throttle/sticks are not neutral")
        if not checks["plugins_idle"]:
            reasons.append("A plugin is currently running")
        return {
            "ready": not reasons,
            "reasons": reasons,
            "checks": checks,
            "mode": snap["mode"],
        }

    def arm(self, source: str = "ui") -> tuple[bool, list[str]]:
        preflight = self.preflight()
        if not preflight["ready"]:
            self.diagnostics.record(
                "arm_rejected", source=source, reasons=preflight["reasons"]
            )
            return False, list(preflight["reasons"])
        self.controller.arm(source=source)
        return True, []

    def disarm(self, source: str = "ui") -> None:
        self.controller.disarm(source=source)

    def safety_status(self) -> dict[str, Any]:
        return {
            "armed": self.controller.armed,
            "preflight": self.preflight(),
        }

    # ---------------------------------------------------------------- config
    def _apply_input_config_to_model(self, config: InputConfig) -> None:
        """Mirror persisted tuning onto the RC model."""
        set_trims = getattr(self.model, "set_trims", None)
        if callable(set_trims):
            set_trims(config.trim_yaw, config.trim_roll, config.trim_pitch)
        set_sensitivity = getattr(self.model, "set_stick_sensitivity", None)
        if callable(set_sensitivity):
            set_sensitivity(config.stick_sensitivity)

    def _apply_profile_change(self, candidate: InputConfig, source: str) -> None:
        current = getattr(getattr(self.model, "profile", None), "name", None)
        if candidate.profile == current:
            return
        if not self.controller.set_profile(candidate.profile, source=source):
            raise RuntimeError(
                "Another client is actively controlling; profile change rejected"
            )

    def _persist_input_config(
        self, candidate: InputConfig, source: str
    ) -> InputConfig:
        """Apply a profile change and persist it, rolling back on save failure."""
        previous_profile = getattr(getattr(self.model, "profile", None), "name", None)
        self._apply_profile_change(candidate, source)
        try:
            saved = self.input_config.save(candidate)
        except Exception:
            if previous_profile is not None and candidate.profile != previous_profile:
                with contextlib.suppress(Exception):
                    self.controller.set_profile(previous_profile, source=source)
            raise
        self._apply_input_config_to_model(saved)
        return saved

    def update_input_config(
        self, config: InputConfig | dict[str, object], source: str = "ui"
    ) -> InputConfig:
        candidate = InputConfig.model_validate(config)
        saved = self._persist_input_config(candidate, source)
        self.diagnostics.record(
            "input_config",
            source=source,
            deadzone=saved.deadzone,
            profile=saved.profile,
            stick_sensitivity=saved.stick_sensitivity,
            trim_yaw=saved.trim_yaw,
            trim_roll=saved.trim_roll,
            trim_pitch=saved.trim_pitch,
        )
        return saved

    def reset_input_config(self, source: str = "ui") -> InputConfig:
        saved = self._persist_input_config(InputConfig(), source)
        self.diagnostics.record("input_config_reset", source=source)
        return saved

    # --------------------------------------------------------------- sampler
    def _sampler_loop(self) -> None:
        last_stalled: bool | None = None
        last_fallback: bool | None = None
        while not self._sampler_stop.wait(0.5):
            try:
                now = time.monotonic()
                snap = self.controller.snapshot()
                metrics = self.controller.metrics()
                adapter = self.receiver.protocol
                link = adapter.get_stats() if adapter is not None else {}
                latest = self.pipeline.latest_frame_ts
                stalled = bool(
                    latest > 0 and now - latest > STREAM_STALL_TIMEOUT_S
                )
                enhancement = self.pipeline.enhancement_stats()
                fallback = bool(enhancement.get("fallback"))
                if last_stalled is not None and stalled != last_stalled:
                    self.diagnostics.record("video_stall_state", stalled=stalled)
                if last_fallback is not None and fallback != last_fallback:
                    self.diagnostics.record("enhancement_fallback_state", fallback=fallback)
                last_stalled = stalled
                last_fallback = fallback
                self.diagnostics.record(
                    "status_sample",
                    armed=snap["armed"],
                    mode=snap["mode"],
                    source=snap["source"],
                    loop_hz=metrics["loop_hz"],
                    jitter_ms=metrics["jitter_ms"],
                    packets_sent=metrics["packets_sent"],
                    packet_send_errors=metrics["packet_send_errors"],
                    receiver_running=self.receiver.is_running(),
                    video_fps=link.get("fps", 0.0),
                    latest_frame_age_s=(
                        round(now - latest, 2) if latest > 0 else None
                    ),
                    stalled=stalled,
                    processing_ms=enhancement.get("processing_ms", 0.0),
                    enhancement_active=enhancement.get("active", False),
                    fallback=fallback,
                    plugins_running=(
                        self.plugins.running() if self.plugins is not None else []
                    ),
                    ui_clients=self.ui_input.client_count(),
                )
            except Exception:  # pragma: no cover - sampler must never die
                logger.debug("[diagnostics] sampler failed", exc_info=True)


def build_core(settings: Settings) -> AppState:
    """Create, but do not start, the full runtime stack."""
    diagnostics = DiagnosticsRecorder(
        settings.diagnostics_dir,
        enabled=settings.diagnostics_enabled,
        max_bytes=settings.diagnostics_max_bytes,
        backups=settings.diagnostics_backups,
    )
    event_sink = diagnostics.record
    input_store = InputConfigStore(settings.input_config_path)
    initial_input_config = input_store.get()
    model = E88RcModel(profile=initial_input_config.profile)
    model.set_trims(
        initial_input_config.trim_yaw,
        initial_input_config.trim_roll,
        initial_input_config.trim_pitch,
    )
    model.set_stick_sensitivity(initial_input_config.stick_sensitivity)
    rc_adapter = E88RcProtocolAdapter(
        settings.drone_ip,
        settings.control_port,
        debug_packets=settings.rc_debug_packets,
    )
    controller = FlightController(
        model,
        rc_adapter,
        update_rate=settings.control_rate,
        frontend_timeout_s=settings.frontend_timeout_s,
        source_timeout_s=settings.source_timeout_s,
        log_controls=settings.flight_log_controls,
        event_sink=event_sink,
    )
    controller.enable_flip = settings.enable_flip
    controller.idle_snap = settings.rc_idle_snap
    rc_adapter.idle_snap_enabled = settings.rc_idle_snap
    receiver = VideoReceiverService(
        settings.drone_ip,
        settings.control_port,
        settings.video_port,
        event_sink=event_sink,
    )
    frame_hub = FrameHub()
    enhanced_hub = FrameHub()
    capture = CaptureService(settings.captures_dir)
    core: AppState | None = None

    def plugin_preflight() -> dict[str, Any]:
        if core is None:
            return {
                "ready": False,
                "reasons": ["Runtime is not ready"],
                "checks": {},
                "mode": controller.mode,
            }
        return core.preflight()

    def plugin_abort_reason(name: str) -> str | None:
        if core is None:
            return "runtime_not_ready"
        if not core.controller.armed:
            return "disarmed"
        snap = core.controller.snapshot()
        if snap.get("plugin") != name or not snap.get("plugins_allowed"):
            return "owner_changed"
        if not core.receiver.is_running():
            return "receiver_stopped"
        if not frame_is_live(core.pipeline.latest_frame_ts):
            return "video_stale"
        return None

    plugins: PluginManager | None = None
    if settings.plugins_enabled:
        plugin_queue: queue.Queue = queue.Queue(maxsize=1)
        plugins = PluginManager(
            controller,
            plugin_queue,
            PLUGIN_REGISTRY,
            settings=settings.plugins,
            event_sink=event_sink,
            preflight=plugin_preflight,
            abort_check=plugin_abort_reason,
        )
        controller.set_plugin_stop_callback(plugins.cancel_all)
    enhancer = FrameEnhancer(settings.enhancement) if settings.enhancement.enabled else None
    pipeline = VideoPipeline(
        receiver,
        frame_hub,
        capture,
        plugin_sink=plugins.submit_frame if plugins is not None else None,
        enhanced_hub=enhanced_hub,
        enhancer=enhancer,
        event_sink=event_sink,
    )
    core = AppState(
        settings=settings,
        model=model,
        controller=controller,
        receiver=receiver,
        frame_hub=frame_hub,
        enhanced_hub=enhanced_hub,
        capture=capture,
        pipeline=pipeline,
        plugins=plugins,
        diagnostics=diagnostics,
        input_config=input_store,
    )
    return core
