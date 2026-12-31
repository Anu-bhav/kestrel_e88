"""Typed boundary contracts for WebSocket, UI input, captures and diagnostics."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

ControlModeName = Literal["latched", "abs", "touch"]
WsAxesMode = Literal["latched", "abs", "inc"]
FlightCommandName = Literal[
    "takeoff",
    "land",
    "estop",
    "emergency_stop",
    "calibrate",
    "toggle_headless",
    "flip",
]
WsControlType = Literal[
    "axes",
    "takeoff",
    "land",
    "estop",
    "emergency_stop",
    "calibrate",
    "toggle_headless",
    "flip",
    "arm",
    "disarm",
    "ping",
]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class AxesMessage(_StrictModel):
    type: Literal["axes"]
    mode: WsAxesMode = "latched"
    throttle: float
    yaw: float
    pitch: float
    roll: float


class CommandMessage(_StrictModel):
    type: Literal[
        "takeoff",
        "land",
        "estop",
        "emergency_stop",
        "calibrate",
        "toggle_headless",
        "flip",
        "arm",
        "disarm",
        "ping",
    ]


WsMessage = Annotated[AxesMessage | CommandMessage, Field(discriminator="type")]
WS_MESSAGE_ADAPTER: TypeAdapter[WsMessage] = TypeAdapter(WsMessage)


class TouchState(_StrictModel):
    active: bool = False
    left_x: float = Field(default=0.0, ge=-1.0, le=1.0)
    left_y: float = Field(default=0.0, ge=-1.0, le=1.0)
    right_x: float = Field(default=0.0, ge=-1.0, le=1.0)
    right_y: float = Field(default=0.0, ge=-1.0, le=1.0)


class GamepadButton(_StrictModel):
    pressed: bool = False
    value: float = 0.0


class GamepadState(_StrictModel):
    id: str | None = None
    connected: bool = True
    mapping: str | None = None
    axes: list[float] = Field(default_factory=list, max_length=16)
    buttons: list[GamepadButton] = Field(default_factory=list, max_length=32)


class UiInputSnapshot(_StrictModel):
    client_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
    hidden: bool = False
    keys: list[str] = Field(default_factory=list, max_length=20)
    gamepads: list[GamepadState] = Field(default_factory=list, max_length=4)
    touch: TouchState = Field(default_factory=TouchState)
    commands: list[FlightCommandName] = Field(default_factory=list, max_length=8)
    seq: int = Field(default=0, ge=0)
    ts: float = Field(default=0.0, ge=0.0)


UI_SNAPSHOT_ADAPTER: TypeAdapter[UiInputSnapshot] = TypeAdapter(UiInputSnapshot)


class CaptureInfo(BaseModel):
    name: str
    kind: Literal["photo", "video"]
    size_bytes: int
    modified_ts: float
    url: str


class CaptureListResponse(BaseModel):
    captures: list[CaptureInfo]


class DiagnosticsResponse(BaseModel):
    enabled: bool
    log_file: str
    log_size_bytes: int
    events_total: int
    events_dropped: int
    pending: int
    recent: list[dict[str, Any]]


class PreflightStatus(BaseModel):
    ready: bool
    reasons: list[str]
    checks: dict[str, bool]
    mode: ControlModeName = "latched"


class SafetyStatus(BaseModel):
    armed: bool
    preflight: PreflightStatus


class MessageResponse(BaseModel):
    status: str
    message: str | None = None
