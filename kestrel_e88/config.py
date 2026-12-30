"""Runtime configuration for the kestrel_e88 control stack."""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}
DENOISE_MODES = ("nlmeans", "gaussian", "bilateral", "none")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in _TRUE:
        return True
    if normalized in _FALSE:
        return False
    logger.warning("[config] %s=%r is not a boolean; using default %s", name, raw, default)
    return default


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw.strip())
    except (TypeError, ValueError):
        logger.warning("[config] %s=%r is not an integer; using default %s", name, raw, default)
        return default
    clamped = max(low, min(high, value))
    if clamped != value:
        logger.warning("[config] %s=%r out of range [%s, %s]; clamped to %s", name, raw, low, high, clamped)
    return clamped


def _env_float(name: str, default: float, low: float, high: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw.strip())
    except (TypeError, ValueError):
        logger.warning("[config] %s=%r is not a number; using default %s", name, raw, default)
        return default
    if not math.isfinite(value):
        logger.warning("[config] %s=%r is not finite; using default %s", name, raw, default)
        return default
    clamped = max(low, min(high, value))
    if clamped != value:
        logger.warning("[config] %s=%r out of range [%s, %s]; clamped to %s", name, raw, low, high, clamped)
    return clamped


def _project_root() -> Path:
    # kestrel_e88/config.py -> kestrel_e88/
    return Path(__file__).resolve().parents[1]


def _env_path(name: str, default: Path, root: Path) -> Path:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    path = Path(raw.strip())
    # Relative paths in .env are relative to the project root, not the CWD.
    return path if path.is_absolute() else root / path


def _env_nonempty(name: str, default: str) -> str:
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip()
    if not value:
        logger.warning("[config] %s is empty; using default %r", name, default)
        return default
    return value


@dataclass(frozen=True)
class EnhancementSettings:
    """Tuning for the optional enhanced display stream (raw is never altered).

    Defaults were chosen from multi-frame live evaluation on real 640x480 /
    ~22 fps E88 captures. Luma goes through non-local means denoise followed by
    a motion-adaptive temporal blend that averages residual grain only where
    the scene is still, then a high-threshold unsharp mask sharpens real edges
    without lifting noise. Chroma is smoothed to remove colour blotches.
    CLAHE stays implemented but is disabled by default: every enabled clip
    level amplified flat-wall grain on the live feed. Upscaling and extra
    colour/edge stages stay off unless enabled explicitly.
    """

    enabled: bool = True
    quality: int = 88
    denoise: str = "nlmeans"
    clahe_clip: float = 0.0
    usm_radius: float = 1.4
    usm_amount: float = 0.60
    usm_threshold: int = 3
    chroma_sigma: float = 4.0
    contrast_gain: float = 1.03
    edge_amount: float = 0.0
    color_gain: float = 1.0
    scale: float = 1.0
    nlmeans_h: float = 3.0
    temporal_alpha: float = 0.55
    opencv_threads: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "enabled": self.enabled,
            "quality": self.quality,
            "denoise": self.denoise,
            "clahe_clip": self.clahe_clip,
            "usm_radius": self.usm_radius,
            "usm_amount": self.usm_amount,
            "usm_threshold": self.usm_threshold,
            "chroma_sigma": self.chroma_sigma,
            "contrast_gain": self.contrast_gain,
            "edge_amount": self.edge_amount,
            "color_gain": self.color_gain,
            "scale": self.scale,
            "nlmeans_h": self.nlmeans_h,
            "temporal_alpha": self.temporal_alpha,
            "opencv_threads": self.opencv_threads,
        }


@dataclass(frozen=True)
class PluginSettings:
    """Validated open-loop autopilot maneuver parameters."""

    circle_duration_s: float = 12.0
    circle_forward: float = 0.25
    circle_yaw: float = 0.15
    square_leg_s: float = 2.0
    square_turn_s: float = 1.0
    square_speed: float = 0.30
    square_yaw_speed: float = 0.6
    hover_duration_s: float = 8.0
    # Plugins run under DirectStrategy, where throttle 0.0 is centred hover
    # (E88 protocol byte 128). Positive values climb, negative values sink.
    hover_throttle: float = 0.0
    rotate_duration_s: float = 6.0
    rotate_yaw: float = 0.25
    figure8_leg_s: float = 1.5
    figure8_turn_s: float = 0.8
    figure8_speed: float = 0.25
    figure8_yaw_speed: float = 0.5
    # Delay before a plugin's maneuver starts, giving the pilot an abort
    # window with visible countdown/status.
    start_countdown_s: float = 2.0

    def __post_init__(self) -> None:
        if not math.isfinite(self.hover_throttle) or not -1.0 <= self.hover_throttle <= 1.0:
            raise ValueError("hover_throttle must be a finite value in [-1.0, 1.0]")
        if not math.isfinite(self.start_countdown_s) or self.start_countdown_s < 0.0:
            raise ValueError("start_countdown_s must be a finite value >= 0.0")

    def as_dict(self) -> dict[str, float]:
        return {
            "circle_duration_s": self.circle_duration_s,
            "circle_forward": self.circle_forward,
            "circle_yaw": self.circle_yaw,
            "square_leg_s": self.square_leg_s,
            "square_turn_s": self.square_turn_s,
            "square_speed": self.square_speed,
            "square_yaw_speed": self.square_yaw_speed,
            "hover_duration_s": self.hover_duration_s,
            "hover_throttle": self.hover_throttle,
            "rotate_duration_s": self.rotate_duration_s,
            "rotate_yaw": self.rotate_yaw,
            "figure8_leg_s": self.figure8_leg_s,
            "figure8_turn_s": self.figure8_turn_s,
            "figure8_speed": self.figure8_speed,
            "figure8_yaw_speed": self.figure8_yaw_speed,
            "start_countdown_s": self.start_countdown_s,
        }


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings loaded once from the environment/``.env``."""

    drone_ip: str = "192.168.4.153"
    control_port: int = 8090
    video_port: int = 8080
    control_rate: float = 25.0
    frontend_timeout_s: float = 0.5
    source_timeout_s: float = 1.0
    plugins_enabled: bool = False
    rc_debug_packets: bool = False
    flight_log_controls: bool = True
    # Stock-app fidelity: when disarmed, send the original `AA … 55` idle
    # ("snap") packet at ~750 ms cadence instead of 25 Hz `0x66` idle frames.
    rc_idle_snap: bool = True
    # The 0x08 flip/roll stunt command (stock app pulses it on full stick
    # deflection). Disabled by default — it is an indoor-safety hazard.
    enable_flip: bool = False
    log_level: str = "INFO"
    captures_dir: Path = Path("captures")
    web_host: str = "127.0.0.1"
    web_port: int = 8000
    allowed_hosts: tuple[str, ...] = ()
    diagnostics_enabled: bool = True
    diagnostics_dir: Path = Path("logs/diagnostics")
    diagnostics_max_bytes: int = 2_000_000
    diagnostics_backups: int = 3
    input_config_path: Path = Path("data/input.json")
    enhancement: EnhancementSettings = field(default_factory=EnhancementSettings)
    plugins: PluginSettings = field(default_factory=PluginSettings)

    def __post_init__(self) -> None:
        if not str(self.drone_ip).strip():
            raise ValueError("drone_ip must not be empty")
        if not str(self.web_host).strip():
            raise ValueError("web_host must not be empty")

    @classmethod
    def load(cls) -> Settings:
        load_dotenv(_project_root() / ".env", override=False)
        raw_denoise = os.getenv("ENHANCE_DENOISE", "nlmeans").strip().lower()
        denoise = raw_denoise
        if denoise not in DENOISE_MODES:
            logger.warning(
                "[config] ENHANCE_DENOISE=%r is invalid; using default 'nlmeans'",
                raw_denoise,
            )
            denoise = "nlmeans"
        root = _project_root()
        allowed = tuple(
            host.strip().lower()
            for host in os.getenv("ALLOWED_HOSTS", "").split(",")
            if host.strip()
        )
        log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
        if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            logger.warning("[config] LOG_LEVEL=%r is invalid; using INFO", log_level)
            log_level = "INFO"
        return cls(
            drone_ip=_env_nonempty("DRONE_IP", "192.168.4.153"),
            control_port=_env_int("CONTROL_PORT", 8090, 1, 65535),
            video_port=_env_int("VIDEO_PORT", 8080, 1, 65535),
            control_rate=_env_float("CONTROL_RATE", 25.0, 1.0, 100.0),
            frontend_timeout_s=_env_float("FRONTEND_TIMEOUT_S", 0.5, 0.1, 10.0),
            source_timeout_s=_env_float("CONTROL_FAILSAFE_TIMEOUT_S", 1.0, 0.5, 10.0),
            plugins_enabled=_env_bool("PLUGINS_ENABLED", False),
            rc_debug_packets=_env_bool("RC_DEBUG_PACKETS", False),
            flight_log_controls=_env_bool("FLIGHT_LOG_CONTROLS", True),
            rc_idle_snap=_env_bool("RC_IDLE_SNAP", True),
            enable_flip=_env_bool("FLIP_ENABLED", False),
            log_level=log_level,
            captures_dir=_env_path("CAPTURES_DIR", root / "captures", root),
            web_host=_env_nonempty("WEB_HOST", "127.0.0.1"),
            web_port=_env_int("WEB_PORT", 8000, 1, 65535),
            allowed_hosts=allowed,
            diagnostics_enabled=_env_bool("DIAGNOSTICS_ENABLED", True),
            diagnostics_dir=_env_path("DIAGNOSTICS_DIR", root / "logs" / "diagnostics", root),
            diagnostics_max_bytes=_env_int("DIAGNOSTICS_MAX_BYTES", 2_000_000, 10_000, 100_000_000),
            diagnostics_backups=_env_int("DIAGNOSTICS_BACKUPS", 3, 1, 20),
            input_config_path=_env_path(
                "INPUT_CONFIG_PATH", root / "data" / "input.json", root
            ),
            enhancement=EnhancementSettings(
                enabled=_env_bool("ENHANCE_ENABLED", True),
                quality=_env_int("ENHANCE_QUALITY", 88, 60, 95),
                denoise=denoise,
                clahe_clip=_env_float("ENHANCE_CLAHE_CLIP", 0.0, 0.0, 8.0),
                usm_radius=_env_float("ENHANCE_USM_RADIUS", 1.4, 0.3, 5.0),
                usm_amount=_env_float("ENHANCE_USM_AMOUNT", 0.60, 0.0, 2.0),
                usm_threshold=_env_int("ENHANCE_USM_THRESHOLD", 3, 0, 30),
                chroma_sigma=_env_float("ENHANCE_CHROMA_SIGMA", 4.0, 0.0, 6.0),
                contrast_gain=_env_float("ENHANCE_CONTRAST_GAIN", 1.03, 0.8, 1.3),
                edge_amount=_env_float("ENHANCE_EDGE_AMOUNT", 0.0, 0.0, 1.5),
                color_gain=_env_float("ENHANCE_COLOR_GAIN", 1.0, 0.5, 1.6),
                scale=_env_float("ENHANCE_SCALE", 1.0, 1.0, 2.0),
                nlmeans_h=_env_float("ENHANCE_NLM_H", 3.0, 0.0, 20.0),
                temporal_alpha=_env_float("ENHANCE_TEMPORAL_ALPHA", 0.55, 0.0, 0.9),
                opencv_threads=_env_int("ENHANCE_OPENCV_THREADS", 0, 0, 64),
            ),
            plugins=PluginSettings(
                circle_duration_s=_env_float("AUTOPILOT_CIRCLE_DURATION_S", 12.0, 0.2, 60.0),
                circle_forward=_env_float("AUTOPILOT_CIRCLE_FORWARD", 0.25, -1.0, 1.0),
                circle_yaw=_env_float("AUTOPILOT_CIRCLE_YAW", 0.15, -1.0, 1.0),
                square_leg_s=_env_float("AUTOPILOT_SQUARE_LEG_S", 2.0, 0.1, 15.0),
                square_turn_s=_env_float("AUTOPILOT_SQUARE_TURN_S", 1.0, 0.1, 10.0),
                square_speed=_env_float("AUTOPILOT_SQUARE_SPEED", 0.30, 0.0, 1.0),
                square_yaw_speed=_env_float("AUTOPILOT_SQUARE_YAW_SPEED", 0.6, 0.0, 1.0),
                hover_duration_s=_env_float("AUTOPILOT_HOVER_DURATION_S", 8.0, 0.2, 60.0),
                hover_throttle=_env_float("AUTOPILOT_HOVER_THROTTLE", 0.0, -1.0, 1.0),
                rotate_duration_s=_env_float("AUTOPILOT_ROTATE_DURATION_S", 6.0, 0.2, 60.0),
                rotate_yaw=_env_float("AUTOPILOT_ROTATE_YAW", 0.25, -1.0, 1.0),
                figure8_leg_s=_env_float("AUTOPILOT_FIGURE8_LEG_S", 1.5, 0.1, 15.0),
                figure8_turn_s=_env_float("AUTOPILOT_FIGURE8_TURN_S", 0.8, 0.1, 10.0),
                figure8_speed=_env_float("AUTOPILOT_FIGURE8_SPEED", 0.25, 0.0, 1.0),
                figure8_yaw_speed=_env_float("AUTOPILOT_FIGURE8_YAW_SPEED", 0.5, 0.0, 1.0),
                start_countdown_s=_env_float(
                    "AUTOPILOT_START_COUNTDOWN_S", 2.0, 0.0, 10.0
                ),
            ),
        )
