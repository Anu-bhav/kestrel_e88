from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from kestrel_e88.web.app import app


@pytest.fixture
def client(app_env: dict[str, str]) -> TestClient:
    with TestClient(app) as client:
        yield client


def test_health_and_capabilities(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["drone_type"] == "e88 (wifi_cam)"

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
    assert body["control"]["mode"] in {"latched", "abs"}


def test_capture_photo_requires_frame(client: TestClient) -> None:
    response = client.post("/capture/photo")
    assert response.status_code == 503


def test_capture_video_roundtrip(client: TestClient) -> None:
    assert client.post("/capture/video/start").status_code == 200
    assert client.get("/capture/status").json()["recording"] is True
    assert client.post("/capture/video/stop").status_code == 200
    assert client.post("/capture/video/stop").status_code == 409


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
    assert status["video"]["display"] == "enhanced"
    enhancement = status["video"]["enhancement"]
    assert enhancement["enabled"] is True
    assert enhancement["fallback"] is False
    assert enhancement["settings"]["quality"] == 88
    assert enhancement["settings"]["denoise"] == "nlmeans"


def test_enhanced_stream_routes_are_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert {"/mjpeg", "/mjpeg/enhanced", "/stream", "/stream/enhanced"} <= paths


def test_websocket_control_roundtrip(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "axes", "mode": "latched", "throttle": 0.5, "yaw": 0.0, "pitch": 1.0, "roll": 0.0})
        time.sleep(0.2)
        status = client.get("/status").json()
        assert status["control"]["source"] == "frontend"
        assert status["control"]["axes"]["pitch"] == 1.0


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
    # Desktop screens get scaled chrome and a full-bleed 4:3 feed.
    assert "@media (min-width: 1100px)" in styles.text
    assert "object-fit: cover" in styles.text
    assert "object-fit: contain" in styles.text
    # Overlay chrome fades on phones/tablets; phone layout drops the quadrants
    # while keeping them proportional and symmetric on larger screens.
    assert "--chrome-opacity: 0.95" in styles.text
    assert "min-width: 15.6em" in styles.text
    assert "@media (max-width: 599px), (max-height: 480px)" in styles.text
