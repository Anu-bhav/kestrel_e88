from __future__ import annotations

import cv2
import numpy as np
import pytest

from kestrel_e88.protocol.legacy_video import LegacyJpegVideoProtocolAdapter


def _jpeg_bytes() -> bytes:
    ok, buf = cv2.imencode(".jpg", np.full((32, 48, 3), 180, dtype=np.uint8))
    assert ok
    return buf.tobytes()


def _feed_frame(adapter: LegacyJpegVideoProtocolAdapter, seq: int, data: bytes, chunk_size: int = 64):
    chunks = [data[i : i + chunk_size] for i in range(0, len(data), chunk_size)]
    frame = None
    for index, chunk in enumerate(chunks):
        header = bytes([seq & 0xFF, 1 if index == len(chunks) - 1 else 0, index, 2]) + b"TZH\x00"
        frame = adapter.handle_payload(header + chunk)
    return frame


def test_reassembles_complete_frame() -> None:
    jpeg = _jpeg_bytes()
    adapter = LegacyJpegVideoProtocolAdapter("127.0.0.1", 9, 9)
    frame = _feed_frame(adapter, 7, jpeg)
    assert frame is not None
    assert frame.data == jpeg
    assert frame.format == "jpeg"


def test_resync_after_partial_frame() -> None:
    jpeg = _jpeg_bytes()
    adapter = LegacyJpegVideoProtocolAdapter("127.0.0.1", 9, 9)
    assert _feed_frame(adapter, 8, jpeg[: len(jpeg) // 2]) is None
    frame = _feed_frame(adapter, 9, jpeg)
    assert frame is not None
    assert frame.data == jpeg


def test_corrupt_frame_is_dropped() -> None:
    jpeg = _jpeg_bytes()
    adapter = LegacyJpegVideoProtocolAdapter("127.0.0.1", 9, 9)
    corrupt = jpeg[:100] + b"\x00" * 200 + jpeg[300:]
    assert _feed_frame(adapter, 10, corrupt) is None
    assert adapter._frames_dropped == 1


def test_only_one_receiver_is_allowed() -> None:
    first = LegacyJpegVideoProtocolAdapter("127.0.0.1", 9, 9)
    second = LegacyJpegVideoProtocolAdapter("127.0.0.1", 9, 9)
    first.start()
    try:
        with pytest.raises(RuntimeError, match="Bv"):
            second.start()
    finally:
        first.stop()
    assert LegacyJpegVideoProtocolAdapter.active_instance() is None
