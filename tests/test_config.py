from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

import pytest

import kestrel_e88.config as config_module
from kestrel_e88.config import EnhancementSettings, PluginSettings, Settings

SETTINGS_ENV_KEYS = (
    "DRONE_IP",
    "CONTROL_PORT",
    "VIDEO_PORT",
    "CONTROL_RATE",
    "FRONTEND_TIMEOUT_S",
    "CONTROL_FAILSAFE_TIMEOUT_S",
    "PLUGINS_ENABLED",
    "RC_DEBUG_PACKETS",
    "FLIGHT_LOG_CONTROLS",
    "RC_IDLE_SNAP",
    "FLIP_ENABLED",
    "LOG_LEVEL",
    "CAPTURES_DIR",
    "WEB_HOST",
    "WEB_PORT",
    "ALLOWED_HOSTS",
    "DIAGNOSTICS_ENABLED",
    "DIAGNOSTICS_DIR",
    "DIAGNOSTICS_MAX_BYTES",
    "DIAGNOSTICS_BACKUPS",
    "INPUT_CONFIG_PATH",
    "ENHANCE_ENABLED",
    "ENHANCE_QUALITY",
    "ENHANCE_DENOISE",
    "ENHANCE_CLAHE_CLIP",
    "ENHANCE_USM_RADIUS",
    "ENHANCE_USM_AMOUNT",
    "ENHANCE_USM_THRESHOLD",
    "ENHANCE_CHROMA_SIGMA",
    "ENHANCE_CONTRAST_GAIN",
    "ENHANCE_EDGE_AMOUNT",
    "ENHANCE_COLOR_GAIN",
    "ENHANCE_SCALE",
    "ENHANCE_NLM_H",
    "ENHANCE_TEMPORAL_ALPHA",
    "ENHANCE_OPENCV_THREADS",
    "AUTOPILOT_CIRCLE_DURATION_S",
    "AUTOPILOT_CIRCLE_FORWARD",
    "AUTOPILOT_CIRCLE_YAW",
    "AUTOPILOT_SQUARE_LEG_S",
    "AUTOPILOT_SQUARE_TURN_S",
    "AUTOPILOT_SQUARE_SPEED",
    "AUTOPILOT_SQUARE_YAW_SPEED",
    "AUTOPILOT_HOVER_DURATION_S",
    "AUTOPILOT_HOVER_THROTTLE",
    "AUTOPILOT_ROTATE_DURATION_S",
    "AUTOPILOT_ROTATE_YAW",
    "AUTOPILOT_FIGURE8_LEG_S",
    "AUTOPILOT_FIGURE8_TURN_S",
    "AUTOPILOT_FIGURE8_SPEED",
    "AUTOPILOT_FIGURE8_YAW_SPEED",
    "AUTOPILOT_START_COUNTDOWN_S",
)

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def env_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate ``Settings.load`` from the real environment and repo ``.env``."""
    saved = dict(os.environ)
    for key in SETTINGS_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(config_module, "_project_root", lambda: tmp_path)
    try:
        yield tmp_path
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_defaults_target_e88(env_root: Path) -> None:
    settings = Settings.load()
    assert settings.drone_ip == "192.168.4.153"
    assert settings.control_port == 8090
    assert settings.video_port == 8080
    assert settings.control_rate == 25.0
    assert settings.frontend_timeout_s == 0.5
    assert settings.source_timeout_s == 1.0
    assert settings.plugins_enabled is False
    assert settings.rc_debug_packets is False
    assert settings.flight_log_controls is True
    assert settings.web_host == "127.0.0.1"
    assert settings.web_port == 8000
    assert settings.allowed_hosts == ()
    assert settings.diagnostics_enabled is True
    assert settings.diagnostics_dir == env_root / "logs" / "diagnostics"
    assert settings.input_config_path == env_root / "data" / "input.json"
    assert settings.captures_dir == env_root / "captures"
    assert settings.enhancement.opencv_threads == 0
    assert settings.plugins.circle_duration_s == 12.0
    # Direct-strategy hover is the centred stick (0.0), not a climb command.
    assert settings.plugins.hover_throttle == 0.0
    assert settings.plugins.start_countdown_s == 2.0


def test_env_example_parses_identically_to_defaults(env_root: Path) -> None:
    shutil.copyfile(REPO_ROOT / ".env.example", env_root / ".env")
    loaded = Settings.load()
    expected = Settings(
        captures_dir=env_root / "captures",
        diagnostics_dir=env_root / "logs" / "diagnostics",
        input_config_path=env_root / "data" / "input.json",
    )
    assert loaded == expected


def test_inline_comments_quotes_and_lists(env_root: Path) -> None:
    (env_root / ".env").write_text(
        "\n".join(
            [
                'DRONE_IP="10.0.0.5"   # quoted with comment',
                "ENHANCE_DENOISE=nlmeans      # nlmeans | gaussian | none",
                "LOG_LEVEL='debug' # lowercase quoted",
                "WEB_PORT=8123 # custom port",
                "ALLOWED_HOSTS=drone.local, kestrel.lan  # extra hosts",
                "ENHANCE_QUALITY=77",
            ]
        ),
        encoding="utf-8",
    )
    settings = Settings.load()
    assert settings.drone_ip == "10.0.0.5"
    assert settings.enhancement.denoise == "nlmeans"
    assert settings.log_level == "DEBUG"
    assert settings.web_port == 8123
    assert settings.allowed_hosts == ("drone.local", "kestrel.lan")
    assert settings.enhancement.quality == 77


def test_environment_variables_take_precedence_over_dotenv(
    env_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (env_root / ".env").write_text(
        "DRONE_IP=10.0.0.5\nWEB_PORT=8123\nFLIGHT_LOG_CONTROLS=false\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DRONE_IP", "192.168.1.9")
    settings = Settings.load()
    assert settings.drone_ip == "192.168.1.9"
    assert settings.web_port == 8123
    assert settings.flight_log_controls is False


def test_non_finite_and_invalid_values_warn_and_fall_back(
    env_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    (env_root / ".env").write_text(
        "\n".join(
            [
                "CONTROL_RATE=nan",
                "ENHANCE_USM_RADIUS=inf",
                "WEB_PORT=notaport",
                "PLUGINS_ENABLED=maybe",
                "LOG_LEVEL=verbose",
                "ENHANCE_DENOISE=bogus",
                "AUTOPILOT_FIGURE8_LEG_S=-inf",
                "ENHANCE_OPENCV_THREADS=2.5",
            ]
        ),
        encoding="utf-8",
    )
    with caplog.at_level(logging.WARNING, logger="kestrel_e88.config"):
        settings = Settings.load()
    assert settings.control_rate == 25.0
    assert settings.enhancement.usm_radius == 1.4
    assert settings.web_port == 8000
    assert settings.plugins_enabled is False
    assert settings.log_level == "INFO"
    assert settings.enhancement.denoise == "nlmeans"
    assert settings.plugins.figure8_leg_s == 1.5
    assert settings.enhancement.opencv_threads == 0
    warnings = "\n".join(record.getMessage() for record in caplog.records)
    for name in (
        "CONTROL_RATE",
        "ENHANCE_USM_RADIUS",
        "WEB_PORT",
        "PLUGINS_ENABLED",
        "LOG_LEVEL",
        "ENHANCE_DENOISE",
        "AUTOPILOT_FIGURE8_LEG_S",
        "ENHANCE_OPENCV_THREADS",
    ):
        assert name in warnings


def test_out_of_range_values_are_clamped_with_warnings(
    env_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("CONTROL_RATE", "999")
    monkeypatch.setenv("FRONTEND_TIMEOUT_S", "0.01")
    monkeypatch.setenv("ENHANCE_QUALITY", "1")
    monkeypatch.setenv("AUTOPILOT_CIRCLE_DURATION_S", "999")
    monkeypatch.setenv("AUTOPILOT_SQUARE_LEG_S", "0.0")
    monkeypatch.setenv("DIAGNOSTICS_BACKUPS", "99")
    with caplog.at_level(logging.WARNING, logger="kestrel_e88.config"):
        settings = Settings.load()
    assert settings.control_rate == 100.0
    assert settings.frontend_timeout_s == 0.1
    assert settings.enhancement.quality == 60
    assert settings.plugins.circle_duration_s == 60.0
    assert settings.plugins.square_leg_s == 0.1
    assert settings.diagnostics_backups == 20
    assert "clamped" in caplog.text


def test_plugin_and_opencv_settings_parse(
    env_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUTOPILOT_HOVER_DURATION_S", "3.5")
    monkeypatch.setenv("AUTOPILOT_HOVER_THROTTLE", "0.42")
    monkeypatch.setenv("AUTOPILOT_ROTATE_YAW", "-0.3")
    monkeypatch.setenv("AUTOPILOT_FIGURE8_SPEED", "0.33")
    monkeypatch.setenv("ENHANCE_OPENCV_THREADS", "4")
    settings = Settings.load()
    assert settings.plugins == PluginSettings(
        hover_duration_s=3.5,
        hover_throttle=0.42,
        rotate_yaw=-0.3,
        figure8_speed=0.33,
    )
    assert settings.enhancement.opencv_threads == 4


def test_build_core_wires_all_settings(tmp_path: Path) -> None:
    from kestrel_e88.runtime import build_core

    settings = Settings(
        drone_ip="127.0.0.1",
        control_port=18090,
        video_port=18080,
        control_rate=50.0,
        frontend_timeout_s=0.25,
        source_timeout_s=2.0,
        plugins_enabled=True,
        rc_debug_packets=True,
        flight_log_controls=False,
        rc_idle_snap=False,
        enable_flip=True,
        captures_dir=tmp_path / "captures",
        diagnostics_dir=tmp_path / "diagnostics",
        input_config_path=tmp_path / "input.json",
        enhancement=EnhancementSettings(quality=77, opencv_threads=2),
        plugins=PluginSettings(hover_duration_s=3.0, hover_throttle=0.4),
    )
    core = build_core(settings)
    try:
        assert core.settings is settings
        assert core.controller.update_interval == pytest.approx(1 / 50.0)
        assert core.controller.frontend_timeout_s == 0.25
        assert core.controller.source_timeout_s == 2.0
        assert core.controller.log_controls is False
        assert core.controller.armed is False
        assert core.controller.enable_flip is True
        assert core.controller.idle_snap is False
        assert core.controller.protocol.debug_packets is True
        assert core.controller.protocol.idle_snap_enabled is False
        assert core.controller.protocol.control_port == 18090
        assert core.receiver.video_port == 18080
        assert core.capture.captures_dir == tmp_path / "captures"
        assert core.input_config.path == tmp_path / "input.json"
        assert core.diagnostics.directory == tmp_path / "diagnostics"
        assert core.controller._event_sink == core.diagnostics.record
        assert core.receiver._event_sink == core.diagnostics.record
        assert core.pipeline._event_sink == core.diagnostics.record
        assert core.plugins is not None
        assert core.plugins.settings == settings.plugins
        assert core.plugins._event_sink == core.diagnostics.record
        assert core.pipeline.enhancer is not None
        assert core.pipeline.enhancer.settings == settings.enhancement
        # Plugin sink is wired to the manager's latest-only delivery.
        assert core.pipeline.plugin_sink == core.plugins.submit_frame
    finally:
        core.controller.protocol.stop()
        core.diagnostics.close()
        core.capture.close()



def test_empty_drone_ip_and_web_host_fall_back_with_warning(
    env_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("DRONE_IP", "   ")
    monkeypatch.setenv("WEB_HOST", "")
    with caplog.at_level(logging.WARNING, logger="kestrel_e88.config"):
        settings = Settings.load()
    assert settings.drone_ip == "192.168.4.153"
    assert settings.web_host == "127.0.0.1"
    warnings = " ".join(record.getMessage() for record in caplog.records)
    assert "DRONE_IP" in warnings
    assert "WEB_HOST" in warnings

    # Non-empty values are stripped rather than silently accepted with spaces.
    monkeypatch.setenv("DRONE_IP", " 10.0.0.7 ")
    monkeypatch.setenv("WEB_HOST", " 0.0.0.0 ")
    settings = Settings.load()
    assert settings.drone_ip == "10.0.0.7"
    assert settings.web_host == "0.0.0.0"


def test_settings_reject_empty_hosts_and_hover_out_of_range() -> None:
    with pytest.raises(ValueError, match="drone_ip"):
        Settings(drone_ip="  ")
    with pytest.raises(ValueError, match="web_host"):
        Settings(web_host="")
    with pytest.raises(ValueError, match="hover_throttle"):
        PluginSettings(hover_throttle=2.0)
    with pytest.raises(ValueError, match="hover_throttle"):
        PluginSettings(hover_throttle=-1.01)
    with pytest.raises(ValueError, match="start_countdown_s"):
        PluginSettings(start_countdown_s=-1.0)


def test_hover_throttle_env_range_and_direct_stick_mapping(
    env_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("AUTOPILOT_HOVER_THROTTLE", "-5")
    with caplog.at_level(logging.WARNING, logger="kestrel_e88.config"):
        low = Settings.load()
    assert low.plugins.hover_throttle == -1.0
    assert "clamped" in caplog.text

    monkeypatch.setenv("AUTOPILOT_HOVER_THROTTLE", "5")
    high = Settings.load()
    assert high.plugins.hover_throttle == 1.0

    monkeypatch.setenv("AUTOPILOT_HOVER_THROTTLE", "0.25")
    mid = Settings.load()
    assert mid.plugins.hover_throttle == 0.25
