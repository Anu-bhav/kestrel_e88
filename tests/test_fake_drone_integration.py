"""End-to-end localhost test with the realistic fake E88 video sender.

The fake drone lives in ``scratch/fake_e88_drone.py`` (testing scripts stay in
``scratch/``). It binds a localhost UDP port, answers ``Bv`` and streams
TZH-framed 640x480 JPEGs at a realistic 25 fps. This test exercises the real
receiver, frame pump, raw hub and enhanced display chain end to end.
"""

from __future__ import annotations

import asyncio
import select
import socket
import subprocess
import sys
import time
from pathlib import Path

import cv2
import simplejpeg

from kestrel_e88.config import Settings
from kestrel_e88.runtime import build_core

REPO_ROOT = Path(__file__).resolve().parents[1]
FAKE_DRONE = REPO_ROOT / "scratch" / "fake_e88_drone.py"
FAKE_FRAME = REPO_ROOT / "scratch" / "fake_frame.jpg"


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _expected_fake_jpeg() -> bytes:
    image = cv2.imread(str(FAKE_FRAME))
    assert image is not None, FAKE_FRAME
    assert image.shape[:2] == (480, 640)
    ok, buffer = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 60])
    assert ok
    return buffer.tobytes()


def _start_fake_drone(port: int) -> subprocess.Popen[str]:
    process = subprocess.Popen(
        [sys.executable, str(FAKE_DRONE), "--video-port", str(port), "--fps", "25"],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert process.stdout is not None
    ready, _, _ = select.select([process.stdout], [], [], 10.0)
    if not ready:
        process.kill()
        raise AssertionError("fake drone did not start in time")
    line = process.stdout.readline()
    if "fake drone:" not in line:
        output = line + process.stdout.read()
        process.kill()
        raise AssertionError(f"fake drone failed to start: {output}")
    return process


def test_fake_drone_end_to_end_raw_and_enhanced_streams(tmp_path: Path) -> None:
    port = _free_udp_port()
    expected = _expected_fake_jpeg()
    process = _start_fake_drone(port)

    async def scenario() -> None:
        settings = Settings(
            drone_ip="127.0.0.1",
            control_port=_free_udp_port(),
            video_port=port,
            control_rate=25.0,
            captures_dir=tmp_path / "captures",
            diagnostics_dir=tmp_path / "diagnostics",
            diagnostics_enabled=False,
            input_config_path=tmp_path / "input.json",
        )
        core = build_core(settings)
        raw_queue = None
        enhanced_queue = None
        try:
            core.start()
            raw_queue = core.frame_hub.register()
            enhanced_queue = core.enhanced_hub.register()

            raw_frame = await asyncio.wait_for(raw_queue.get(), timeout=8.0)
            assert isinstance(raw_frame, bytes)
            # Raw /mjpeg frames are forwarded untouched: byte-identical to the
            # JPEG the fake drone encoded, at the real 640x480 frame size.
            assert raw_frame == expected
            decoded_raw = simplejpeg.decode_jpeg(raw_frame, colorspace="BGR")
            assert decoded_raw.shape == (480, 640, 3)

            enhanced_frame = await asyncio.wait_for(enhanced_queue.get(), timeout=8.0)
            assert isinstance(enhanced_frame, bytes)
            assert enhanced_frame != raw_frame
            assert enhanced_frame[:2] == b"\xff\xd8"
            assert enhanced_frame[-2:] == b"\xff\xd9"
            decoded_enhanced = simplejpeg.decode_jpeg(enhanced_frame, colorspace="BGR")
            assert decoded_enhanced.shape == (480, 640, 3)

            stats = core.pipeline.enhancement_stats()
            assert core.pipeline.display_mode == "enhanced"
            assert stats["active"] is True
            assert stats["fallback"] is False
            assert stats["clients"] == 1
            assert stats["processed_total"] >= 1
            assert stats["stages_ms"]["total"] > 0.0  # type: ignore[index]
            assert stats["stages_ms"]["decode"] > 0.0  # type: ignore[index]

            # Raw frames stay byte-identical while the enhanced stream runs.
            deadline = time.monotonic() + 5.0
            latest_raw = None
            while time.monotonic() < deadline:
                latest_raw = await asyncio.wait_for(raw_queue.get(), timeout=2.0)
                if latest_raw is not None:
                    break
            assert latest_raw == expected

            assert core.preflight()["checks"]["video_live"] is True
            assert core.preflight()["checks"]["receiver_running"] is True
        finally:
            if raw_queue is not None:
                core.frame_hub.unregister(raw_queue)
            if enhanced_queue is not None:
                core.enhanced_hub.unregister(enhanced_queue)
            core.stop()

    try:
        asyncio.run(scenario())
    finally:
        process.terminate()
        try:
            process.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3.0)
        if process.stdout is not None:
            process.stdout.close()
