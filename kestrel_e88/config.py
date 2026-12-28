"""Runtime configuration for the kestrel_e88 control stack."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

_TRUE = {"1", "true", "yes", "on"}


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

    @classmethod
    def load(cls) -> Settings:
        _load_dotenv(_project_root() / ".env")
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
        )
