"""Legacy WiFi_CAM 8-byte UDP control protocol for the E88."""

from __future__ import annotations

import contextlib
import logging
import socket
from typing import Final

logger = logging.getLogger(__name__)

DEFAULT_DRONE_IP: Final = "192.168.4.153"
DEFAULT_PORT: Final = 8090
ONE_SHOT_TICKS: Final = 20
STOP_TICKS: Final = 50


class LegacyRcProtocolAdapter:
    """Encodes the 8-byte `66 ROLL PITCH THROTTLE YAW FLAGS CHECKSUM 99` packet."""

    def __init__(self, drone_ip: str = DEFAULT_DRONE_IP, control_port: int = DEFAULT_PORT) -> None:
        self.drone_ip = drone_ip
        self.control_port = control_port
        self.control_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.debug_packets = False
        self._pkt_counter = 0
        self._pulse = {"takeoff": 0, "land": 0, "stop": 0, "calibrate": 0}
        self._last_flags = 0

    def stop(self) -> None:
        with contextlib.suppress(OSError):
            self.control_sock.close()

    @staticmethod
    def _sanitize(value: int) -> int:
        value &= 0xFF
        if value in (0x66, 0x99):
            value = (value + 1) & 0xFF
        return value

    @classmethod
    def _packet(cls, roll: int, pitch: int, throttle: int, yaw: int, flags: int) -> bytes:
        roll = cls._sanitize(roll)
        pitch = cls._sanitize(pitch)
        throttle = cls._sanitize(throttle)
        yaw = cls._sanitize(yaw)
        flags &= 0xFF
        checksum = cls._sanitize(roll ^ pitch ^ throttle ^ yaw ^ flags)
        return bytes((0x66, roll, pitch, throttle, yaw, flags, checksum, 0x99))

    @staticmethod
    def _center_axis(raw: float) -> int:
        norm = max(-1.0, min(1.0, (float(raw) - 128.0) / 72.0))
        return round((norm + 1.0) * 127.5)

    @staticmethod
    def _throttle(raw: float) -> int:
        norm = max(0.0, min(1.0, (float(raw) - 128.0) / 72.0))
        return round(norm * 255.0)

    def build_control_packet(self, model) -> bytes:
        for key, attr in (
            ("takeoff", "takeoff_flag"),
            ("land", "land_flag"),
            ("stop", "stop_flag"),
            ("calibrate", "calibration_flag"),
        ):
            if getattr(model, attr, False):
                ticks = STOP_TICKS if key == "stop" else ONE_SHOT_TICKS
                self._pulse[key] = ticks
                setattr(model, attr, False)
                logger.info("[legacy-rc] %s pulse started (%d ticks)", key, ticks)

        flags = 0
        for key, bit in (
            ("takeoff", 0x01),
            ("land", 0x02),
            ("stop", 0x04),
            ("calibrate", 0x80),
        ):
            if self._pulse[key] > 0:
                flags |= bit
                self._pulse[key] -= 1
        if getattr(model, "headless_flag", False):
            flags |= 0x10

        packet = self._packet(
            roll=self._center_axis(model.roll),
            pitch=self._center_axis(model.pitch),
            throttle=self._throttle(model.throttle),
            yaw=self._center_axis(model.yaw),
            flags=flags,
        )
        if flags != self._last_flags:
            logger.info("[legacy-rc] flags %02x -> %02x packet=%s", self._last_flags, flags, packet.hex(" "))
            self._last_flags = flags
        return packet

    def send_control_packet(self, packet: bytes) -> None:
        try:
            self.control_sock.sendto(packet, (self.drone_ip, self.control_port))
        except OSError:
            return
        if self.debug_packets:
            self._pkt_counter += 1
            logger.debug("[legacy-rc] #%05d %s", self._pkt_counter, packet.hex(" "))

    def toggle_debug(self) -> bool:
        self.debug_packets = not self.debug_packets
        logger.info("[legacy-rc] debug %s", "ON" if self.debug_packets else "OFF")
        return self.debug_packets
