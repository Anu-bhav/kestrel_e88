from __future__ import annotations

import asyncio
import itertools
import json
import logging
import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from kestrel_e88.protocol.e88_video import camera_type_name
from kestrel_e88.runtime import AppState
from kestrel_e88.services.input_config import InputConfig
from kestrel_e88.services.video import STREAM_STALL_TIMEOUT_S, FrameHub, frame_is_live
from kestrel_e88.web.schemas import (
    UI_SNAPSHOT_ADAPTER,
    WS_MESSAGE_ADAPTER,
    AxesMessage,
    CaptureListResponse,
    CommandMessage,
    DiagnosticsResponse,
    SafetyStatus,
)

logger = logging.getLogger(__name__)
router = APIRouter()
_ws_clients = itertools.count(1)
WS_LOG_INTERVAL_S = 5.0


class _ThrottledLog:
    """Aggregate repeated per-connection log spam while keeping counters."""

    def __init__(self, interval: float = WS_LOG_INTERVAL_S) -> None:
        self.interval = interval
        self._last_emit = 0.0
        self._suppressed = 0

    def log(
        self,
        logger_obj: logging.Logger,
        level: int,
        message: str,
        *args: object,
    ) -> None:
        now = time.monotonic()
        if self._last_emit <= 0.0 or now - self._last_emit >= self.interval:
            if self._suppressed:
                logger_obj.log(
                    level,
                    message + " (%d similar messages suppressed)",
                    *args,
                    self._suppressed,
                )
            else:
                logger_obj.log(level, message, *args)
            self._last_emit = now
            self._suppressed = 0
        else:
            self._suppressed += 1

MJPEG_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "X-Accel-Buffering": "no",
}


def get_core(request: Request) -> AppState:
    core = getattr(request.app.state, "core", None)
    if core is None:
        raise HTTPException(status_code=503, detail="Application core is not running")
    return core


CoreDep = Annotated[AppState, Depends(get_core)]


def _ws_core(websocket: WebSocket) -> AppState | None:
    return getattr(websocket.app.state, "core", None)


def _status_payload(core: AppState) -> dict[str, Any]:
    control = core.controller.snapshot()
    control["metrics"] = core.controller.metrics()
    adapter = core.receiver.protocol
    health = core.pipeline.health_snapshot()
    raw_health = health["raw"]
    enhanced_health = health["enhanced"]
    raw_clients = int(raw_health["clients"])  # type: ignore[arg-type]
    enhanced_clients = int(enhanced_health["clients"])  # type: ignore[arg-type]
    capture_status = core.capture.recording_status()
    diagnostics = core.diagnostics.snapshot(limit=0)
    video = {
        "receiver_running": core.receiver.is_running(),
        "adapter_running": bool(adapter is not None and adapter.is_running()),
        "camera_type": core.receiver.camera_type(),
        "mjpeg_clients": int(health["total_clients"]),  # type: ignore[arg-type]
        "mjpeg_clients_raw": raw_clients,
        "mjpeg_clients_enhanced": enhanced_clients,
        "recording": capture_status["recording"],
        "recording_info": capture_status["info"],
        "last_recording": capture_status["last_result"],
        "latest_frame_age_s": raw_health["last_frame_age_s"],
        "stalled": bool(raw_health["stalled"]),
        "display": health["display"],
        "health": health,
        "enhancement": core.pipeline.enhancement_stats(),
        "link": adapter.get_stats() if adapter is not None else None,
    }
    return {
        "status": "ok",
        "drone_type": "e88 (wifi_cam)",
        "control": control,
        "safety": core.safety_status(),
        "video": video,
        "plugins": {
            "available": core.plugins.available() if core.plugins else [],
            "running": core.plugins.running() if core.plugins else [],
            "status": core.plugins.status() if core.plugins else None,
        },
        "input": {
            "config": core.input_config.get().model_dump(),
            "ui_clients": core.ui_input.client_count(),
        },
        "diagnostics": {
            "enabled": diagnostics["enabled"],
            "log_size_bytes": diagnostics["log_size_bytes"],
            "events_total": diagnostics["events_total"],
            "events_dropped": diagnostics["events_dropped"],
            "pending": diagnostics["pending"],
        },
    }


@router.get("/health")
async def health(core: CoreDep) -> dict[str, Any]:
    return {
        "status": "ok",
        "drone_type": "e88 (wifi_cam)",
        "started_at": core.started_at,
        "uptime_s": round(core.uptime_s(), 3),
    }


@router.get("/capabilities")
async def capabilities(core: CoreDep) -> dict[str, Any]:
    camera_type = core.receiver.camera_type()
    return {
        "drone_type": "e88 (wifi_cam)",
        "throttle_mode": "latched",
        "input_modes": ["latched", "abs", "touch"],
        "arming": True,
        "camera_type": camera_type,
        "camera_type_name": camera_type_name(camera_type),
        "commands": {
            "takeoff": True,
            "land": True,
            "estop": True,
            "headless": True,
            "calibrate": True,
            "flip": bool(core.controller.enable_flip),
            "camera_rotate": True,
            # The stock app rejects camera switching on the MJPEG variant.
            "camera_switch": camera_type == 2,
            "camera_tilt": False,
            "speed_control": False,
        },
    }


@router.get("/status")
async def status(core: CoreDep) -> dict[str, Any]:
    return _status_payload(core)


def _mjpeg_response(hub: FrameHub, core: AppState) -> StreamingResponse:
    """MJPEG multipart response fed by a FrameHub's per-client queue.

    Stall checks use the hub's own last publish timestamp (raw feed for
    ``/mjpeg``, enhanced/fallback feed for ``/mjpeg/enhanced``), so a healthy
    raw stream can no longer keep a stalled enhanced stream alive.
    """
    del core  # retained in signature for callers/tests; health is per hub

    async def generate():
        q = hub.register()
        connected_at = time.monotonic()
        try:
            while True:
                now = time.monotonic()
                publish_ts = hub.last_publish_ts
                if publish_ts >= connected_at:
                    if now - publish_ts > STREAM_STALL_TIMEOUT_S:
                        break
                elif now - connected_at > STREAM_STALL_TIMEOUT_S:
                    break
                try:
                    frame = await asyncio.wait_for(q.get(), timeout=0.25)
                except TimeoutError:
                    continue
                if frame is None:
                    break
                yield (
                    b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
                    + frame
                    + b"\r\n"
                )
        finally:
            hub.unregister(q)

    return StreamingResponse(
        generate(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers=MJPEG_HEADERS,
    )


@router.get("/mjpeg")
async def mjpeg_stream(core: CoreDep) -> StreamingResponse:
    """Raw live MJPEG stream forwarded directly from the drone's UDP feed."""
    return _mjpeg_response(core.frame_hub, core)


@router.get("/stream")
async def stream_alias(core: CoreDep) -> StreamingResponse:
    return _mjpeg_response(core.frame_hub, core)


@router.get("/mjpeg/enhanced")
async def mjpeg_enhanced_stream(core: CoreDep) -> StreamingResponse:
    """Enhanced display stream; falls back to raw frames when unavailable."""
    hub = core.pipeline.enhanced_hub or core.frame_hub
    return _mjpeg_response(hub, core)


@router.get("/stream/enhanced")
async def stream_enhanced_alias(core: CoreDep) -> StreamingResponse:
    hub = core.pipeline.enhanced_hub or core.frame_hub
    return _mjpeg_response(hub, core)


# ----------------------------------------------------------------- captures
@router.post("/capture/photo")
async def capture_photo(core: CoreDep) -> dict[str, str]:
    frame = core.pipeline.latest_frame
    if frame is None:
        raise HTTPException(status_code=503, detail="No video frame available yet")
    if not frame_is_live(core.pipeline.latest_frame_ts, time.monotonic()):
        raise HTTPException(
            status_code=503,
            detail="Video stream is stale; refusing to save a stale frame",
        )
    filename = await run_in_threadpool(core.capture.save_photo, frame)
    return {"status": "saved", "filename": filename}


@router.post("/capture/video/start")
async def capture_video_start(core: CoreDep) -> dict[str, Any]:
    try:
        filename = await run_in_threadpool(core.capture.start_recording)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"status": "recording", "filename": filename}


@router.post("/capture/video/stop")
async def capture_video_stop(core: CoreDep) -> dict[str, Any]:
    result = await run_in_threadpool(core.capture.stop_recording)
    if result is None:
        raise HTTPException(status_code=409, detail="Not recording")
    if result.status == "failed":
        raise HTTPException(
            status_code=422,
            detail=result.error or "Recording failed",
        )
    return {
        "status": "stopped",
        "filename": result.filename,
        "frames_written": result.frames_written,
        "fps": round(result.fps, 2),
        "fps_measured": result.fps_measured,
    }


@router.get("/capture/status")
async def capture_status(core: CoreDep) -> dict[str, Any]:
    return core.capture.recording_status()


@router.get("/captures")
async def list_captures(core: CoreDep) -> CaptureListResponse:
    items = await run_in_threadpool(core.capture.list_captures)
    return CaptureListResponse.model_validate({"captures": items})


@router.get("/captures/{name}")
async def get_capture(name: str, core: CoreDep) -> FileResponse:
    path = await run_in_threadpool(core.capture.resolve, name)
    if path is None:
        raise HTTPException(status_code=404, detail="Capture not found")
    media_type = "image/jpeg" if path.suffix.lower() in {".jpg", ".jpeg"} else "video/x-msvideo"
    return FileResponse(
        path,
        media_type=media_type,
        filename=path.name,
        headers={"Cache-Control": "no-store"},
    )


@router.delete("/captures/{name}")
async def delete_capture(name: str, core: CoreDep) -> dict[str, str]:
    try:
        deleted = await run_in_threadpool(core.capture.delete, name)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Capture not found")
    return {"status": "deleted", "name": name}


# ------------------------------------------------------------------ plugins
@router.get("/plugins")
async def list_plugins(core: CoreDep) -> dict[str, list[str]]:
    if core.plugins is None:
        raise HTTPException(status_code=404, detail="Plugins disabled")
    return {"available": core.plugins.available(), "running": core.plugins.running()}


@router.post("/plugins/{name}/start")
async def start_plugin(name: str, core: CoreDep) -> dict[str, str]:
    if core.plugins is None:
        raise HTTPException(status_code=404, detail="Plugins disabled")
    try:
        started = await run_in_threadpool(core.plugins.start, name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("[plugins] start failed")
        raise HTTPException(status_code=500, detail="Plugin start failed") from exc
    if not started:
        raise HTTPException(status_code=409, detail="Plugin already running")
    return {"status": "started", "name": name}


@router.post("/plugins/{name}/stop")
async def stop_plugin(name: str, core: CoreDep) -> dict[str, str]:
    if core.plugins is None:
        raise HTTPException(status_code=404, detail="Plugins disabled")
    try:
        stopped = await run_in_threadpool(core.plugins.stop, name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not stopped:
        raise HTTPException(status_code=409, detail="Plugin not running")
    return {"status": "stopped", "name": name}


# --------------------------------------------------------- control ownership
@router.get("/control/owner")
async def control_owner(core: CoreDep) -> dict[str, Any]:
    return core.controller.ownership()


@router.post("/control/take")
async def control_take(core: CoreDep) -> Any:
    result = core.controller.claim_control("api")
    payload = {
        "status": "ok" if result.accepted else "rejected",
        **result.as_dict(),
        "ownership": core.controller.ownership(),
    }
    if not result.accepted:
        return JSONResponse(status_code=409, content=payload)
    return payload


@router.post("/control/release")
async def control_release(core: CoreDep) -> Any:
    result = core.controller.release_control("api")
    payload = {
        "status": "ok" if result.accepted else "rejected",
        **result.as_dict(),
        "ownership": core.controller.ownership(),
    }
    if not result.accepted:
        return JSONResponse(status_code=409, content=payload)
    return payload


# ------------------------------------------------------------------- safety
@router.get("/safety/status")
async def safety_status(core: CoreDep) -> SafetyStatus:
    return SafetyStatus.model_validate(core.safety_status())


@router.post("/safety/arm")
async def safety_arm(core: CoreDep) -> Any:
    armed, reasons = core.arm(source="api")
    if not armed:
        return JSONResponse(
            status_code=409,
            content={
                "status": "rejected",
                "armed": False,
                "reasons": reasons,
                "preflight": core.preflight(),
            },
        )
    return {"status": "armed", "armed": True, "preflight": core.preflight()}


@router.post("/safety/disarm")
async def safety_disarm(core: CoreDep) -> dict[str, Any]:
    core.disarm(source="api")
    return {"status": "disarmed", "armed": False}


# -------------------------------------------------------------------- input
@router.get("/input/config")
async def get_input_config(core: CoreDep) -> InputConfig:
    return core.input_config.get()


async def _apply_input_config(core: AppState, config: InputConfig) -> InputConfig:
    try:
        return await run_in_threadpool(core.update_input_config, config, "api")
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.put("/input/config")
async def put_input_config(config: InputConfig, core: CoreDep) -> InputConfig:
    return await _apply_input_config(core, config)


@router.post("/input/config/reset")
async def reset_input_config(core: CoreDep) -> InputConfig:
    try:
        return await run_in_threadpool(core.reset_input_config, "api")
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/input/config/export")
async def export_input_config(core: CoreDep) -> Response:
    config = core.input_config.get()
    payload = json.dumps(config.model_dump(), indent=2, sort_keys=True) + "\n"
    return Response(
        content=payload,
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="kestrel-e88-input.json"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/input/config/import")
async def import_input_config(config: InputConfig, core: CoreDep) -> InputConfig:
    return await _apply_input_config(core, config)


# --------------------------------------------------------------------- video
@router.post("/video/camera/rotate")
async def video_camera_rotate(core: CoreDep) -> dict[str, Any]:
    """Stock-app `Bx` video-port command (flips the camera image)."""
    if not core.receiver.send_camera_command("rotate"):
        raise HTTPException(status_code=409, detail="Video receiver is not running")
    return {"status": "sent", "command": "rotate"}


@router.post("/video/camera/switch")
async def video_camera_switch(core: CoreDep) -> dict[str, Any]:
    """Stock-app `By` video-port command (camera switch; MJPEG variant: 409)."""
    camera_type = core.receiver.camera_type()
    if camera_type != 2:
        raise HTTPException(
            status_code=409,
            detail="Camera switch is not supported on this camera variant",
        )
    if not core.receiver.send_camera_command("switch"):
        raise HTTPException(status_code=409, detail="Video receiver is not running")
    return {"status": "sent", "command": "switch"}


@router.get("/video/health")
async def video_health(core: CoreDep) -> dict[str, Any]:
    health = core.pipeline.health_snapshot()
    camera_type = core.receiver.camera_type()
    health["camera_type"] = camera_type
    health["camera_type_name"] = camera_type_name(camera_type)
    return health


@router.post("/video/enhanced/reset")
async def reset_enhanced_stream(core: CoreDep) -> Any:
    reset = await run_in_threadpool(core.pipeline.reset_enhancement)
    if not reset:
        raise HTTPException(status_code=409, detail="Enhancement is disabled")
    return {"status": "reset", "health": core.pipeline.health_snapshot()}


# -------------------------------------------------------------- diagnostics
@router.get("/diagnostics")
async def get_diagnostics(core: CoreDep) -> DiagnosticsResponse:
    return DiagnosticsResponse.model_validate(core.diagnostics.snapshot(limit=100))


@router.get("/diagnostics/export")
async def export_diagnostics(core: CoreDep) -> FileResponse:
    path = await run_in_threadpool(core.diagnostics.export_path)
    if path is None:
        raise HTTPException(status_code=404, detail="No diagnostics log available")
    return FileResponse(
        path,
        media_type="application/x-ndjson",
        filename="kestrel-e88-events.jsonl",
        headers={"Cache-Control": "no-store"},
    )


# ---------------------------------------------------------------- WebSockets
def _ws_error(websocket: WebSocket, detail: str, **extra: Any) -> Any:
    return websocket.send_json({"type": "error", "detail": detail, **extra})


@router.websocket("/ws")
async def control_ws(websocket: WebSocket) -> None:
    """Control socket for external clients (authentication intentionally waived)."""
    await websocket.accept()
    core = _ws_core(websocket)
    if core is None:
        await websocket.close(code=1011)
        return
    source = f"ws:{next(_ws_clients)}"
    log = _ThrottledLog()
    try:
        while True:
            try:
                raw_message = await websocket.receive_json()
            except ValueError:
                log.log(logger, logging.WARNING, "[ws] malformed JSON ignored")
                await _ws_error(websocket, "malformed JSON")
                continue
            if not isinstance(raw_message, dict):
                log.log(
                    logger,
                    logging.WARNING,
                    "[ws] non-object message ignored",
                )
                await _ws_error(websocket, "message must be a JSON object")
                continue
            try:
                message = WS_MESSAGE_ADAPTER.validate_python(raw_message)
            except ValidationError as exc:
                log.log(
                    logger,
                    logging.WARNING,
                    "[ws] invalid message rejected: %s",
                    exc.errors()[0].get("msg"),
                )
                await _ws_error(websocket, "invalid message")
                continue

            if isinstance(message, AxesMessage):
                ctrl_mode = "abs" if message.mode == "abs" else "latched"
                if not core.controller.set_mode(ctrl_mode, source=source):
                    await _ws_error(websocket, "another client is actively controlling")
                    continue
                accepted = core.controller.set_axes_from(
                    source,
                    message.throttle,
                    message.yaw,
                    message.pitch,
                    message.roll,
                )
                if not accepted:
                    await _ws_error(
                        websocket,
                        "axes rejected (disarmed, another owner, or plugin lock)",
                    )
                continue

            assert isinstance(message, CommandMessage)
            command_type = message.type
            if command_type == "ping":
                await websocket.send_json({"type": "pong"})
            elif command_type == "arm":
                armed, reasons = core.arm(source=source)
                if armed:
                    await websocket.send_json({"type": "ack", "command": "arm", "armed": True})
                else:
                    await _ws_error(websocket, "arm rejected", reasons=reasons)
            elif command_type == "disarm":
                core.disarm(source=source)
                await websocket.send_json({"type": "ack", "command": "disarm", "armed": False})
            else:
                command = command_type
                try:
                    core.controller.command(command, source=source)
                except RuntimeError as exc:
                    await _ws_error(websocket, str(exc))
                except Exception:
                    logger.exception("[ws] command %s failed", command)
                    await _ws_error(websocket, f"command {command} failed")
    except WebSocketDisconnect:
        logger.info("[ws] client disconnected")
    except Exception:
        logger.exception("[ws] control socket error")
    finally:
        core.controller.release_source(source)


@router.websocket("/ws/ui")
async def ui_input_ws(websocket: WebSocket) -> None:
    """Receives browser input snapshots pushed by ``input.js``.

    Each WebSocket connection is bound to the first valid ``client_id`` it
    sends. Later snapshots must keep that id, and a second connection cannot
    take over an id that is still connected (or evict it on disconnect).
    """
    await websocket.accept()
    core = _ws_core(websocket)
    if core is None:
        await websocket.close(code=1011)
        return
    connection_id = object()
    client_id: str | None = None
    log = _ThrottledLog()
    try:
        while True:
            try:
                raw_message = await websocket.receive_json()
            except ValueError:
                log.log(logger, logging.DEBUG, "[ws/ui] malformed JSON ignored")
                continue
            try:
                snapshot = UI_SNAPSHOT_ADAPTER.validate_python(raw_message)
            except ValidationError as exc:
                log.log(
                    logger,
                    logging.DEBUG,
                    "[ws/ui] invalid snapshot ignored: %s",
                    exc.errors()[0].get("msg"),
                )
                continue
            if client_id is None:
                if not core.ui_input.claim(snapshot.client_id, connection_id):
                    log.log(
                        logger,
                        logging.WARNING,
                        "[ws/ui] rejected snapshot for client_id %r owned by another connection",
                        snapshot.client_id,
                    )
                    continue
                client_id = snapshot.client_id
            elif snapshot.client_id != client_id:
                log.log(
                    logger,
                    logging.WARNING,
                    "[ws/ui] rejected snapshot with changed client_id %r (bound to %r)",
                    snapshot.client_id,
                    client_id,
                )
                continue
            core.ui_input.update(snapshot)
    except WebSocketDisconnect:
        logger.debug("[ws/ui] client %s disconnected", client_id)
    except Exception:
        logger.exception("[ws/ui] input socket error")
    finally:
        if client_id is not None and core.ui_input.owns(client_id, connection_id):
            core.ui_input.release(client_id, connection_id)
            core.controller.release_source(f"ui:{client_id}")
