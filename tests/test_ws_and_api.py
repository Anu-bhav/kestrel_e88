from __future__ import annotations

import json
import time
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from kestrel_e88.config import Settings
from kestrel_e88.services.input_config import InputConfigStore
from kestrel_e88.web.app import app, create_app


def _client(target_app=None) -> TestClient:
    return TestClient(target_app or app, base_url="http://localhost")


def _go_live(client: TestClient) -> None:
    core = client.app.state.core
    assert core is not None
    core.pipeline.latest_frame = b"\xff\xd8fake-jpeg\xff\xd9"
    core.pipeline.latest_frame_ts = time.monotonic()


def _wait_for(predicate, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met before timeout")


def _tiny_jpeg() -> bytes:
    import cv2
    import numpy as np

    image = np.zeros((48, 64, 3), dtype=np.uint8)
    image[:, :] = (60, 140, 220)
    ok, encoded = cv2.imencode(".jpg", image)
    assert ok
    return encoded.tobytes()


# --------------------------------------------------------------- app factory
def test_create_app_uses_injected_settings_and_state(app_env: dict[str, str]) -> None:
    settings = Settings.load()
    custom = create_app(settings, ui_enabled=False)
    assert custom.state.settings is settings
    assert custom.state.core is None
    with _client(custom) as client:
        assert client.app.state.core is not None
        assert client.app.state.core.settings is settings
        assert client.get("/health").status_code == 200
    assert custom.state.core is None
    # The module-level UI app remains usable with its own independent core.
    with _client() as client:
        assert client.app.state.core is not None
        assert client.app.state.core.settings is not settings
        assert client.get("/health").status_code == 200
        assert client.get("/").status_code == 200


def test_routes_return_503_without_core(app_env: dict[str, str]) -> None:
    settings = Settings.load()
    custom = create_app(settings, ui_enabled=False)
    # No context manager: lifespan never runs, so app.state.core stays None.
    client = TestClient(custom, base_url="http://localhost")
    assert client.get("/health").status_code == 503
    assert client.get("/status").status_code == 503


# ------------------------------------------------------------------ WebSocket
def test_ws_handshake_enforces_same_origin_and_host(app_env: dict[str, str]) -> None:
    with _client() as client:
        # Same-origin browser handshakes and non-browser clients (no Origin) work.
        for headers in ({}, {"Origin": "http://localhost"}):
            with client.websocket_connect("ws://localhost/ws", headers=headers) as ws:
                ws.send_json({"type": "ping"})
                assert ws.receive_json() == {"type": "pong"}

        for headers in (
            {"Origin": "http://evil.example"},
            {"Origin": "http://localhost:8000"},
            {"Origin": "null"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Host": "evil.example"},
        ):
            with (
                pytest.raises(WebSocketDisconnect),
                client.websocket_connect("ws://localhost/ws", headers=headers),
            ):
                pass

        # The browser input socket is guarded by the same handshake check.
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(
                "ws://localhost/ws/ui", headers={"Origin": "http://evil.example"}
            ),
        ):
            pass


def test_ws_accepts_documented_flip_command(app_env: dict[str, str]) -> None:
    with _client() as client:
        core = client.app.state.core
        _go_live(client)
        assert client.post("/safety/arm").status_code == 200
        with client.websocket_connect("ws://localhost/ws") as ws:
            # The schema accepts flip; the stock gate rejects it cleanly.
            ws.send_json({"type": "flip"})
            error = ws.receive_json()
            assert error["type"] == "error"
            assert "Flip is disabled" in error["detail"]

            core.controller.enable_flip = True
            ws.send_json({"type": "flip"})
            _wait_for(lambda: core.controller.protocol.has_pending_pulses())


def test_ws_rejects_malformed_and_non_finite_messages(app_env: dict[str, str]) -> None:
    with _client() as client:
        _go_live(client)
        assert client.post("/safety/arm").status_code == 200
        with client.websocket_connect("ws://localhost/ws") as ws:
            ws.send_text("{not json")
            assert ws.receive_json() == {"type": "error", "detail": "malformed JSON"}

            ws.send_json(["not", "an", "object"])
            assert ws.receive_json() == {
                "type": "error",
                "detail": "message must be a JSON object",
            }

            ws.send_json(
                {
                    "type": "axes",
                    "mode": "latched",
                    "throttle": float("nan"),
                    "yaw": 0.0,
                    "pitch": 0.0,
                    "roll": 0.0,
                }
            )
            assert ws.receive_json() == {"type": "error", "detail": "invalid message"}

            ws.send_json(
                {
                    "type": "axes",
                    "mode": "latched",
                    "throttle": float("inf"),
                    "yaw": 0.0,
                    "pitch": 0.0,
                    "roll": 0.0,
                }
            )
            assert ws.receive_json() == {"type": "error", "detail": "invalid message"}

            ws.send_json(
                {
                    "type": "axes",
                    "mode": "latched",
                    "throttle": 0.0,
                    "yaw": 0.0,
                    "pitch": 0.0,
                    "roll": 0.0,
                    "extra": "nope",
                }
            )
            assert ws.receive_json() == {"type": "error", "detail": "invalid message"}

            ws.send_json({"type": "unknown"})
            assert ws.receive_json() == {"type": "error", "detail": "invalid message"}

            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}


def test_ws_arm_disarm_and_disarmed_gating(app_env: dict[str, str]) -> None:
    with _client() as client:
        core = client.app.state.core
        with client.websocket_connect("ws://localhost/ws") as ws:
            # Video is not live yet, so preflight rejects arming.
            ws.send_json({"type": "arm"})
            rejected = ws.receive_json()
            assert rejected["type"] == "error"
            assert rejected["detail"] == "arm rejected"
            assert any("Video stream is not live" in r for r in rejected["reasons"])
            assert core.controller.armed is False

            _go_live(client)
            ws.send_json({"type": "arm"})
            assert ws.receive_json() == {"type": "ack", "command": "arm", "armed": True}

            ws.send_json({"type": "disarm"})
            assert ws.receive_json() == {"type": "ack", "command": "disarm", "armed": False}

            ws.send_json(
                {
                    "type": "axes",
                    "mode": "latched",
                    "throttle": 0.0,
                    "yaw": 0.0,
                    "pitch": 1.0,
                    "roll": 0.0,
                }
            )
            error = ws.receive_json()
            assert error["type"] == "error"
            assert "axes rejected" in error["detail"]
            assert core.controller.snapshot()["axes"]["pitch"] == 0.0

            ws.send_json({"type": "takeoff"})
            error = ws.receive_json()
            assert error["type"] == "error"
            assert "disarmed" in error["detail"]


def test_ws_multi_client_ownership_and_disconnect_isolation(app_env: dict[str, str]) -> None:
    with _client() as client:
        core = client.app.state.core
        _go_live(client)
        assert client.post("/safety/arm").status_code == 200

        with client.websocket_connect("ws://localhost/ws") as ws1:
            ws1.send_json(
                {
                    "type": "axes",
                    "mode": "latched",
                    "throttle": 0.0,
                    "yaw": 0.0,
                    "pitch": 1.0,
                    "roll": 0.0,
                }
            )
            _wait_for(lambda: core.controller.snapshot()["axes"]["pitch"] == 1.0)
            owner = core.controller.owner_source
            assert owner is not None and owner.startswith("ws:")

            with client.websocket_connect("ws://localhost/ws") as ws2:
                ws2.send_json(
                    {
                        "type": "axes",
                        "mode": "latched",
                        "throttle": 0.0,
                        "yaw": 0.0,
                        "pitch": -1.0,
                        "roll": 0.0,
                    }
                )
                error = ws2.receive_json()
                assert error["type"] == "error"
                assert "axes rejected" in error["detail"]
                # Switching mode is rejected while another client owns the lease.
                ws2.send_json(
                    {
                        "type": "axes",
                        "mode": "abs",
                        "throttle": 0.0,
                        "yaw": 0.0,
                        "pitch": 0.0,
                        "roll": 0.0,
                    }
                )
                error = ws2.receive_json()
                assert error["type"] == "error"
                assert "another client" in error["detail"]
            # ws2 disconnected without owning the lease: ws1 keeps control.
            assert core.controller.owner_source == owner
            assert core.controller.snapshot()["axes"]["pitch"] == 1.0

        # ws1 disconnected: its lease is released and controls neutralised.
        _wait_for(lambda: core.controller.owner_source is None)
        snap = core.controller.snapshot()
        assert snap["axes"]["pitch"] == 0.0
        assert snap["armed"] is True

        # Another client can now take over.
        with client.websocket_connect("ws://localhost/ws") as ws3:
            ws3.send_json(
                {
                    "type": "axes",
                    "mode": "latched",
                    "throttle": 0.0,
                    "yaw": 0.0,
                    "pitch": -1.0,
                    "roll": 0.0,
                }
            )
            _wait_for(lambda: core.controller.snapshot()["axes"]["pitch"] == -1.0)


# ------------------------------------------------------------------- /ws/ui
def test_ws_ui_spoof_rejected_and_disconnect_isolated(
    app_env: dict[str, str],
) -> None:
    with _client() as client:
        core = client.app.state.core
        assert core is not None
        with client.websocket_connect("ws://localhost/ws/ui") as ws1:
            ws1.send_json({"client_id": "tab-a", "keys": ["w"], "seq": 1})
            _wait_for(lambda: core.ui_input.latest("tab-a") is not None)

            # Second connection cannot claim the id already bound to ws1.
            with client.websocket_connect("ws://localhost/ws/ui") as ws2:
                ws2.send_json({"client_id": "tab-a", "keys": ["s"], "seq": 99})
                # A subsequent valid snapshot from ws2's own id proves the
                # spoofed one was dropped (processed in order).
                ws2.send_json({"client_id": "tab-b", "keys": ["d"], "seq": 2})
                _wait_for(lambda: core.ui_input.latest("tab-b") is not None)
                stored, _age = core.ui_input.latest("tab-a")
                assert stored.seq == 1
                assert stored.keys == ["w"]

                # A connection bound to tab-b may not switch ids mid-stream.
                ws2.send_json({"client_id": "tab-c", "keys": ["a"], "seq": 3})
                ws2.send_json({"client_id": "tab-b", "keys": ["q"], "seq": 4})
                _wait_for(
                    lambda: (stored := core.ui_input.latest("tab-b")) is not None
                    and stored[0].seq == 4
                )
                assert "tab-c" not in core.ui_input.client_ids()
            # ws2 disconnecting must not evict ws1's registration.
            assert core.ui_input.client_ids() == ["tab-a"]
            assert core.ui_input.latest("tab-a") is not None
        _wait_for(lambda: core.ui_input.client_count() == 0)


def test_ws_ui_changed_client_id_warning_and_throttled_logs(
    app_env: dict[str, str], monkeypatch
) -> None:
    import logging

    from kestrel_e88.web import api as api_module

    captured: list[tuple[int, str, tuple[object, ...]]] = []
    monkeypatch.setattr(
        api_module.logger,
        "log",
        lambda level, message, *args: captured.append((level, message, args)),
    )
    with _client() as client:
        core = client.app.state.core
        assert core is not None
        with client.websocket_connect("ws://localhost/ws/ui") as ws:
            ws.send_json({"client_id": "tab-bound", "keys": [], "seq": 1})
            _wait_for(lambda: core.ui_input.latest("tab-bound") is not None)
            for seq in range(2, 8):
                ws.send_json({"client_id": "tab-other", "keys": [], "seq": seq})
            ws.send_json({"client_id": "tab-bound", "keys": ["w"], "seq": 8})
            _wait_for(
                lambda: (stored := core.ui_input.latest("tab-bound")) is not None
                and stored[0].seq == 8
            )
            assert core.ui_input.client_ids() == ["tab-bound"]
    rejections = [
        entry for entry in captured if "changed client_id" in entry[1]
    ]
    # First rejection logs immediately; the remaining burst is suppressed and
    # gets aggregated into the next summary once the throttle window passes.
    assert len(rejections) == 1
    assert rejections[0][0] == logging.WARNING
    assert rejections[0][2] == ("tab-other", "tab-bound")


def test_throttled_log_aggregates_repeats_and_emits_summary(caplog, monkeypatch) -> None:
    import logging

    from kestrel_e88.web import api as api_module

    clock = {"now": 100.0}
    monkeypatch.setattr(api_module.time, "monotonic", lambda: clock["now"])
    log = api_module._ThrottledLog(interval=5.0)
    logger = logging.getLogger("kestrel_e88.test.throttle")
    with caplog.at_level(logging.WARNING, logger=logger.name):
        for _ in range(4):
            log.log(logger, logging.WARNING, "repeated %s", "event")
        clock["now"] = 106.0
        log.log(logger, logging.WARNING, "repeated %s", "event")
        clock["now"] = 106.5
        log.log(logger, logging.WARNING, "repeated %s", "event")
        clock["now"] = 112.0
        log.log(logger, logging.WARNING, "repeated %s", "event")
    messages = [r.getMessage() for r in caplog.records if r.name == logger.name]
    assert messages == [
        "repeated event",
        "repeated event (3 similar messages suppressed)",
        "repeated event (1 similar messages suppressed)",
    ]


def test_ws_error_replies_preserved_under_malformed_flood(
    app_env: dict[str, str],
) -> None:
    with _client() as client, client.websocket_connect("ws://localhost/ws") as ws:
        for _ in range(12):
            ws.send_text("{not json")
        for _ in range(12):
            reply = ws.receive_json()
            assert reply == {"type": "error", "detail": "malformed JSON"}
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_ws_ui_registry_push_validation_and_disconnect_release(
    app_env: dict[str, str],
) -> None:
    with _client() as client:
        core = client.app.state.core
        assert core is not None
        with client.websocket_connect("ws://localhost/ws/ui") as ws:
            ws.send_json(
                {
                    "client_id": "tab-1",
                    "keys": ["w"],
                    "seq": 1,
                    "ts": 0.5,
                }
            )
            _wait_for(lambda: core.ui_input.latest("tab-1") is not None)
            snapshot, age = core.ui_input.latest("tab-1")
            assert snapshot.keys == ["w"]
            assert snapshot.seq == 1
            assert age >= 0.0

            # Invalid snapshots are ignored and do not register the client.
            ws.send_json({"client_id": "bad", "touch": {"left_x": 2.0}})
            ws.send_json({"client_id": "bad id", "keys": []})
            ws.send_json({"client_id": "bad", "seq": 1, "extra": True})
            # A following valid snapshot is processed in order after the
            # ignored ones, so once it lands the invalid ones were handled.
            ws.send_json({"client_id": "tab-1", "keys": ["d"], "seq": 2})
            _wait_for(
                lambda: (stored := core.ui_input.latest("tab-1")) is not None
                and stored[0].seq == 2
            )
            assert "bad" not in core.ui_input.client_ids()
            assert core.ui_input.client_count() == 1
        _wait_for(lambda: core.ui_input.client_count() == 0)

        # A UI client lease is released when its input socket disconnects.
        _go_live(client)
        assert client.post("/safety/arm").status_code == 200
        assert core.controller.set_mode("touch", source="ui:tab-2") is True
        assert core.controller.set_axes_from("ui:tab-2", 0.0, 0.5, 0.0, 0.0) is True
        assert core.controller.owner_source == "ui:tab-2"
        with client.websocket_connect("ws://localhost/ws/ui") as ws:
            ws.send_json({"client_id": "tab-2", "touch": {"active": True, "left_x": 0.5}})
            _wait_for(lambda: core.ui_input.latest("tab-2") is not None)
            assert client.get("/status").json()["input"]["ui_clients"] == 1
        _wait_for(lambda: core.controller.owner_source is None)
        assert core.ui_input.client_count() == 0
        assert core.controller.snapshot()["axes"]["yaw"] == 0.0


# -------------------------------------------------------------------- safety
def test_safety_endpoints_preflight_and_arm_disarm(app_env: dict[str, str]) -> None:
    with _client() as client:
        core = client.app.state.core
        status = client.get("/safety/status").json()
        assert status["armed"] is False
        assert status["preflight"]["ready"] is False
        assert status["preflight"]["mode"] == "latched"
        assert "Video stream is not live" in status["preflight"]["reasons"]

        rejected = client.post("/safety/arm")
        assert rejected.status_code == 409
        body = rejected.json()
        assert body["status"] == "rejected"
        assert body["armed"] is False
        assert "Video stream is not live" in body["reasons"]
        assert body["preflight"]["ready"] is False
        assert core.controller.armed is False

        _go_live(client)
        ready = client.get("/safety/status").json()
        assert ready["preflight"]["ready"] is True
        assert ready["preflight"]["reasons"] == []
        assert all(ready["preflight"]["checks"].values())

        armed = client.post("/safety/arm")
        assert armed.status_code == 200
        assert armed.json()["armed"] is True
        assert core.controller.armed is True

        assert client.post("/safety/disarm").json() == {"status": "disarmed", "armed": False}
        assert core.controller.armed is False


# -------------------------------------------------------------- input config
def test_input_config_api_validates_persists_and_applies(app_env: dict[str, str]) -> None:
    with _client() as client:
        core = client.app.state.core
        default = client.get("/input/config").json()
        assert default["deadzone"] == 0.08
        assert default["profile"] == "precise"
        assert default["stick_sensitivity"] == 1.0
        assert default["key_bindings"]["throttle_up"] == ["r"]

        bad = client.put("/input/config", json={"deadzone": 0.9})
        assert bad.status_code == 422
        bad_profile = client.put("/input/config", json={"profile": "sport"})
        assert bad_profile.status_code == 422
        bad_sensitivity = client.put("/input/config", json={"stick_sensitivity": 0.1})
        assert bad_sensitivity.status_code == 422
        bad_keys = client.put("/input/config", json={"key_bindings": {"pitch_up": ["w"]}})
        assert bad_keys.status_code == 422
        assert core.input_config.get().deadzone == 0.08

        bindings = dict(default["key_bindings"])
        bindings["throttle_up"] = ["I"]
        bindings["throttle_down"] = ["k"]
        response = client.put(
            "/input/config",
            json={
                "deadzone": 0.2,
                "invert_yaw": True,
                "profile": "aggressive",
                "stick_sensitivity": 0.55,
                "key_bindings": bindings,
            },
        )
        assert response.status_code == 200
        saved = response.json()
        assert saved["deadzone"] == 0.2
        assert saved["invert_yaw"] is True
        assert saved["profile"] == "aggressive"
        assert saved["stick_sensitivity"] == 0.55
        assert saved["key_bindings"]["throttle_up"] == ["i"]
        assert client.get("/input/config").json() == saved
        assert core.model.profile.name == "aggressive"
        assert core.model.stick_sensitivity == 0.55

        reloaded = InputConfigStore(core.input_config.path)
        assert reloaded.get().deadzone == 0.2
        assert reloaded.get().profile == "aggressive"
        assert reloaded.get().stick_sensitivity == 0.55


# --------------------------------------------------------------- diagnostics
def test_diagnostics_endpoints_and_export(app_env: dict[str, str]) -> None:
    with _client() as client:
        core = client.app.state.core
        assert core is not None
        body = client.get("/diagnostics").json()
        assert body["enabled"] is True
        assert body["events_total"] >= 1  # startup event
        assert isinstance(body["recent"], list)
        assert "log_file" in body
        assert core.diagnostics.flush(timeout=2.0) is True

        export = client.get("/diagnostics/export")
        assert export.status_code == 200
        assert export.headers["content-type"].startswith("application/x-ndjson")
        assert "kestrel-e88-events.jsonl" in export.headers["content-disposition"]
        assert export.headers["cache-control"] == "no-store"
        lines = [json.loads(line) for line in export.text.splitlines() if line]
        assert any(entry["event"] == "startup" for entry in lines)

        status = client.get("/status").json()
        assert status["diagnostics"]["events_total"] >= 1
        assert "events_dropped" in status["diagnostics"]


def test_diagnostics_disabled_has_no_export(app_env: dict[str, str]) -> None:
    settings = replace(Settings.load(), diagnostics_enabled=False)
    with _client(create_app(settings, ui_enabled=False)) as client:
        body = client.get("/diagnostics").json()
        assert body["enabled"] is False
        assert body["log_size_bytes"] == 0
        assert client.get("/diagnostics/export").status_code == 404


# ------------------------------------------------------------ capture manager
def test_capture_manager_api_list_download_delete_and_active_guard(
    app_env: dict[str, str],
) -> None:
    with _client() as client:
        core = client.app.state.core
        assert core is not None
        _go_live(client)
        assert client.post("/capture/photo").status_code == 200
        listed = client.get("/captures").json()
        assert len(listed["captures"]) == 1
        photo = listed["captures"][0]
        assert photo["kind"] == "photo"
        assert photo["url"] == f"/captures/{photo['name']}"
        assert photo["size_bytes"] == len(b"\xff\xd8fake-jpeg\xff\xd9")

        download = client.get(photo["url"])
        assert download.status_code == 200
        assert download.headers["content-type"] == "image/jpeg"
        assert download.content == b"\xff\xd8fake-jpeg\xff\xd9"
        assert download.headers["cache-control"] == "no-store"

        assert client.get("/captures/missing.jpg").status_code == 404
        # Backslash traversal stays inside the route pattern and is rejected.
        assert client.get("/captures/..%5C..%5Cetc%5Cpasswd").status_code == 404
        assert client.delete("/captures/missing.jpg").status_code == 404

        assert client.delete(photo["url"]).status_code == 200
        assert client.delete(photo["url"]).status_code == 404
        assert client.get("/captures").json()["captures"] == []

        started = client.post("/capture/video/start")
        assert started.status_code == 200
        name = started.json()["filename"]
        core.capture.feed(_tiny_jpeg())
        active_delete = client.delete(f"/captures/{name}")
        assert active_delete.status_code == 409
        assert "active recording" in active_delete.json()["detail"]
        assert client.post("/capture/video/stop").status_code == 200
        assert client.delete(f"/captures/{name}").status_code == 200


# ------------------------------------------------------------------- plugins
def test_plugins_api_requires_arm_single_active_and_stop(app_env: dict[str, str]) -> None:
    settings = replace(Settings.load(), plugins_enabled=True)
    with _client(create_app(settings, ui_enabled=False)) as client:
        core = client.app.state.core
        assert core is not None
        assert core.plugins is not None
        listed = client.get("/plugins").json()
        assert set(listed["available"]) == {
            "CircleManeuverPlugin",
            "SquareManeuverPlugin",
            "TimedHoverPlugin",
            "SlowRotatePlugin",
            "Figure8Plugin",
        }
        assert listed["running"] == []

        assert client.post("/plugins/Unknown/start").status_code == 404
        assert client.post("/plugins/TimedHoverPlugin/start").status_code == 409
        assert client.post("/plugins/TimedHoverPlugin/stop").status_code == 409

        _go_live(client)
        assert client.post("/safety/arm").status_code == 200
        assert client.post("/plugins/TimedHoverPlugin/start").status_code == 200
        assert client.get("/plugins").json()["running"] == ["TimedHoverPlugin"]
        second = client.post("/plugins/SlowRotatePlugin/start")
        assert second.status_code == 409
        assert "already running" in second.json()["detail"]

        assert client.post("/plugins/TimedHoverPlugin/stop").status_code == 200
        assert client.get("/plugins").json()["running"] == []
        assert client.post("/plugins/TimedHoverPlugin/stop").status_code == 409
        assert core.controller.owner_source is None


# --------------------------------------------------------- control ownership
def test_control_ownership_endpoints_and_pilot_conflicts(app_env: dict[str, str]) -> None:
    with _client() as client:
        core = client.app.state.core
        assert core is not None
        owner = client.get("/control/owner").json()
        assert owner["owner"] is None
        assert owner["owner_active"] is False
        assert owner["armed"] is False

        # Taking control while disarmed is rejected with 409.
        rejected = client.post("/control/take")
        assert rejected.status_code == 409
        assert rejected.json()["accepted"] is False
        assert rejected.json()["reason"] == "disarmed"

        _go_live(client)
        assert client.post("/safety/arm").status_code == 200
        taken = client.post("/control/take")
        assert taken.status_code == 200
        body = taken.json()
        assert body["accepted"] is True
        assert body["owner"] == "api"
        assert body["ownership"]["owner"] == "api"
        assert body["ownership"]["owner_active"] is True

        # API owner claimed via claim_control; another source cannot write
        # while the API is an active pilot, while the API can keep flying.
        controller = core.controller
        assert controller.set_axes_from("ui:tab-x", 0.0, 0.5, 0.0, 0.0) is False
        assert controller.set_axes_from("api", 0.0, 0.2, 0.0, 0.0) is True
        assert controller.ownership()["owner"] == "api"

        released = client.post("/control/release")
        assert released.status_code == 200
        assert released.json()["accepted"] is True
        assert released.json()["ownership"]["owner"] is None
        # Releasing again is a no-op conflict.
        second = client.post("/control/release")
        assert second.status_code == 409
        assert second.json()["reason"] == "not_owner"

        # After release another client can take control, and the API cannot
        # release someone else's lease.
        assert controller.claim_control("ui:tab-x").accepted is True
        conflict = client.post("/control/take")
        assert conflict.status_code == 200  # Take control is the explicit override.
        assert conflict.json()["owner"] == "api"
        assert controller.release_control("ui:tab-x").accepted is False


# -------------------------------------------------------- input config extras
def test_input_config_reset_export_and_import(app_env: dict[str, str]) -> None:
    with _client() as client:
        core = client.app.state.core
        assert core is not None
        default = client.get("/input/config").json()
        bindings = dict(default["key_bindings"])
        bindings["pitch_up"] = ["ArrowUp"]
        custom = {
            "deadzone": 0.25,
            "invert_roll": True,
            "profile": "normal",
            "touch_release_mode": "idle",
            "key_bindings": bindings,
        }
        updated = client.put("/input/config", json=custom)
        assert updated.status_code == 200
        assert updated.json()["touch_release_mode"] == "idle"
        assert updated.json()["invert_roll"] is True

        export = client.get("/input/config/export")
        assert export.status_code == 200
        assert export.headers["content-type"].startswith("application/json")
        assert "kestrel-e88-input.json" in export.headers["content-disposition"]
        assert export.headers["cache-control"] == "no-store"
        exported = export.json()
        assert exported["deadzone"] == 0.25
        assert exported["touch_release_mode"] == "idle"
        assert exported["key_bindings"]["pitch_up"] == ["ArrowUp"]

        reset = client.post("/input/config/reset")
        assert reset.status_code == 200
        reset_body = reset.json()
        assert reset_body["deadzone"] == default["deadzone"]
        assert reset_body["profile"] == "precise"
        assert reset_body["touch_release_mode"] == "hover"
        assert reset_body["key_bindings"] == default["key_bindings"]

        imported = client.post("/input/config/import", json=exported)
        assert imported.status_code == 200
        assert imported.json() == exported
        assert client.get("/input/config").json() == exported

        # Duplicate cross-action bindings are rejected on import too.
        duplicate = dict(exported)
        dup_keys = dict(exported["key_bindings"])
        dup_keys["yaw_left"] = dup_keys["yaw_right"]
        duplicate["key_bindings"] = dup_keys
        bad = client.post("/input/config/import", json=duplicate)
        assert bad.status_code == 422


# -------------------------------------------------------------- video health
def test_video_health_and_enhanced_reset_endpoints(
    app_env: dict[str, str], monkeypatch
) -> None:
    with _client() as client:
        core = client.app.state.core
        assert core is not None
        health = client.get("/video/health").json()
        assert set(health) >= {"raw", "enhanced", "enhancer", "total_clients"}
        assert health["raw"]["clients"] == 0
        assert health["enhancer"]["state"] == "active"

        reset = client.post("/video/enhanced/reset")
        assert reset.status_code == 200
        body = reset.json()
        assert body["status"] == "reset"
        assert body["health"]["enhancer"]["state"] == "active"

        status = client.get("/status").json()
        assert status["video"]["mjpeg_clients"] == 0
        assert status["video"]["health"]["enhancer"]["state"] == "active"
        assert status["plugins"]["status"] is None or isinstance(
            status["plugins"]["status"], dict
        )

    monkeypatch.setenv("ENHANCE_ENABLED", "false")
    disabled_settings = Settings.load()
    assert disabled_settings.enhancement.enabled is False
    with _client(create_app(disabled_settings, ui_enabled=False)) as client:
        health = client.get("/video/health").json()
        assert health["enhancer"]["state"] == "disabled"
        disabled = client.post("/video/enhanced/reset")
        assert disabled.status_code == 409
        assert "disabled" in disabled.json()["detail"]


# --------------------------------------------------- phase 7 discoveries API
def test_input_config_trims_api_apply_export_and_reset(
    app_env: dict[str, str],
) -> None:
    with _client() as client:
        core = client.app.state.core
        default = client.get("/input/config").json()
        assert (
            default["trim_yaw"],
            default["trim_roll"],
            default["trim_pitch"],
        ) == (0, 0, 0)

        bad = client.put("/input/config", json={**default, "trim_yaw": 16})
        assert bad.status_code == 422

        payload = {
            **default,
            "trim_yaw": 15,
            "trim_roll": -15,
            "trim_pitch": 6,
        }
        response = client.put("/input/config", json=payload)
        assert response.status_code == 200
        saved = response.json()
        assert (
            saved["trim_yaw"],
            saved["trim_roll"],
            saved["trim_pitch"],
        ) == (15, -15, 6)
        # Trims are mirrored as raw byte offsets onto the RC model.
        assert core.model.trim_yaw == 15.0
        assert core.model.trim_roll == -15.0
        assert core.model.trim_pitch == 6.0

        exported = client.get("/input/config/export").json()
        assert (
            exported["trim_yaw"],
            exported["trim_roll"],
            exported["trim_pitch"],
        ) == (15, -15, 6)

        reset = client.post("/input/config/reset")
        assert reset.status_code == 200
        reset_body = reset.json()
        assert (
            reset_body["trim_yaw"],
            reset_body["trim_roll"],
            reset_body["trim_pitch"],
        ) == (0, 0, 0)
        assert (
            core.model.trim_yaw,
            core.model.trim_roll,
            core.model.trim_pitch,
        ) == (0.0, 0.0, 0.0)

        imported = client.post("/input/config/import", json=exported)
        assert imported.status_code == 200
        assert imported.json() == exported
        assert core.model.trim_yaw == 15.0


def test_camera_commands_capabilities_and_probe_exposure(
    app_env: dict[str, str], monkeypatch
) -> None:
    with _client() as client:
        core = client.app.state.core
        caps = client.get("/capabilities").json()
        assert caps["commands"]["flip"] is False
        assert caps["commands"]["camera_rotate"] is True
        assert caps["commands"]["camera_switch"] is False
        assert caps["camera_type"] in (0, 1, 2)
        assert "camera_type_name" in caps

        calls: list[str] = []
        monkeypatch.setattr(
            core.receiver,
            "send_camera_command",
            lambda command: calls.append(command) or True,
        )
        # Camera-type 1 (MJPEG, our variant): rotate works, switch is rejected.
        monkeypatch.setattr(core.receiver, "camera_type", lambda: 1)
        rotate = client.post("/video/camera/rotate")
        assert rotate.status_code == 200
        assert rotate.json() == {"status": "sent", "command": "rotate"}
        assert calls == ["rotate"]
        switch = client.post("/video/camera/switch")
        assert switch.status_code == 409
        assert calls == ["rotate"]
        caps = client.get("/capabilities").json()
        assert caps["commands"]["camera_switch"] is False
        assert caps["camera_type"] == 1
        assert caps["camera_type_name"] == "mjpeg-8byte"

        # Camera-type 2 (H264 variant) allows switch; flip follows config.
        core.controller.enable_flip = True
        monkeypatch.setattr(core.receiver, "camera_type", lambda: 2)
        caps = client.get("/capabilities").json()
        assert caps["commands"]["flip"] is True
        assert caps["commands"]["camera_switch"] is True
        assert caps["camera_type_name"] == "h264-20byte"
        switch = client.post("/video/camera/switch")
        assert switch.status_code == 200
        assert switch.json() == {"status": "sent", "command": "switch"}
        assert calls == ["rotate", "switch"]

        status = client.get("/status").json()
        assert status["video"]["camera_type"] == 2
        health = client.get("/video/health").json()
        assert health["camera_type"] == 2
        assert health["camera_type_name"] == "h264-20byte"

        # Receiver not running → the endpoint reports 409.
        monkeypatch.setattr(core.receiver, "send_camera_command", lambda command: False)
        assert client.post("/video/camera/rotate").status_code == 409
