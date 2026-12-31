from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from pydantic import ValidationError

from kestrel_e88.config import Settings
from kestrel_e88.runtime import build_core
from kestrel_e88.services.input_config import (
    ACTION_KEYS,
    INPUT_ACTIONS,
    InputConfig,
    InputConfigStore,
)


def _valid_bindings() -> dict[str, list[str]]:
    return {action: list(keys) for action, keys in ACTION_KEYS.items()}


def test_input_config_defaults() -> None:
    config = InputConfig()
    assert config.deadzone == 0.08
    assert config.profile == "precise"
    assert config.stick_sensitivity == 1.0
    assert config.invert_throttle is False
    assert config.invert_yaw is False
    assert config.invert_pitch is False
    assert config.invert_roll is False
    assert config.touch_release_mode == "hover"
    assert set(config.key_bindings) == set(INPUT_ACTIONS)
    assert config.key_bindings["pitch_up"] == ["w", "ArrowUp"]
    assert config.key_bindings["throttle_up"] == ["r"]


@pytest.mark.parametrize("deadzone", [-0.01, 0.41, float("nan"), float("inf")])
def test_deadzone_bounds_and_finiteness(deadzone: float) -> None:
    with pytest.raises(ValidationError):
        InputConfig(deadzone=deadzone)


@pytest.mark.parametrize(
    "sensitivity", [-0.01, 0.29, 1.01, float("nan"), float("inf")]
)
def test_stick_sensitivity_bounds(sensitivity: float) -> None:
    with pytest.raises(ValidationError):
        InputConfig(stick_sensitivity=sensitivity)


def test_stick_sensitivity_accepts_full_range() -> None:
    assert InputConfig(stick_sensitivity=0.3).stick_sensitivity == 0.3
    assert InputConfig(stick_sensitivity=1.0).stick_sensitivity == 1.0


def test_invalid_profiles_and_extra_fields_rejected() -> None:
    with pytest.raises(ValidationError):
        InputConfig(profile="sport")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        InputConfig(unknown=1)  # type: ignore[call-arg]


def test_key_bindings_validation_and_normalization() -> None:
    bindings = _valid_bindings()
    bindings["pitch_up"] = ["W", "w", "ArrowUp"]
    config = InputConfig(key_bindings=bindings)
    assert config.key_bindings["pitch_up"] == ["w", "ArrowUp"]

    missing = _valid_bindings()
    missing.pop("yaw_left")
    with pytest.raises(ValidationError, match="key_bindings"):
        InputConfig(key_bindings=missing)

    extra = _valid_bindings()
    extra["flip"] = ["x"]
    with pytest.raises(ValidationError, match="key_bindings"):
        InputConfig(key_bindings=extra)

    empty = _valid_bindings()
    empty["pitch_up"] = []
    with pytest.raises(ValidationError):
        InputConfig(key_bindings=empty)

    too_many = _valid_bindings()
    too_many["pitch_up"] = ["w", "a", "s", "d", "q"]
    with pytest.raises(ValidationError):
        InputConfig(key_bindings=too_many)

    blank = _valid_bindings()
    blank["pitch_up"] = ["   "]
    with pytest.raises(ValidationError):
        InputConfig(key_bindings=blank)

    too_long = _valid_bindings()
    too_long["pitch_up"] = ["x" * 21]
    with pytest.raises(ValidationError):
        InputConfig(key_bindings=too_long)


def test_store_persists_atomically_and_returns_copies(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "input.json"
    store = InputConfigStore(path)
    assert store.get() == InputConfig()
    assert not path.exists()

    updated = InputConfig(
        deadzone=0.2,
        invert_yaw=True,
        profile="aggressive",
        stick_sensitivity=0.6,
        key_bindings={**_valid_bindings(), "throttle_up": ["i"], "throttle_down": ["k"]},
    )
    saved = store.save(updated)
    assert saved == updated
    assert path.is_file()
    assert json.loads(path.read_text(encoding="utf-8"))["profile"] == "aggressive"
    assert json.loads(path.read_text(encoding="utf-8"))["stick_sensitivity"] == 0.6
    assert [p.name for p in path.parent.iterdir() if p.name.startswith(".")] == []

    # Mutating a returned copy must not alter the store.
    copy = store.get()
    copy.deadzone = 0.0
    copy.key_bindings["pitch_up"].append("z")
    assert store.get().deadzone == 0.2
    assert store.get().key_bindings["pitch_up"] == ["w", "ArrowUp"]

    reloaded = InputConfigStore(path)
    assert reloaded.get() == updated


def test_store_accepts_dict_and_falls_back_on_corrupt_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "input.json"
    store = InputConfigStore(path)
    saved = store.save({"deadzone": 0.15, "profile": "normal"})
    assert saved.deadzone == 0.15
    assert saved.profile == "normal"

    path.write_text("{not valid json", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="kestrel_e88.services.input_config"):
        fallback = InputConfigStore(path)
    assert fallback.get() == InputConfig()
    assert "invalid input config" in caplog.text

    path.write_text(json.dumps({"deadzone": 9.0}), encoding="utf-8")
    assert InputConfigStore(path).get() == InputConfig()


def test_build_core_loads_persisted_profile_and_trims(tmp_path: Path) -> None:
    input_path = tmp_path / "input.json"
    InputConfigStore(input_path).save(
        InputConfig(
            profile="aggressive",
            stick_sensitivity=0.55,
            trim_yaw=7,
            trim_roll=-3,
            trim_pitch=15,
        )
    )
    settings = Settings(
        drone_ip="127.0.0.1",
        control_port=18091,
        video_port=18081,
        captures_dir=tmp_path / "captures",
        diagnostics_dir=tmp_path / "diag",
        diagnostics_enabled=False,
        input_config_path=input_path,
    )
    core = build_core(settings)
    try:
        assert core.model.profile.name == "aggressive"
        assert core.input_config.get().profile == "aggressive"
        assert core.model.stick_sensitivity == 0.55
        # Persisted stock finetune trims are mirrored onto the RC model.
        assert core.model.trim_yaw == 7.0
        assert core.model.trim_roll == -3.0
        assert core.model.trim_pitch == 15.0

        updated = core.input_config.get().model_dump()
        updated["trim_yaw"] = -5
        updated["stick_sensitivity"] = 0.4
        core.update_input_config(updated, source="test")
        assert core.model.trim_yaw == -5.0
        assert core.model.trim_roll == -3.0
        assert core.model.stick_sensitivity == 0.4

        core.reset_input_config(source="test")
        assert core.model.trim_yaw == 0.0
        assert core.model.trim_roll == 0.0
        assert core.model.trim_pitch == 0.0
        assert core.model.stick_sensitivity == 1.0
    finally:
        core.controller.protocol.stop()
        core.capture.close()


def test_failed_input_config_save_rolls_back_live_profile(tmp_path: Path) -> None:
    input_path = tmp_path / "input.json"
    InputConfigStore(input_path).save(InputConfig(profile="aggressive"))
    settings = Settings(
        drone_ip="127.0.0.1",
        control_port=18091,
        video_port=18081,
        captures_dir=tmp_path / "captures",
        diagnostics_dir=tmp_path / "diag",
        diagnostics_enabled=False,
        input_config_path=input_path,
    )
    core = build_core(settings)
    try:
        assert core.model.profile.name == "aggressive"

        def _fail_save(_config: InputConfig) -> InputConfig:
            raise OSError("disk full")

        core.input_config.save = _fail_save  # type: ignore[method-assign]
        candidate = core.input_config.get().model_dump()
        candidate["profile"] = "normal"
        with pytest.raises(OSError, match="disk full"):
            core.update_input_config(candidate, source="test")
        assert core.model.profile.name == "aggressive"
        assert core.input_config.get().profile == "aggressive"

        with pytest.raises(OSError, match="disk full"):
            core.reset_input_config(source="test")
        assert core.model.profile.name == "aggressive"
        assert core.input_config.get().profile == "aggressive"
    finally:
        core.controller.protocol.stop()
        core.capture.close()


def test_trim_defaults_bounds_and_persistence(tmp_path: Path) -> None:
    defaults = InputConfig()
    assert (defaults.trim_yaw, defaults.trim_roll, defaults.trim_pitch) == (0, 0, 0)

    bounded = InputConfig(trim_yaw=15, trim_roll=-15, trim_pitch=15)
    assert (bounded.trim_yaw, bounded.trim_roll, bounded.trim_pitch) == (15, -15, 15)

    for field in ("trim_yaw", "trim_roll", "trim_pitch"):
        for bad in (-16, 16):
            with pytest.raises(ValidationError):
                InputConfig(**{field: bad})

    path = tmp_path / "input.json"
    saved = InputConfigStore(path).save(
        InputConfig(trim_yaw=4, trim_roll=-6, trim_pitch=11)
    )
    assert (saved.trim_yaw, saved.trim_roll, saved.trim_pitch) == (4, -6, 11)
    reloaded = InputConfigStore(path).get()
    assert (reloaded.trim_yaw, reloaded.trim_roll, reloaded.trim_pitch) == (4, -6, 11)



def test_touch_release_mode_validation_and_persistence(tmp_path: Path) -> None:
    assert InputConfig(touch_release_mode="idle").touch_release_mode == "idle"
    assert InputConfig(touch_release_mode="hover").touch_release_mode == "hover"
    with pytest.raises(ValidationError):
        InputConfig(touch_release_mode="drop")  # type: ignore[arg-type]

    path = tmp_path / "input.json"
    saved = InputConfigStore(path).save(InputConfig(touch_release_mode="idle"))
    assert saved.touch_release_mode == "idle"
    assert InputConfigStore(path).get().touch_release_mode == "idle"


def test_cross_action_duplicate_key_bindings_rejected() -> None:
    bindings = _valid_bindings()
    bindings["pitch_down"] = ["w"]  # w is already pitch_up
    with pytest.raises(ValidationError, match="bound to both"):
        InputConfig(key_bindings=bindings)

    # Case-insensitive comparison catches W vs w across actions.
    bindings = _valid_bindings()
    bindings["yaw_left"] = ["ArrowUp"]
    with pytest.raises(ValidationError, match="bound to both"):
        InputConfig(key_bindings=bindings)

    # Duplicate within the same action is still de-duplicated, not rejected.
    bindings = _valid_bindings()
    bindings["pitch_up"] = ["W", "w", "ArrowUp"]
    config = InputConfig(key_bindings=bindings)
    assert config.key_bindings["pitch_up"] == ["w", "ArrowUp"]
