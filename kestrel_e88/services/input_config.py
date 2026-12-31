"""Persistent input tuning: deadzone, axis inversion, profile and key bindings."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

logger = logging.getLogger(__name__)

InputProfile = Literal["precise", "normal", "aggressive"]
TouchReleaseMode = Literal["hover", "idle"]

ACTION_KEYS: dict[str, list[str]] = {
    "pitch_up": ["w", "ArrowUp"],
    "pitch_down": ["s", "ArrowDown"],
    "roll_left": ["a", "ArrowLeft"],
    "roll_right": ["d", "ArrowRight"],
    "yaw_left": ["q"],
    "yaw_right": ["e"],
    "throttle_up": ["r"],
    "throttle_down": ["f"],
}
INPUT_ACTIONS: tuple[str, ...] = tuple(ACTION_KEYS)


def normalize_key_name(key: str) -> str:
    return key.lower() if len(key) == 1 else key


class InputConfig(BaseModel):
    """Validated input-tuning configuration."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    deadzone: float = Field(default=0.08, ge=0.0, le=0.4)
    invert_throttle: bool = False
    invert_yaw: bool = False
    invert_pitch: bool = False
    invert_roll: bool = False
    profile: InputProfile = "precise"
    # Extra gain multiplier on absolute cyclic/yaw sticks (gamepad + touch).
    # 1.0 leaves the flight profile's own response curve untouched; lower
    # values make the joystick progressively gentler. Throttle keeps its
    # full range so climb/descent authority is never clipped.
    stick_sensitivity: float = Field(default=1.0, ge=0.3, le=1.0)
    # Explicit touch-pad lift-off behaviour: "hover" keeps direct centred
    # mapping (E88 byte 128); "idle" drops to latched idle (byte 0).
    touch_release_mode: TouchReleaseMode = "hover"
    # Stock-app finetune trims: raw byte offsets (±MAX_FINETUNE_VALUE = ±15)
    # added to the yaw/roll/pitch axis bytes before framing.
    trim_yaw: int = Field(default=0, ge=-15, le=15)
    trim_roll: int = Field(default=0, ge=-15, le=15)
    trim_pitch: int = Field(default=0, ge=-15, le=15)
    key_bindings: dict[str, list[str]] = Field(
        default_factory=lambda: {action: list(keys) for action, keys in ACTION_KEYS.items()}
    )

    @field_validator("key_bindings")
    @classmethod
    def _validate_bindings(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        missing = [action for action in INPUT_ACTIONS if action not in value]
        extra = [action for action in value if action not in INPUT_ACTIONS]
        if missing or extra:
            raise ValueError(
                f"key_bindings must define exactly {list(INPUT_ACTIONS)}; "
                f"missing={missing} extra={extra}"
            )
        cleaned: dict[str, list[str]] = {}
        seen: dict[str, str] = {}
        for action in INPUT_ACTIONS:
            keys = value[action]
            if not 1 <= len(keys) <= 4:
                raise ValueError(f"key_bindings[{action!r}] must contain 1-4 keys")
            normalized: list[str] = []
            for raw in keys:
                key = normalize_key_name(str(raw).strip())
                if not key or len(key) > 20:
                    raise ValueError(f"invalid key {raw!r} for {action!r}")
                if key in normalized:
                    continue
                other = seen.get(key)
                if other is not None and other != action:
                    raise ValueError(
                        f"key {key!r} is bound to both {other!r} and {action!r}"
                    )
                seen[key] = action
                normalized.append(key)
            cleaned[action] = normalized
        return cleaned


def parse_input_config_json(data: bytes | str) -> InputConfig:
    """Validate an exported/imported input-tuning JSON document."""
    text = data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else str(data)
    raw = json.loads(text)
    if not isinstance(raw, dict):
        raise ValueError("Input config JSON must be an object")
    return InputConfig.model_validate(raw)


class InputConfigStore:
    """Thread-safe JSON persistence for :class:`InputConfig`."""

    def __init__(self, path: os.PathLike[str] | str) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._config = self._load()

    def _load(self) -> InputConfig:
        if not self.path.is_file():
            return InputConfig()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return InputConfig.model_validate(raw)
        except Exception:
            logger.warning(
                "[input] invalid input config at %s; using defaults", self.path, exc_info=True
            )
            return InputConfig()

    def get(self) -> InputConfig:
        with self._lock:
            return self._config.model_copy(deep=True)

    def save(self, config: InputConfig | dict[str, object]) -> InputConfig:
        validated = (
            config
            if isinstance(config, InputConfig)
            else InputConfig.model_validate(config)
        )
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f".{self.path.name}.{threading.get_ident()}.tmp")
            payload = validated.model_dump()
            try:
                with open(tmp, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, indent=2, sort_keys=True)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp, self.path)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    tmp.unlink()
            self._config = validated
            return validated.model_copy(deep=True)
