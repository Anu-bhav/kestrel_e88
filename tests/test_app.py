from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from kestrel_e88.web.app import app


@pytest.fixture
def client(app_env: dict[str, str]) -> TestClient:
    # Use a real localhost host header: foreign Host headers are rejected by
    # the security middleware (DNS-rebinding protection).
    with TestClient(app, base_url="http://localhost") as client:
        yield client


def _go_live(client: TestClient) -> None:
    """Pretend a validated video frame just arrived so preflight passes."""
    core = client.app.state.core
    assert core is not None
    core.pipeline.latest_frame = b"\xff\xd8fake-jpeg\xff\xd9"
    core.pipeline.latest_frame_ts = time.monotonic()


def test_health_and_capabilities(client: TestClient) -> None:
    before = time.time()
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["drone_type"] == "e88 (wifi_cam)"
    # started_at is a wall-clock Unix timestamp, not a monotonic counter.
    assert isinstance(body["started_at"], float)
    assert body["started_at"] > 1_600_000_000
    assert abs(body["started_at"] - before) < 10.0
    assert isinstance(body["uptime_s"], float)
    assert 0.0 <= body["uptime_s"] < 10.0

    response = client.get("/capabilities")
    assert response.status_code == 200
    body = response.json()
    assert body["throttle_mode"] == "latched"
    assert body["commands"]["flip"] is False


def test_status_reports_receiver(client: TestClient) -> None:
    response = client.get("/status")
    assert response.status_code == 200
    body = response.json()
    assert body["video"]["receiver_running"] is True
    assert body["control"]["mode"] in {"latched", "abs", "touch"}
    assert body["control"]["armed"] is False
    assert "metrics" in body["control"]
    assert "owner" in body["control"]
    assert "owner_active" in body["control"]
    assert "owner_is_plugin" in body["control"]
    assert "safety" in body
    assert "diagnostics" in body
    video = body["video"]
    assert video["mjpeg_clients"] == 0
    assert video["mjpeg_clients_raw"] == 0
    assert video["mjpeg_clients_enhanced"] == 0
    assert video["health"]["raw"]["clients"] == 0
    assert video["health"]["enhanced"]["clients"] == 0
    assert video["health"]["enhancer"]["timeout_s"] > 0.0


def test_capture_photo_requires_frame(client: TestClient) -> None:
    response = client.post("/capture/photo")
    assert response.status_code == 503


def test_capture_photo_refuses_stale_frame(client: TestClient) -> None:
    _go_live(client)
    core = client.app.state.core
    assert core is not None
    core.pipeline.latest_frame_ts = time.monotonic() - 10.0
    response = client.post("/capture/photo")
    assert response.status_code == 503
    assert "stale" in response.json()["detail"]
    assert client.get("/captures").json()["captures"] == []


def test_capture_video_roundtrip(client: TestClient) -> None:
    from pathlib import Path

    assert client.post("/capture/video/start").status_code == 200
    assert client.get("/capture/status").json()["recording"] is True
    # Zero frames is an honest failure (422), never a fabricated filename.
    failed = client.post("/capture/video/stop")
    assert failed.status_code == 422
    assert "No frames were captured" in failed.json()["detail"]
    status = client.get("/capture/status").json()
    assert status["recording"] is False
    assert status["last_result"]["status"] == "failed"
    assert status["last_result"]["filename"] is None
    assert client.post("/capture/video/stop").status_code == 409

    # A session with at least one real frame completes and reports stats.
    started = client.post("/capture/video/start")
    assert started.status_code == 200
    filename = started.json()["filename"]
    core = client.app.state.core
    assert core is not None
    frame = Path(__file__).resolve().parents[1] / "scratch" / "fake_frame.jpg"
    core.capture.feed(frame.read_bytes())
    time.sleep(0.1)
    stopped = client.post("/capture/video/stop")
    assert stopped.status_code == 200
    body = stopped.json()
    assert body["status"] == "stopped"
    assert body["filename"] == filename
    assert body["frames_written"] >= 1
    assert body["fps_measured"] is False  # short single-frame recording
    assert client.get("/capture/status").json()["last_result"]["status"] == "completed"


def test_plugins_disabled(client: TestClient) -> None:
    assert client.get("/plugins").status_code == 404


def test_sentinel_is_completely_removed(client: TestClient) -> None:
    for method, path in (
        ("GET", "/sentinel/status"),
        ("POST", "/sentinel/start"),
        ("POST", "/sentinel/stop"),
        ("GET", "/sentinel/events"),
        ("GET", "/sentinel/mjpeg"),
    ):
        assert client.request(method, path).status_code == 404, path
    status = client.get("/status").json()
    assert "sentinel" not in status
    # No enhanced MJPEG client is connected, so the console displays raw.
    assert status["video"]["display"] == "raw"
    enhancement = status["video"]["enhancement"]
    assert enhancement["enabled"] is True
    assert enhancement["fallback"] is False
    assert enhancement["settings"]["quality"] == 88
    assert enhancement["settings"]["denoise"] == "nlmeans"


def test_enhanced_stream_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert {"/mjpeg", "/mjpeg/enhanced", "/stream", "/stream/enhanced"} <= paths


def test_websocket_control_roundtrip(client: TestClient) -> None:
    _go_live(client)
    assert client.post("/safety/arm").status_code == 200
    with client.websocket_connect("ws://localhost/ws") as ws:
        ws.send_json(
            {
                "type": "axes",
                "mode": "latched",
                "throttle": 0.5,
                "yaw": 0.0,
                "pitch": 1.0,
                "roll": 0.0,
            }
        )
        time.sleep(0.2)
        status = client.get("/status").json()
        assert status["control"]["source"].startswith("ws:")
        assert status["control"]["axes"]["pitch"] == 1.0
        assert status["control"]["armed"] is True


def test_ui_page_loads(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "Kestrel E88" in response.text
    assert "viewport-fit=cover" in response.text


def test_fake_frame_placeholder_is_served(client: TestClient) -> None:
    response = client.get("/static/fake_frame.svg")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert "NO LIVE FEED" in response.text


def test_console_assets_are_served(client: TestClient) -> None:
    script = client.get("/static/console.js")
    assert script.status_code == 200
    assert "panel-open" in script.text
    styles = client.get("/static/app.css")
    assert styles.status_code == 200
    assert ".controls-handle" in styles.text
    assert ".axis-overlay" in styles.text
    # Desktop screens get scaled chrome, and the raw feed is never cropped.
    assert "@media (min-width: 1100px)" in styles.text
    assert "object-fit: contain" in styles.text
    assert "object-fit: cover" not in styles.text
    assert ".touch-pad" in styles.text
    # Overlay chrome fades on phones/tablets; phone layout drops the quadrants
    # while keeping them proportional and symmetric on larger screens.
    assert "--chrome-opacity: 0.95" in styles.text
    assert "min-width: 15.6em" in styles.text
    assert "@media (max-width: 599px), (max-height: 480px)" in styles.text
