"""Tests for the stock-app protocol discoveries (Phase 7).

Covers: 0x08 flip flag + pulse, STOP_TICKS alignment, disarmed idle snap
packet + cadence, camera-type probe, `Bw` stop on video-adapter stop and the
`Bx`/`By` command senders, and model trims.
"""

from __future__ import annotations

import socket
import threading
import time

import pytest

from kestrel_e88.control.flight_controller import FlightController
from kestrel_e88.models.e88_rc import E88RcModel
from kestrel_e88.protocol.e88_rc import (
    FLIP_TICKS,
    ONE_SHOT_TICKS,
    STOP_TICKS,
    E88RcProtocolAdapter,
)
from kestrel_e88.protocol.e88_video import (
    PROBE_H264_REPLY,
    PROBE_MJPEG_REPLY,
    E88VideoProtocolAdapter,
)


class FakeAdapter:
    def __init__(self) -> None:
        self.sent: list[bytes] = []
        self.armed: bool | None = None

    def build_control_packet(self, model) -> bytes:
        return bytes(8)

    def has_pending_pulses(self) -> bool:
        return False

    def set_armed(self, armed: bool) -> None:
        self.armed = armed

    def send_control_packet(self, packet: bytes) -> bool:
        self.sent.append(packet)
        return True

    def stop(self) -> None:
        return None


# ------------------------------------------------------------------ flip flag
def test_flip_pulse_uses_flag_0x08_for_stock_hold_window() -> None:
    adapter = E88RcProtocolAdapter(drone_ip="127.0.0.1", control_port=0)
    try:
        model = E88RcModel()
        model.flip()
        packet = adapter.build_control_packet(model)
        assert model.flip_flag is False  # consumed into the pulse
        assert packet[5] & 0x08
        # Stock app holds the flip flag for ~2 s (50 frames at 25 Hz).
        assert FLIP_TICKS == 50
        for _ in range(FLIP_TICKS - 1):
            packet = adapter.build_control_packet(model)
            assert packet[5] & 0x08
        assert adapter.build_control_packet(model)[5] & 0x08 == 0
    finally:
        adapter.stop()


def test_stop_pulse_matches_stock_twenty_tick_window() -> None:
    adapter = E88RcProtocolAdapter(drone_ip="127.0.0.1", control_port=0)
    try:
        model = E88RcModel()
        model.emergency_stop()
        assert STOP_TICKS == 20 and ONE_SHOT_TICKS == 20
        assert adapter.build_control_packet(model)[5] & 0x04
        for _ in range(STOP_TICKS - 1):
            assert adapter.build_control_packet(model)[5] & 0x04
        assert adapter.build_control_packet(model)[5] & 0x04 == 0
    finally:
        adapter.stop()


# ----------------------------------------------------------------- idle snap
def test_idle_snap_packet_golden_bytes() -> None:
    adapter = E88RcProtocolAdapter(drone_ip="127.0.0.1", control_port=0)
    try:
        adapter.set_armed(False)
        model = E88RcModel()
        packet = adapter.build_control_packet(model)
        # AA 80 80 00 80 00 CS 55 — checksum is the XOR of the middle bytes.
        assert packet == bytes((0xAA, 0x80, 0x80, 0x00, 0x80, 0x00, 0x80, 0x55))
        # Armed → regular control frame again.
        adapter.set_armed(True)
        packet = adapter.build_control_packet(model)
        assert packet[0] == 0x66 and packet[7] == 0x99
        assert packet[3] == 0  # throttle byte idle
    finally:
        adapter.stop()


def test_snap_disabled_returns_control_frames_when_disarmed() -> None:
    adapter = E88RcProtocolAdapter(drone_ip="127.0.0.1", control_port=0)
    try:
        adapter.idle_snap_enabled = False
        adapter.set_armed(False)
        model = E88RcModel()
        packet = adapter.build_control_packet(model)
        assert packet[0] == 0x66 and packet[7] == 0x99
        assert packet[3] == 0
    finally:
        adapter.stop()


def test_pending_pulse_drains_before_snap_resumes() -> None:
    adapter = E88RcProtocolAdapter(drone_ip="127.0.0.1", control_port=0)
    try:
        adapter.set_armed(True)
        model = E88RcModel()
        model.calibrate_gyro()
        adapter.build_control_packet(model)  # start the pulse
        adapter.set_armed(False)  # disarm mid-pulse
        packet = adapter.build_control_packet(model)
        # The pending pulse keeps regular frames flowing until drained.
        assert packet[0] == 0x66 and packet[5] & 0x80
        assert adapter.has_pending_pulses() is True
        for _ in range(ONE_SHOT_TICKS):
            packet = adapter.build_control_packet(model)
        assert adapter.has_pending_pulses() is False
        assert adapter.build_control_packet(model)[0] == 0xAA
    finally:
        adapter.stop()


def _controller(**kwargs) -> tuple[FlightController, E88RcModel, FakeAdapter]:
    model = E88RcModel()
    adapter = FakeAdapter()
    controller = FlightController(
        model, adapter, update_rate=100.0, log_controls=False, **kwargs
    )
    return controller, model, adapter


def test_disarmed_control_loop_snaps_at_stock_cadence(monkeypatch) -> None:
    # Same logic as the stock 750 ms cadence, scaled down so the test is fast:
    # at 100 Hz loop rate and a 0.1 s interval only every 10th tick sends.
    monkeypatch.setattr(
        "kestrel_e88.control.flight_controller.IDLE_SNAP_INTERVAL_S", 0.1
    )
    controller, _model, adapter = _controller()
    controller.start()
    try:
        time.sleep(0.35)
        # ~3 snap sends (ticks 10, 20, 30) — not ~35 full-rate frames.
        assert 2 <= len(adapter.sent) <= 5
    finally:
        controller.stop()


def test_armed_control_loop_sends_every_tick() -> None:
    controller, _model, adapter = _controller()
    controller.arm(source="test")
    controller.start()
    try:
        time.sleep(0.3)  # 100 Hz → ~30 sends
        assert len(adapter.sent) >= 15
    finally:
        controller.stop()


def test_flip_command_gates() -> None:
    controller, model, _adapter = _controller()

    # Disabled by default.
    result = controller.try_command("flip", source="ui")
    assert result.accepted is False and result.reason == "flip_disabled"

    controller.enable_flip = True
    result = controller.try_command("flip", source="ui")
    assert result.accepted is False and result.reason == "disarmed"

    controller.arm(source="ui")
    result = controller.try_command("flip", source="ui")
    assert result.accepted is True
    assert model.flip_flag is True  # consumed into the pulse by the adapter

    # Flip is a flight-affecting command: blocked by another active pilot.
    controller2, _model2, _adapter2 = _controller()
    controller2.enable_flip = True
    controller2.arm(source="ui:a")
    assert controller2.set_axes_from("ui:a", 0.3, 0.0, 0.0, 0.0) is True
    blocked = controller2.try_command("flip", source="ui:b")
    assert blocked.accepted is False and blocked.reason == "owned_by_other"
    # The pilot can flip.
    assert controller2.try_command("flip", source="ui:a").accepted is True
    # Unknown command stays unknown.
    with pytest.raises(ValueError, match="Unknown command"):
        controller.try_command("barrel_roll")


def test_flip_pulses_reach_the_wire() -> None:
    controller, _model, adapter = _controller()
    controller.enable_flip = True
    controller.arm(source="ui")
    controller.start()
    try:
        assert controller.try_command("flip", source="ui").accepted is True
        time.sleep(0.1)
        assert adapter.sent, "flip flag must reach the adapter"
    finally:
        controller.stop()


# ------------------------------------------------------------------- trims
def test_model_trims_apply_raw_byte_offsets() -> None:
    model = E88RcModel()
    model.set_trims(yaw=15, roll=-15, pitch=15)
    model.set_strategy(__import__("kestrel_e88.control.strategies", fromlist=["DirectStrategy"]).DirectStrategy())
    model.update(0.04, {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    # Direct centre 128 + trim: yaw 128+15=143, roll 128-15=113, pitch 128+15=143.
    assert model.yaw == pytest.approx(143)
    assert model.roll == pytest.approx(113)
    assert model.pitch == pytest.approx(143)
    # Throttle has no trim (stock app finetune is yaw/roll/pitch only).
    assert model.throttle == pytest.approx(164)

    # Trims clamp inside the safe stick range.
    model.set_trims(yaw=100, roll=-100, pitch=0)
    model.update(0.04, {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    assert model.yaw == pytest.approx(model.max_control_value)
    assert model.roll == pytest.approx(model.min_control_value)

    # Zero trims restore the neutral mapping.
    model.set_trims(0, 0, 0)
    model.update(0.04, {"throttle": 0.0, "yaw": 0.0, "pitch": 0.0, "roll": 0.0})
    assert model.yaw == 128 and model.roll == 128 and model.pitch == 128


# ------------------------------------------------------------- video commands
class _DroneResponder:
    """Binds a UDP socket, records datagrams and optionally answers `Bv`."""

    def __init__(self, reply: bytes | None) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.05)
        self.reply = reply
        self.received: list[bytes] = []
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.thread.join(timeout=1.0)
        self.sock.close()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                data, addr = self.sock.recvfrom(2048)
            except OSError:
                continue
            self.received.append(data)
            if self.reply is not None and data.startswith(b"Bv"):
                self.sock.sendto(self.reply, addr)


def _make_adapter(drone_port: int) -> E88VideoProtocolAdapter:
    return E88VideoProtocolAdapter(drone_ip="127.0.0.1", control_port=0, video_port=drone_port)


@pytest.mark.parametrize(
    ("reply", "expected"),
    [(PROBE_MJPEG_REPLY, 1), (PROBE_H264_REPLY, 2)],
)
def test_camera_probe_detects_variant(reply: bytes, expected: int) -> None:
    responder = _DroneResponder(reply)
    responder.start()
    adapter = _make_adapter(responder.sock.getsockname()[1])
    try:
        adapter.start()
        deadline = time.monotonic() + 2.0
        while adapter.camera_type != expected and time.monotonic() < deadline:
            time.sleep(0.02)
        assert adapter.camera_type == expected
        assert adapter.probe_reply == reply
    finally:
        adapter.stop()
        responder.stop()


def test_camera_probe_absent_yields_unknown_and_frames_still_flow() -> None:
    import cv2
    import numpy as np

    image = np.zeros((48, 64, 3), dtype=np.uint8)
    image[:, :] = (40, 120, 220)
    ok, encoded = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
    assert ok
    jpeg = encoded.tobytes()

    responder = _DroneResponder(None)
    responder.start()
    adapter = _make_adapter(responder.sock.getsockname()[1])
    try:
        adapter.start()
        # start() returns after the short probe timeout without a reply.
        assert adapter.camera_type == 0
        assert adapter.probe_reply is None
        assert adapter._sock is not None
        responder.sock.sendto(jpeg, adapter._sock.getsockname())
        frame = adapter.get_frame(timeout=2.0)
        assert frame is not None and frame.data == jpeg
        assert adapter.camera_type == 0
    finally:
        adapter.stop()
        responder.stop()


def test_stop_sends_bw_and_command_senders_work() -> None:
    responder = _DroneResponder(None)
    responder.start()
    adapter = _make_adapter(responder.sock.getsockname()[1])
    adapter.start()
    time.sleep(0.05)
    assert adapter.send_video_command(b"Bx") is True
    assert adapter.send_video_command(b"By") is True
    assert adapter.send_video_command(b"ZZ") is False
    adapter.stop()
    responder.stop()
    time.sleep(0.1)
    names = [bytes(r) for r in responder.received]
    assert b"Bv" in names  # start command
    assert b"Bx" in names and b"By" in names  # rotate + switch
    assert names[-1] == b"Bw"  # stock stop command on shutdown
