"""E88 WiFi_CAM 8-byte UDP control protocol."""

from __future__ import annotations

import contextlib
import logging
import socket
import time
from typing import Final

logger = logging.getLogger(__name__)

DEFAULT_DRONE_IP: Final = "192.168.4.153"
DEFAULT_PORT: Final = 8090
ONE_SHOT_TICKS: Final = 20
# Stock app clears the emergency-stop pulse after ~21 frames (type 0/1).
STOP_TICKS: Final = 20
# Stock app holds the 0x08 flip/roll stunt for ~2 s around a full-stick
# deflection (ResetRunnable window in PlayActivity).
FLIP_TICKS: Final = 50


class E88RcProtocolAdapter:
    """Encodes the 8-byte `66 ROLL PITCH THROTTLE YAW FLAGS CHECKSUM 99` packet."""

    def __init__(
        self,
        drone_ip: str = DEFAULT_DRONE_IP,
        control_port: int = DEFAULT_PORT,
        *,
        debug_packets: bool = False,
    ) -> None:
        self.drone_ip = drone_ip
        self.control_port = control_port
        self.control_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.debug_packets = debug_packets
        self._pkt_counter = 0
        self._pulse = {"takeoff": 0, "land": 0, "stop": 0, "calibrate": 0, "flip": 0}
        # Armed state mirror (updated by the controller). When False — and
        # idle snapping is enabled — build_control_packet emits the stock
        # `AA … 55` idle packet instead of a `0x66` control frame.
        self.armed = False
        self.idle_snap_enabled = True
        self._last_flags = 0
        self._packets_sent = 0
        self._send_errors = 0
        self._last_send_ts = 0.0
        self._last_error: str | None = None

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

    def set_armed(self, armed: bool) -> None:
        """Mirror the controller's armed state (drives idle-snap packets)."""
        self.armed = bool(armed)

    def has_pending_pulses(self) -> bool:
        """True while a one-shot flag pulse still needs 25 Hz sends."""
        return any(count > 0 for count in self._pulse.values())

    def build_idle_snap_packet(self) -> bytes:
        """Stock-app idle ("snap") packet: `AA 80 80 00 80 00 CS 55`.

        Sent by the original app when the drone is unlocked/idle (~750 ms
        cadence) instead of `0x66` control frames.
        """
        body = (0x80, 0x80, 0x00, 0x80, 0x00)
        checksum = self._sanitize(body[0] ^ body[1] ^ body[2] ^ body[3] ^ body[4])
        return bytes((0xAA, *body, checksum, 0x55))

    def build_control_packet(self, model) -> bytes:
        for key, attr in (
            ("takeoff", "takeoff_flag"),
            ("land", "land_flag"),
            ("stop", "stop_flag"),
            ("calibrate", "calibration_flag"),
            ("flip", "flip_flag"),
        ):
            if getattr(model, attr, False):
                ticks = (
                    FLIP_TICKS
                    if key == "flip"
                    else (STOP_TICKS if key == "stop" else ONE_SHOT_TICKS)
                )
                self._pulse[key] = ticks
                setattr(model, attr, False)
                logger.info("[e88-rc] %s pulse started (%d ticks)", key, ticks)

        # While disarmed, emit the stock idle snap packet — unless a one-shot
        # pulse still needs to drain (e.g. a stop/calibrate pulse fired
        # around the disarm transition).
        if (
            not self.armed
            and self.idle_snap_enabled
            and not any(self._pulse[key] > 0 for key in self._pulse)
        ):
            return self.build_idle_snap_packet()

        flags = 0
        for key, bit in (
            ("takeoff", 0x01),
            ("land", 0x02),
            ("stop", 0x04),
            ("flip", 0x08),
            ("calibrate", 0x80),
        ):
            if self._pulse[key] > 0:
                flags |= bit
                self._pulse[key] -= 1
        if getattr(model, "headless_flag", False):
            flags |= 0x10

        # Stock finetune offsets are added at encode time; model axes remain
        # pure pilot input so ramping strategies cannot accumulate the trim.
        packet = self._packet(
            roll=self._center_axis(model.roll + getattr(model, "trim_roll", 0.0)),
            pitch=self._center_axis(model.pitch + getattr(model, "trim_pitch", 0.0)),
            throttle=self._throttle(model.throttle),
            yaw=self._center_axis(model.yaw + getattr(model, "trim_yaw", 0.0)),
            flags=flags,
        )
        if flags != self._last_flags:
            logger.info("[e88-rc] flags %02x -> %02x packet=%s", self._last_flags, flags, packet.hex(" "))
            self._last_flags = flags
        return packet

    def send_control_packet(self, packet: bytes) -> bool:
        try:
            self.control_sock.sendto(packet, (self.drone_ip, self.control_port))
        except OSError as exc:
            self._send_errors += 1
            self._last_error = str(exc)
            return False
        self._packets_sent += 1
        self._last_send_ts = time.monotonic()
        if self.debug_packets:
            self._pkt_counter += 1
            logger.debug("[e88-rc] #%05d %s", self._pkt_counter, packet.hex(" "))
        return True

    def get_stats(self) -> dict[str, object]:
        now = time.monotonic()
        return {
            "packets_sent": self._packets_sent,
            "send_errors": self._send_errors,
            "last_error": self._last_error,
            "last_send_age_s": (
                round(now - self._last_send_ts, 2) if self._last_send_ts > 0 else None
            ),
            "debug_packets": self.debug_packets,
        }

    def toggle_debug(self) -> bool:
        self.debug_packets = not self.debug_packets
        logger.info("[e88-rc] debug %s", "ON" if self.debug_packets else "OFF")
        return self.debug_packets
