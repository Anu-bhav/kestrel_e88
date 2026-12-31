"""End-to-end scenario against a fake E88 drone over real UDP sockets.

The fake drone implements the E88 WiFi_CAM wire behaviour: it binds the
video port, answers ``Bv`` start/keepalive requests and streams TZH-framed
JPEG at ~25 fps (capped at 30 fps like the real feed), while a second socket
records the 8-byte control packets the app sends at 25 Hz. The app under test
is the real ``create_app`` stack: receiver, pipeline, enhancer, controller,
capture, plugins and the HTTP/WebSocket API.
"""

from __future__ import annotations

import contextlib
import select
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kestrel_e88.config import Settings
from kestrel_e88.protocol.e88_video import PROBE_MJPEG_REPLY
from kestrel_e88.web.app import create_app


def _free_udp_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def _tiny_jpeg() -> bytes:
    import cv2
    import numpy as np

    image = np.zeros((48, 64, 3), dtype=np.uint8)
    image[:, :] = (40, 120, 220)
    ok, encoded = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
    assert ok
    return encoded.tobytes()


def _wait_for(predicate: Callable[[], bool], timeout: float = 5.0, message: str = "condition") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError(f"{message} not met within {timeout:.1f}s")


class FakeE88Drone:
    """Threaded fake drone: Bv handshake + TZH JPEG out, control packets in.

    The frame sender runs on its own deadline-based thread (decoupled from
    socket polling) so GIL contention from a busy test client cannot starve
    the ~25 fps feed the way the real drone's dedicated hardware would not.
    """

    CHUNK_SIZE = 30000

    def __init__(self, video_port: int, control_port: int, jpeg: bytes, fps: float = 25.0) -> None:
        assert 1.0 <= fps <= 30.0
        self.jpeg = jpeg
        self.interval = 1.0 / fps
        self._chunks = [
            jpeg[i : i + self.CHUNK_SIZE] for i in range(0, len(jpeg), self.CHUNK_SIZE)
        ]
        self.video_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.video_sock.bind(("127.0.0.1", video_port))
        self.video_sock.setblocking(False)
        self.control_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.control_sock.bind(("127.0.0.1", control_port))
        self.control_sock.setblocking(False)
        self._stop = threading.Event()
        self._rx_thread = threading.Thread(target=self._rx_loop, name="FakeE88Rx", daemon=True)
        self._tx_thread = threading.Thread(target=self._tx_loop, name="FakeE88Tx", daemon=True)
        self.client: tuple[str, int] | None = None
        self.frames_sent = 0
        self.start_requests = 0
        self.control_packets: list[bytes] = []
        self.video_commands: list[bytes] = []
        self._probe_replied = False
        self._lock = threading.Lock()

    def start(self) -> None:
        self._rx_thread.start()
        self._tx_thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._rx_thread.join(timeout=2.0)
        self._tx_thread.join(timeout=2.0)
        self.video_sock.close()
        self.control_sock.close()

    def snapshot(self) -> tuple[list[bytes], int, int]:
        with self._lock:
            return list(self.control_packets), self.start_requests, self.frames_sent

    def video_commands_snapshot(self) -> list[bytes]:
        with self._lock:
            return list(self.video_commands)

    def _rx_loop(self) -> None:
        while not self._stop.is_set():
            ready, _, _ = select.select(
                [self.video_sock, self.control_sock], [], [], 0.05
            )
            for sock in ready:
                try:
                    data, addr = sock.recvfrom(65535)
                except OSError:
                    continue
                if sock is self.video_sock:
                    with self._lock:
                        self.video_commands.append(bytes(data))
                    if data.startswith(b"Bv"):
                        with self._lock:
                            self.client = addr
                            self.start_requests += 1
                            reply = not self._probe_replied
                            self._probe_replied = True
                        if reply:
                            # Stock drone camera-type probe reply (MJPEG).
                            with contextlib.suppress(OSError):
                                self.video_sock.sendto(PROBE_MJPEG_REPLY, addr)
                else:
                    with self._lock:
                        self.control_packets.append(data)

    def _tx_loop(self) -> None:
        seq = 0
        next_send = time.monotonic()
        while not self._stop.is_set():
            now = time.monotonic()
            if now < next_send:
                self._stop.wait(min(0.01, next_send - now))
                continue
            with self._lock:
                client = self.client
            if client is not None:
                seq = (seq % 255) + 1
                header = bytes((seq, 0, 0, 0)) + b"TZH\x00"
                for chunk in self._chunks:
                    try:
                        self.video_sock.sendto(header + chunk, client)
                    except OSError:
                        break
                with self._lock:
                    self.frames_sent += 1
            # Deadline-based cadence with catch-up so GIL hiccups do not
            # accumulate lag; never bursts more than one frame per tick.
            next_send = max(next_send + self.interval, now + self.interval)


@pytest.fixture
def fake_drone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    video_port = _free_udp_port()
    control_port = _free_udp_port()
    drone = FakeE88Drone(video_port, control_port, _tiny_jpeg(), fps=25.0)
    drone.start()
    env = {
        "DRONE_IP": "127.0.0.1",
        "CONTROL_PORT": str(control_port),
        "VIDEO_PORT": str(video_port),
        "CONTROL_RATE": "25.0",
        "PLUGINS_ENABLED": "true",
        "AUTOPILOT_START_COUNTDOWN_S": "0.2",
        "CAPTURES_DIR": str(tmp_path / "captures"),
        "DIAGNOSTICS_DIR": str(tmp_path / "diagnostics"),
        "INPUT_CONFIG_PATH": str(tmp_path / "input.json"),
        "LOG_LEVEL": "WARNING",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    try:
        yield drone
    finally:
        drone.stop()


def _pump_until(
    ws,
    axes: dict[str, float],
    predicate: Callable[[], bool],
    *,
    timeout: float = 4.0,
    mode: str = "latched",
) -> bool:
    """Keep a realistic client alive: push axes at ~20 Hz until predicate."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ws.send_json({"type": "axes", "mode": mode, **axes})
        if predicate():
            return True
        time.sleep(0.05)
    return False


def _byte_seen(packets: list[bytes], index: int, low: int, high: int) -> bool:
    return any(low <= p[index] <= high for p in packets)


def test_full_flight_scenario_against_fake_drone(fake_drone: FakeE88Drone) -> None:
    settings = Settings.load()
    app = create_app(settings, ui_enabled=False)
    with TestClient(app, base_url="http://localhost") as client:
        core = client.app.state.core
        assert core is not None

        def packets(since: int = 0) -> list[bytes]:
            return fake_drone.snapshot()[0][since:]

        # 1. The fake drone streams at 25 fps and the pipeline goes live.
        _wait_for(
            lambda: client.get("/video/health").json()["raw"]["live"] is True,
            message="raw video live",
        )
        _wait_for(
            lambda: client.get("/video/health").json().get("camera_type") == 1,
            message="camera-type probe reply",
        )
        health = client.get("/video/health").json()
        assert health["enhancer"]["state"] == "active"
        assert health["camera_type_name"] == "mjpeg-8byte"
        assert client.get("/safety/status").json()["preflight"]["ready"] is True

        # 2. Arm, run a plugin through its safety envelope. The plugin's
        #    default hover_throttle 0.0 maps to centred hover (byte 128).
        assert client.post("/safety/arm").status_code == 200
        plugin_base = len(fake_drone.snapshot()[0])
        assert client.post("/plugins/TimedHoverPlugin/start").status_code == 200
        _wait_for(
            lambda: core.controller.ownership()["owner_is_plugin"] is True,
            message="plugin owns control",
        )
        _wait_for(
            lambda: client.get("/plugins").json()["running"] == ["TimedHoverPlugin"],
            message="plugin running",
        )
        _wait_for(
            lambda: _byte_seen(packets(plugin_base), 3, 127, 129),
            message="plugin hover byte ~128",
        )
        assert client.post("/plugins/TimedHoverPlugin/stop").status_code == 200
        _wait_for(
            lambda: core.controller.owner_source is None,
            message="plugin released control",
        )

        # 3. Takeoff over the control WebSocket; a real client keeps pushing
        #    axes, so the lease stays alive and the drone holds hover.
        with client.websocket_connect("ws://localhost/ws") as ws:
            takeoff_base = len(fake_drone.snapshot()[0])
            ws.send_json({"type": "takeoff"})
            _wait_for(
                lambda: client.get("/status").json()["control"]["axes"]["throttle"]
                == 0.5,
                message="takeoff hover throttle",
            )
            assert _pump_until(
                ws,
                {"throttle": 0.5, "yaw": 0.0, "pitch": 0.0, "roll": 0.0},
                lambda: _byte_seen(packets(takeoff_base), 3, 127, 129),
            ), "hover throttle byte ~128 never reached"
            _wait_for(
                lambda: any(p[5] & 0x01 for p in packets(takeoff_base)),
                message="takeoff flag pulse missing",
            )
            assert all(p[0] == 0x66 and p[7] == 0x99 for p in packets())

            # 4. Switch to absolute mode at full throttle: direct byte 255.
            full_base = len(fake_drone.snapshot()[0])
            assert _pump_until(
                ws,
                {"throttle": 1.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0},
                lambda: _byte_seen(packets(full_base), 3, 255, 255),
                mode="abs",
            ), "direct throttle byte 255 never reached"

            # 5. Hold a centred hover while capturing photo + video.
            hover_base = len(fake_drone.snapshot()[0])
            assert _pump_until(
                ws,
                {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0},
                lambda: _byte_seen(packets(hover_base), 3, 127, 129),
                mode="abs",
            ), "abs hover byte ~128 never reached"
            assert client.post("/capture/photo").status_code == 200
            captures = client.get("/captures").json()["captures"]
            assert len(captures) == 1 and captures[0]["kind"] == "photo"

            # Record ~0.8 s of real 25 fps frames while holding the lease.
            started = client.post("/capture/video/start")
            assert started.status_code == 200
            _wait_for(
                lambda: client.get("/capture/status").json()["recording"] is True,
                message="recording active",
            )
            assert _pump_until(
                ws,
                {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0},
                lambda: False,
                mode="abs",
                timeout=0.8,
            ) is False  # time-based: keep pumping for the full window
            stopped = client.post("/capture/video/stop")
            assert stopped.status_code == 200
            result = stopped.json()
            assert result["status"] == "stopped"
            assert result["frames_written"] >= 10
            assert Path(settings.captures_dir, result["filename"]).exists()
            # The honest completed outcome is available via /capture/status.
            final = client.get("/capture/status").json()
            assert final["recording"] is False
            assert final["last_result"]["status"] == "completed"

            # 6. E-Stop pulses the stop flag and drops back to idle bytes.
            stop_base = len(fake_drone.snapshot()[0])
            ws.send_json({"type": "estop"})
            _wait_for(
                lambda: any(p[5] & 0x04 for p in packets(stop_base)),
                message="estop flag pulse",
            )
            assert client.get("/safety/status").json()["armed"] is False
            _wait_for(
                lambda: bool(packets()) and packets()[-1][3] == 0,
                message="throttle byte back to idle 0",
            )

            # 7. Re-arm and steer with absolute yaw to verify cyclic bytes.
            #    The default precise profile caps cyclic/yaw authority at 0.65
            #    of full travel: 128 + 0.65 * 72 = 174.8 -> centred byte 210.
            assert client.post("/safety/arm").status_code == 200
            yaw_base = len(fake_drone.snapshot()[0])
            assert _pump_until(
                ws,
                {"throttle": 0.0, "yaw": 1.0, "pitch": 0.0, "roll": 0.0},
                lambda: _byte_seen(packets(yaw_base), 4, 209, 211),
                mode="abs",
            ), "precise-profile yaw byte ~210 never reached"
            ws.send_json({"type": "land"})
            assert client.get("/safety/status").json()["armed"] is False

        # 8. Enhanced stream health and manual reset over the API.
        assert client.post("/video/enhanced/reset").status_code == 200
        status = client.get("/status").json()
        assert status["plugins"]["status"] is not None
        assert status["video"]["health"]["enhancer"]["state"] == "active"
        assert status["video"]["mjpeg_clients"] == 0

        # 9. /ws/ui stores snapshots per client and releases on disconnect.
        assert client.post("/safety/disarm").status_code == 200
        with client.websocket_connect("ws://localhost/ws/ui") as ui_ws:
            ui_ws.send_json({"client_id": "e2e-tab", "keys": ["w"], "seq": 1})
            _wait_for(
                lambda: core.ui_input.client_count() == 1,
                message="ui snapshot registered",
            )
        _wait_for(
            lambda: core.ui_input.client_count() == 0,
            message="ui snapshot released",
        )
        assert core.controller.owner_source is None

    # 10. Shutting the receiver down sends stock `Bw` before closing the socket.
    _wait_for(
        lambda: b"Bw" in fake_drone.video_commands_snapshot(),
        message="video stop command Bw",
    )
