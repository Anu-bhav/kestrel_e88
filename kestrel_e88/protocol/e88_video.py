"""UDP JPEG video for E88 WiFi_CAM drones."""

from __future__ import annotations

import contextlib
import logging
import queue
import socket
import threading
import time
from collections.abc import Callable
from typing import Final

import simplejpeg

from kestrel_e88.models.video_frame import VideoFrame

logger = logging.getLogger(__name__)

JPEG_SOI: Final = b"\xff\xd8"
JPEG_EOI: Final = b"\xff\xd9"
TZH_MAGIC: Final = b"TZH\x00"
HEADER_LEN: Final = 8
# Stock app 2-byte video-port command family (libCamera.so globals at
# 0x171450): start, stop (sent on disconnect), image rotate, camera switch.
START_COMMAND: Final = b"Bv"
STOP_COMMAND: Final = b"Bw"
ROTATE_COMMAND: Final = b"Bx"
SWITCH_COMMAND: Final = b"By"
# Camera-type probe reply after `Bv`: `55 00 0X 00 00 00 0X 99`
# (01 = MJPEG / 8-byte control frames, 02 = H264 / 20-byte frames).
PROBE_MJPEG_REPLY: Final = bytes((0x55, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x99))
PROBE_H264_REPLY: Final = bytes((0x55, 0x00, 0x02, 0x00, 0x00, 0x00, 0x02, 0x99))
PROBE_TIMEOUT_S: Final = 0.2

_CAMERA_TYPE_NAMES: Final = ("unknown", "mjpeg-8byte", "h264-20byte")


def camera_type_name(camera_type: int) -> str:
    """Human-readable stock cameraType name (0 = unknown/unprobed)."""
    if 0 <= camera_type < len(_CAMERA_TYPE_NAMES):
        return _CAMERA_TYPE_NAMES[camera_type]
    return "unknown"


def is_valid_jpeg(data: bytes) -> bool:
    """Strictly validate a JPEG frame using libjpeg-turbo."""
    if len(data) <= 4 or data[:2] != JPEG_SOI or data[-2:] != JPEG_EOI:
        return False
    try:
        simplejpeg.decode_jpeg(data, colorspace="RGB")
    except Exception:
        return False
    return True


class E88VideoProtocolAdapter:
    """UDP MJPEG receiver for the E88 WiFi_CAM drone (only one `Bv` consumer)."""

    _active_lock = threading.Lock()
    _active_instance: E88VideoProtocolAdapter | None = None

    @classmethod
    def active_instance(cls) -> E88VideoProtocolAdapter | None:
        with cls._active_lock:
            instance = cls._active_instance
        if instance is not None and instance.is_running():
            return instance
        return None

    def __init__(self, drone_ip: str, control_port: int, video_port: int) -> None:
        self.drone_ip = drone_ip
        self.control_port = control_port
        self.video_port = video_port
        self.rc_adapter = None
        self._running = False
        self._sock: socket.socket | None = None
        self._rx_thread: threading.Thread | None = None
        self._keepalive_thread: threading.Thread | None = None
        self._keepalive_stop = threading.Event()
        self._frame_q: queue.Queue[VideoFrame] = queue.Queue(maxsize=2)
        self._buffer = bytearray()
        self._current_seq: int | None = None
        self._frame_id = 0
        self._frames_ok = 0
        self._frames_dropped = 0
        self._stats_started = time.monotonic()
        self._total_frames_ok = 0
        self._total_frames_dropped = 0
        self._last_frame_ts = 0.0
        self._last_stats_fps = 0.0
        self._last_stats_drop_pct = 0.0
        # Stock-app camera-type probe result: 0 unknown, 1 MJPEG (our
        # variant), 2 H264/H265 (20-byte control frame family).
        self.camera_type = 0
        self.probe_reply: bytes | None = None
        self.camera_type_callback: Callable[[int], None] | None = None

    def set_rc_adapter(self, rc_adapter) -> None:
        self.rc_adapter = rc_adapter

    def send_start_command(self) -> None:
        if self._sock is None:
            return
        with contextlib.suppress(OSError):
            self._sock.sendto(START_COMMAND, (self.drone_ip, self.video_port))

    def send_video_command(self, command: bytes) -> bool:
        """Send a stock-app 2-byte video-port command (`Bw`/`Bx`/`By`)."""
        if self._sock is None or command not in (
            STOP_COMMAND,
            ROTATE_COMMAND,
            SWITCH_COMMAND,
        ):
            return False
        try:
            self._sock.sendto(command, (self.drone_ip, self.video_port))
        except OSError:
            return False
        logger.info("[e88-video] video command %s sent", command.decode("ascii"))
        return True

    def _classify_probe_reply(self, payload: bytes) -> int:
        if payload == PROBE_MJPEG_REPLY:
            return 1
        if payload == PROBE_H264_REPLY:
            return 2
        return 0

    def _probe_camera_type(self) -> None:
        """One-shot camera-type probe: the drone answers `Bv` with an 8-byte
        `55 00 0X 00 00 00 0X 99` frame before the MJPEG stream begins. Any
        other first datagram is treated as regular frame data."""
        sock = self._sock
        if sock is None:
            return
        sock.settimeout(PROBE_TIMEOUT_S)
        try:
            # Read the full datagram: a non-probe first datagram is usually a
            # video fragment and must reach the reassembler untruncated.
            payload, _addr = sock.recvfrom(65535)
        except (TimeoutError, OSError):
            return
        finally:
            sock.settimeout(0.5)
        camera_type = self._classify_probe_reply(payload)
        if camera_type:
            self.probe_reply = bytes(payload)
            self.camera_type = camera_type
            logger.info(
                "[e88-video] camera probe reply %s -> cameraType %d (%s)",
                self.probe_reply.hex(" "),
                camera_type,
                "MJPEG/8-byte" if camera_type == 1 else "H264/20-byte",
            )
            callback = self.camera_type_callback
            if callback is not None:
                with contextlib.suppress(Exception):
                    callback(camera_type)
        else:
            # Not a probe reply: hand it to the frame reassembler instead.
            frame = self.handle_payload(payload)
            if frame is not None:
                with contextlib.suppress(queue.Full):
                    self._frame_q.put(frame, timeout=0.1)

    def create_receiver_socket(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        with contextlib.suppress(OSError):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
        sock.bind(("", 0))
        sock.settimeout(0.5)
        return sock

    def handle_payload(self, payload: bytes) -> VideoFrame | None:
        if not payload:
            return None

        if len(payload) > HEADER_LEN and payload[4:8] == TZH_MAGIC:
            seq = payload[0]
            if seq != self._current_seq:
                self._buffer = bytearray()
                self._current_seq = seq
            data = payload[HEADER_LEN:]
        else:
            data = payload

        self._buffer.extend(data)
        start = self._buffer.find(JPEG_SOI)
        if start == -1:
            if len(self._buffer) > 1024 * 1024:
                self._buffer.clear()
            return None
        if start > 0:
            del self._buffer[:start]
        end = self._buffer.find(JPEG_EOI, 2)
        if end == -1:
            if len(self._buffer) > 1024 * 1024:
                self._buffer.clear()
            return None

        frame_data = bytes(self._buffer[: end + 2])
        del self._buffer[: end + 2]
        if not is_valid_jpeg(frame_data):
            self._frames_dropped += 1
            self._total_frames_dropped += 1
            self._maybe_log_stats()
            return None

        self._frames_ok += 1
        self._total_frames_ok += 1
        self._last_frame_ts = time.monotonic()
        self._frame_id = (self._frame_id + 1) & 0xFFFF
        self._maybe_log_stats()
        return VideoFrame(self._frame_id, frame_data, format="jpeg")

    def _maybe_log_stats(self) -> None:
        now = time.monotonic()
        elapsed = now - self._stats_started
        if elapsed < 10.0:
            return
        total = self._frames_ok + self._frames_dropped
        drop_pct = 100.0 * self._frames_dropped / total if total else 0.0
        fps = self._frames_ok / elapsed
        self._last_stats_fps = fps
        self._last_stats_drop_pct = drop_pct
        logger.info(
            "[e88-video] %.1f fps, %d dropped/%.1fs (%.1f%% corrupt)",
            fps,
            self._frames_dropped,
            elapsed,
            drop_pct,
        )
        self._frames_ok = 0
        self._frames_dropped = 0
        self._stats_started = now

    def get_stats(self) -> dict[str, object]:
        now = time.monotonic()
        window = now - self._stats_started
        window_total = self._frames_ok + self._frames_dropped
        if window >= 0.5:
            fps = self._frames_ok / window
            drop_pct = 100.0 * self._frames_dropped / window_total if window_total else 0.0
        else:
            fps = self._last_stats_fps
            drop_pct = self._last_stats_drop_pct
        return {
            "running": self.is_running(),
            "drone_ip": self.drone_ip,
            "video_port": self.video_port,
            "fps": round(fps, 1),
            "frames_ok_total": self._total_frames_ok,
            "frames_dropped_total": self._total_frames_dropped,
            "drop_pct_recent": round(drop_pct, 1),
            "last_frame_age_s": round(now - self._last_frame_ts, 2) if self._last_frame_ts else None,
            "camera_type": self.camera_type,
            "camera_type_name": camera_type_name(self.camera_type),
            "probe_reply": self.probe_reply.hex(" ") if self.probe_reply else None,
        }

    def start(self) -> None:
        if self._rx_thread and self._rx_thread.is_alive():
            return
        with E88VideoProtocolAdapter._active_lock:
            active = E88VideoProtocolAdapter._active_instance
            if active is not None and active is not self and active.is_running():
                raise RuntimeError(
                    "another E88 video receiver is already active; "
                    "only one UDP 'Bv' consumer is allowed"
                )
            E88VideoProtocolAdapter._active_instance = self
        try:
            self._running = True
            self._buffer = bytearray()
            self._current_seq = None
            self._stats_started = time.monotonic()
            self._frames_ok = 0
            self._frames_dropped = 0
            self._frame_q = queue.Queue(maxsize=2)
            self._sock = self.create_receiver_socket()
            self.send_start_command()
            self._probe_camera_type()
            self._keepalive_stop.clear()
            self._keepalive_thread = threading.Thread(
                target=self._keepalive_loop, name="E88VideoKeepalive", daemon=True
            )
            self._keepalive_thread.start()
            self._rx_thread = threading.Thread(
                target=self._rx_loop, name="E88VideoRx", daemon=True
            )
            self._rx_thread.start()
        except Exception:
            self._running = False
            self._release_active_slot()
            raise
        logger.info("[e88-video] streaming from %s:%s", self.drone_ip, self.video_port)

    def _release_active_slot(self) -> None:
        with E88VideoProtocolAdapter._active_lock:
            if E88VideoProtocolAdapter._active_instance is self:
                E88VideoProtocolAdapter._active_instance = None

    def _keepalive_loop(self) -> None:
        while not self._keepalive_stop.is_set():
            self.send_start_command()
            self._keepalive_stop.wait(1.0)

    def _rx_loop(self) -> None:
        sock = self._sock
        if sock is None:
            return
        while self._running:
            try:
                packet, _addr = sock.recvfrom(65535)
            except TimeoutError:
                continue
            except OSError:
                if not self._running:
                    break
                time.sleep(0.05)
                continue
            frame = self.handle_payload(packet)
            if frame is None:
                continue
            try:
                self._frame_q.put(frame, timeout=0.1)
            except queue.Full:
                try:
                    self._frame_q.get_nowait()
                    self._frame_q.put(frame, timeout=0.1)
                except (queue.Empty, queue.Full):
                    pass

    def stop(self) -> None:
        self._running = False
        self._keepalive_stop.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            # Stock app sends the `Bw` stop command before closing the video
            # socket (libCamera.so disconnect/shutdown path).
            with contextlib.suppress(OSError):
                sock.sendto(STOP_COMMAND, (self.drone_ip, self.video_port))
            with contextlib.suppress(OSError):
                sock.close()
        if self._rx_thread and self._rx_thread.is_alive():
            self._rx_thread.join(timeout=2.0)
        if self._keepalive_thread and self._keepalive_thread.is_alive():
            self._keepalive_thread.join(timeout=1.0)
        self._release_active_slot()

    def is_running(self) -> bool:
        return bool(self._running and self._rx_thread and self._rx_thread.is_alive())

    def get_frame(self, timeout: float = 1.0) -> VideoFrame | None:
        try:
            return self._frame_q.get(timeout=timeout)
        except queue.Empty:
            return None
