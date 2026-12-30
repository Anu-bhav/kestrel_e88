from __future__ import annotations

from kestrel_e88.models.e88_rc import E88RcModel
from kestrel_e88.protocol.e88_rc import E88RcProtocolAdapter


def test_neutral_packet() -> None:
    model = E88RcModel()
    adapter = E88RcProtocolAdapter("127.0.0.1", 9)
    adapter.set_armed(True)  # armed control frames (disarmed → idle snap)
    try:
        packet = adapter.build_control_packet(model)
        assert packet == bytes.fromhex("6680800080008099")
    finally:
        adapter.stop()


def test_axis_and_throttle_mapping() -> None:
    model = E88RcModel()
    adapter = E88RcProtocolAdapter("127.0.0.1", 9)
    adapter.set_armed(True)  # armed control frames (disarmed → idle snap)
    try:
        model.roll = 200
        model.pitch = 50
        model.yaw = 164
        model.throttle = 164
        packet = adapter.build_control_packet(model)
        assert packet[1] == 255
        assert packet[2] == 0
        assert packet[3] == 128
        assert packet[4] == 191
    finally:
        adapter.stop()


def test_takeoff_pulse_duration() -> None:
    model = E88RcModel()
    adapter = E88RcProtocolAdapter("127.0.0.1", 9)
    adapter.set_armed(True)  # armed control frames (disarmed → idle snap)
    try:
        model.takeoff()
        flags = [adapter.build_control_packet(model)[5] for _ in range(25)]
        assert flags[:20] == [0x01] * 20
        assert flags[20:] == [0x00] * 5
    finally:
        adapter.stop()


def test_headless_flag_toggles() -> None:
    model = E88RcModel()
    adapter = E88RcProtocolAdapter("127.0.0.1", 9)
    adapter.set_armed(True)  # armed control frames (disarmed → idle snap)
    try:
        model.toggle_headless()
        assert adapter.build_control_packet(model)[5] == 0x10
        model.toggle_headless()
        assert adapter.build_control_packet(model)[5] == 0x00
    finally:
        adapter.stop()


def test_sanitizer_avoids_framing_bytes() -> None:
    model = E88RcModel()
    adapter = E88RcProtocolAdapter("127.0.0.1", 9)
    adapter.set_armed(True)  # armed control frames (disarmed → idle snap)
    try:
        model.roll = 113.6
        packet = adapter.build_control_packet(model)
        assert packet[1] not in (0x66, 0x99)
        assert packet[0] == 0x66 and packet[7] == 0x99
    finally:
        adapter.stop()
