"""Runtime configuration for the kestrel_e88 control stack."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

_TRUE = {"1", "true", "yes", "on"}
DENOISE_MODES = ("nlmeans", "gaussian", "bilateral", "none")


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
        }


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in _TRUE


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def _env_float(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def _project_root() -> Path:
    # kestrel_e88/config.py -> kestrel_e88/
    return Path(__file__).resolve().parents[1]


def _load_dotenv(path: Path) -> None:
    """Tiny `.env` loader; only KEY=VALUE lines are supported."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings."""

    drone_ip: str = "192.168.4.153"
    control_port: int = 8090
    video_port: int = 8080
    control_rate: float = 25.0
    frontend_timeout_s: float = 0.5
    source_timeout_s: float = 1.0
    plugins_enabled: bool = False
    rc_debug_packets: bool = False
    flight_log_controls: bool = True
    log_level: str = "INFO"
    captures_dir: Path = Path("captures")
    web_host: str = "127.0.0.1"
    web_port: int = 8000
    enhancement: EnhancementSettings = field(default_factory=EnhancementSettings)

    @classmethod
    def load(cls) -> Settings:
        _load_dotenv(_project_root() / ".env")
        denoise = os.getenv("ENHANCE_DENOISE", "nlmeans").strip().lower()
        if denoise not in DENOISE_MODES:
            denoise = "nlmeans"
        return cls(
            drone_ip=os.getenv("DRONE_IP", "192.168.4.153"),
            control_port=_env_int("CONTROL_PORT", 8090, 1, 65535),
            video_port=_env_int("VIDEO_PORT", 8080, 1, 65535),
            control_rate=_env_float("CONTROL_RATE", 25.0, 1.0, 100.0),
            frontend_timeout_s=_env_float("FRONTEND_TIMEOUT_S", 0.5, 0.1, 10.0),
            source_timeout_s=_env_float("CONTROL_FAILSAFE_TIMEOUT_S", 1.0, 0.5, 10.0),
            plugins_enabled=_env_bool("PLUGINS_ENABLED", False),
            rc_debug_packets=_env_bool("RC_DEBUG_PACKETS", False),
            flight_log_controls=_env_bool("FLIGHT_LOG_CONTROLS", True),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            captures_dir=Path(os.getenv("CAPTURES_DIR", str(_project_root() / "captures"))),
            web_host=os.getenv("WEB_HOST", "127.0.0.1"),
            web_port=_env_int("WEB_PORT", 8000, 1, 65535),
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
            ),
        )
