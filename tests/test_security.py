from __future__ import annotations

import logging
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from kestrel_e88.config import Settings
from kestrel_e88.web.app import app, create_app
from kestrel_e88.web.security import host_is_allowed, normalize_host, origin_allowed


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("localhost", "localhost"),
        ("LOCALHOST:8000", "localhost"),
        ("127.0.0.1:8000", "127.0.0.1"),
        ("[::1]:8000", "::1"),
        ("kestrel.lan:80", "kestrel.lan"),
        ("", ""),
        (None, ""),
    ],
)
def test_normalize_host(header: str | None, expected: str) -> None:
    assert normalize_host(header) == expected


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "localhost:8000",
        "127.0.0.1:8000",
        "192.168.4.153",
        "[::1]:8000",
        "10.0.0.1",
    ],
)
def test_host_allowlist_accepts_loopback_and_ip_literals(host: str) -> None:
    assert host_is_allowed(host) is True


@pytest.mark.parametrize(
    "host",
    [
        None,
        "",
        "evil.example",
        "localhost.evil.example",
        "127.0.0.1.evil.example",
        "drone.local",
    ],
)
def test_host_allowlist_rejects_foreign_hosts(host: str | None) -> None:
    assert host_is_allowed(host) is False


def test_host_allowlist_accepts_configured_and_extra_hosts() -> None:
    assert host_is_allowed("kestrel.lan:8000", ("Kestrel.Lan",)) is True
    assert host_is_allowed("drone.local", extra_hosts=("drone.local",)) is True
    assert host_is_allowed("other.lan", ("kestrel.lan",)) is False


def test_origin_allowed_rules() -> None:
    # Non-browser clients (curl, scripts) send no Origin/Sec-Fetch-Site.
    assert origin_allowed(None, "localhost:8000") is True
    assert origin_allowed(None, "localhost:8000", sec_fetch_site="same-origin") is True
    assert origin_allowed(None, "localhost:8000", sec_fetch_site="none") is True
    assert origin_allowed(None, "localhost:8000", sec_fetch_site="cross-site") is False
    assert origin_allowed(None, "localhost:8000", sec_fetch_site="same-site") is False

    assert origin_allowed("http://localhost:8000", "localhost:8000") is True
    assert origin_allowed("http://127.0.0.1:8000", "127.0.0.1:8000") is True
    assert origin_allowed("http://localhost", "localhost") is True
    # The request scheme must match too: an HTTPS page cannot drive an HTTP
    # control server, and vice versa.
    assert origin_allowed("https://localhost", "localhost:443") is False
    assert (
        origin_allowed("https://localhost", "localhost:443", request_scheme="https")
        is True
    )
    assert (
        origin_allowed(
            "http://localhost:8000", "localhost:8000", request_scheme="https"
        )
        is False
    )
    assert (
        origin_allowed(
            "https://localhost:8000", "localhost:8000", request_scheme="https"
        )
        is True
    )
    assert (
        origin_allowed("http://localhost:80", "localhost", request_scheme="http")
        is True
    )

    assert origin_allowed("http://evil.example", "localhost:8000") is False
    assert origin_allowed("http://localhost:9999", "localhost:8000") is False
    assert origin_allowed("http://localhost:8000", "localhost") is False
    assert origin_allowed("null", "localhost:8000") is False
    assert origin_allowed("ftp://localhost:8000", "localhost:8000") is False
    assert origin_allowed("http://", "localhost:8000") is False
    assert origin_allowed("http://localhost:8000", None) is False


def test_middleware_rejects_foreign_host_header(app_env: dict[str, str]) -> None:
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/health", headers={"Host": "evil.example"}).status_code == 400
        assert (
            client.post("/safety/disarm", headers={"Host": "evil.example"}).status_code == 400
        )
        # Same request with a loopback Host succeeds.
        assert client.get("/health").status_code == 200


def test_middleware_blocks_cross_origin_unsafe_requests(app_env: dict[str, str]) -> None:
    with TestClient(app, base_url="http://localhost:8000") as client:
        cross_origin = client.post(
            "/safety/disarm", headers={"Origin": "http://evil.example"}
        )
        assert cross_origin.status_code == 403
        assert "Cross-origin" in cross_origin.json()["detail"]

        cross_site = client.post(
            "/safety/disarm", headers={"Sec-Fetch-Site": "cross-site"}
        )
        assert cross_site.status_code == 403

        null_origin = client.post("/safety/disarm", headers={"Origin": "null"})
        assert null_origin.status_code == 403

        # Same-origin browser requests and non-browser API clients are allowed.
        same_origin = client.post(
            "/safety/disarm", headers={"Origin": "http://localhost:8000"}
        )
        assert same_origin.status_code == 200
        no_origin = client.post("/safety/disarm")
        assert no_origin.status_code == 200

        # Read-only requests are not blocked by the origin check.
        assert (
            client.get("/health", headers={"Origin": "http://evil.example"}).status_code
            == 200
        )


def test_security_headers_are_added_to_success_and_error_responses(
    app_env: dict[str, str],
) -> None:
    expected = {
        "x-content-type-options": "nosniff",
        "x-frame-options": "DENY",
        "referrer-policy": "no-referrer",
        "content-security-policy": "frame-ancestors 'none'",
    }
    with TestClient(app, base_url="http://localhost:8000") as client:
        ok = client.get("/health")
        assert ok.status_code == 200
        for name, value in expected.items():
            assert ok.headers[name] == value, name

        blocked = client.post(
            "/safety/disarm", headers={"Origin": "http://evil.example"}
        )
        assert blocked.status_code == 403
        for name, value in expected.items():
            assert blocked.headers[name] == value, name

        bad_host = client.get("/health", headers={"Host": "evil.example"})
        assert bad_host.status_code == 400
        for name, value in expected.items():
            assert bad_host.headers[name] == value, name


def test_configured_allowed_hosts_and_non_loopback_warning(
    app_env: dict[str, str],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Keep pytest's caplog handler attached while the app starts.
    monkeypatch.setattr("kestrel_e88.web.app.configure_logging", lambda level: None)
    settings = replace(
        Settings.load(),
        web_host="drone.local",
        allowed_hosts=("kestrel.lan",),
    )
    custom = create_app(settings, ui_enabled=False)
    with (
        caplog.at_level(logging.WARNING, logger="kestrel_e88.runtime"),
        TestClient(custom, base_url="http://localhost") as client,
    ):
        assert client.get("/health", headers={"Host": "kestrel.lan:8000"}).status_code == 200
        assert client.get("/health", headers={"Host": "drone.local"}).status_code == 200
        assert client.get("/health", headers={"Host": "evil.example"}).status_code == 400
    assert "not loopback" in caplog.text
