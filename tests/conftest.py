from __future__ import annotations

import socket

import pytest


def _free_udp_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


@pytest.fixture
def app_env(tmp_path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    control_port = _free_udp_port()
    video_port = _free_udp_port()
    env = {
        "DRONE_IP": "127.0.0.1",
        "CONTROL_PORT": str(control_port),
        "VIDEO_PORT": str(video_port),
        "CONTROL_RATE": "25.0",
        "PLUGINS_ENABLED": "false",
        "CAPTURES_DIR": str(tmp_path / "captures"),
        "DIAGNOSTICS_DIR": str(tmp_path / "diagnostics"),
        "INPUT_CONFIG_PATH": str(tmp_path / "input.json"),
        "LOG_LEVEL": "WARNING",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return env
