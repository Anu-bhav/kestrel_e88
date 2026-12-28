from __future__ import annotations

import logging
import os
import time
from typing import Any

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse

from kestrel_e88.runtime import get_core
from kestrel_e88.services.video import FrameHub

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/health")
async def health() -> dict[str, Any]:
    core = get_core()
    return {
        "status": "ok",
        "drone_type": "e88 (wifi_cam)",
        "started_at": core.started_at,
    }


@router.get("/capabilities")
async def capabilities() -> dict[str, Any]:
    get_core()
    return {
        "drone_type": "e88 (wifi_cam)",
        "throttle_mode": "latched",
        "commands": {
            "takeoff": True,
            "land": True,
            "estop": True,
            "headless": True,
            "calibrate": True,
            "flip": False,
            "camera_tilt": False,
            "camera_switch": False,
            "speed_control": False,
        },
    }


@router.get("/status")
async def status() -> dict[str, Any]:
    core = get_core()
    controller = core.controller
    now = time.monotonic()
    control = {
        "mode": controller.mode,
        "source": controller.last_control_source,
        "frontend_timeout_s": controller.frontend_timeout_s,
        "source_timeout_s": controller.source_timeout_s,
        "last_axes_age_s": (
            round(now - controller.last_axes_ts, 2) if controller.last_axes_ts > 0 else None
        ),
        "axes": {
            "throttle": round(controller.throttle_dir, 3),
            "yaw": round(controller.yaw_dir, 3),
            "pitch": round(controller.pitch_dir, 3),
            "roll": round(controller.roll_dir, 3),
        },
    }
    adapter = core.receiver.protocol
    raw_clients = core.frame_hub.client_count()
    enhanced_hub = core.pipeline.enhanced_hub
    enhanced_clients = enhanced_hub.client_count() if enhanced_hub is not None else 0
    video = {
        "receiver_running": core.receiver.is_running(),
        "adapter_running": bool(adapter is not None and adapter.is_running()),
        "mjpeg_clients": raw_clients + enhanced_clients,
        "mjpeg_clients_raw": raw_clients,
        "mjpeg_clients_enhanced": enhanced_clients,
        "recording": core.recorder.is_recording(),
        "latest_frame_age_s": (
            round(now - core.pipeline.latest_frame_ts, 2)
            if core.pipeline.latest_frame_ts > 0
            else None
        ),
        "stalled": bool(
            core.pipeline.latest_frame_ts > 0
            and now - core.pipeline.latest_frame_ts > 5.0
        ),
        "display": core.pipeline.display_mode,
        "enhancement": core.pipeline.enhancement_stats(),
        "link": adapter.get_stats() if adapter is not None else None,
    }
    return {
        "status": "ok",
        "drone_type": "e88 (wifi_cam)",
        "control": control,
        "video": video,
        "plugins": {
            "available": core.plugins.available() if core.plugins else [],
            "running": core.plugins.running() if core.plugins else [],
        },
    }


def _mjpeg_response(hub: FrameHub) -> StreamingResponse:
    """MJPEG multipart response fed by a FrameHub's per-client queue."""

    async def generate():
        q = hub.register()
        try:
            while True:
                frame = await q.get()
                if frame is None:
                    break
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
        finally:
            hub.unregister(q)

    return StreamingResponse(generate(), media_type="multipart/x-mixed-replace; boundary=frame")


@router.get("/mjpeg")
async def mjpeg_stream() -> StreamingResponse:
    """Raw live MJPEG stream forwarded directly from the drone's UDP feed."""
    return _mjpeg_response(get_core().frame_hub)


@router.get("/stream")
async def stream_alias() -> StreamingResponse:
    return await mjpeg_stream()


@router.get("/mjpeg/enhanced")
async def mjpeg_enhanced_stream() -> StreamingResponse:
    """Enhanced display stream; falls back to raw frames when unavailable."""
    core = get_core()
    hub = core.pipeline.enhanced_hub or core.frame_hub
    return _mjpeg_response(hub)


@router.get("/stream/enhanced")
async def stream_enhanced_alias() -> StreamingResponse:
    return await mjpeg_enhanced_stream()


@router.post("/capture/photo")
async def capture_photo() -> dict[str, str]:
    core = get_core()
    frame = core.pipeline.latest_frame
    if frame is None:
        raise HTTPException(status_code=503, detail="No video frame available yet")
    filename = f"photo_{time.strftime('%Y%m%d_%H%M%S')}.jpg"
    os.makedirs(core.recorder.captures_dir, exist_ok=True)
    with open(os.path.join(core.recorder.captures_dir, filename), "wb") as fh:
        fh.write(frame)
    return {"filename": filename}


@router.post("/capture/video/start")
async def capture_video_start() -> dict[str, str]:
    core = get_core()
    if core.recorder.is_recording():
        raise HTTPException(status_code=409, detail="Already recording")
    filename = f"video_{time.strftime('%Y%m%d_%H%M%S')}.avi"
    core.recorder.start(filename)
    return {"status": "recording", "filename": filename}


@router.post("/capture/video/stop")
async def capture_video_stop() -> dict[str, str]:
    core = get_core()
    path = core.recorder.stop()
    if path is None:
        raise HTTPException(status_code=409, detail="Not recording")
    return {"status": "stopped", "filename": os.path.basename(path)}


@router.get("/capture/status")
async def capture_status() -> dict[str, bool]:
    core = get_core()
    return {"recording": core.recorder.is_recording()}


@router.get("/plugins")
async def list_plugins() -> dict[str, list[str]]:
    core = get_core()
    if core.plugins is None:
        raise HTTPException(status_code=404, detail="Plugins disabled")
    return {"available": core.plugins.available(), "running": core.plugins.running()}


@router.post("/plugins/{name}/start")
async def start_plugin(name: str) -> dict[str, str]:
    core = get_core()
    if core.plugins is None:
        raise HTTPException(status_code=404, detail="Plugins disabled")
    try:
        started = core.plugins.start(name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("[plugins] start failed")
        raise HTTPException(status_code=500, detail="Plugin start failed") from exc
    if not started:
        raise HTTPException(status_code=409, detail="Plugin already running")
    return {"status": "started", "name": name}


@router.post("/plugins/{name}/stop")
async def stop_plugin(name: str) -> dict[str, str]:
    core = get_core()
    if core.plugins is None:
        raise HTTPException(status_code=404, detail="Plugins disabled")
    try:
        stopped = core.plugins.stop(name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not stopped:
        raise HTTPException(status_code=409, detail="Plugin not running")
    return {"status": "stopped", "name": name}


@router.websocket("/ws")
async def control_ws(websocket: WebSocket) -> None:
    """Control socket for external clients. The NiceGUI UI talks to the core directly."""
    await websocket.accept()
    core = get_core()
    try:
        while True:
            try:
                message = await websocket.receive_json()
            except ValueError:
                logger.warning("[ws] malformed JSON ignored")
                continue
            if not isinstance(message, dict):
                continue
            msg_type = message.get("type")
            if msg_type == "axes":
                mode = message.get("mode", "latched")
                if mode not in {"latched", "abs", "inc"}:
                    logger.warning("[ws] unsupported mode %r ignored", mode)
                    continue
                try:
                    throttle = float(message["throttle"])
                    yaw = float(message["yaw"])
                    pitch = float(message["pitch"])
                    roll = float(message["roll"])
                except (KeyError, TypeError, ValueError):
                    logger.warning("[ws] malformed axes ignored")
                    continue
                if mode == "abs":
                    core.controller.set_mode("abs")
                else:
                    core.controller.set_mode("latched")
                core.controller.set_axes_from("frontend", throttle, yaw, pitch, roll)
            elif msg_type in {"takeoff", "land", "estop", "emergency_stop", "calibrate", "toggle_headless"}:
                command = "estop" if msg_type == "emergency_stop" else msg_type
                try:
                    core.controller.command(command)
                except Exception:
                    logger.exception("[ws] command %s failed", command)
            else:
                logger.debug("[ws] ignored message type %r", msg_type)
    except WebSocketDisconnect:
        logger.info("[ws] client disconnected")
    except Exception:
        logger.exception("[ws] control socket error")
    finally:
        core.controller.reset_controls()
