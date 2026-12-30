from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
import pytest

import kestrel_e88.services.capture as capture_module
from kestrel_e88.services.capture import CaptureService, _measured_fps, _sample_fps


def _jpeg(width: int = 160, height: int = 120, color: tuple[int, int, int] = (40, 120, 200)) -> bytes:
    image = np.zeros((height, width, 3), dtype=np.uint8)
    image[:, :] = color
    image[height // 4 : height // 2, width // 4 : width // 2] = (250, 250, 250)
    ok, encoded = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    assert ok
    return encoded.tobytes()


def test_measured_fps_falls_back_and_clamps() -> None:
    assert _measured_fps([]) == 25.0
    assert _measured_fps([1.0]) == 25.0
    assert _measured_fps([1.0, 1.0]) == 25.0
    assert _measured_fps([0.0, 0.1]) == pytest.approx(10.0)
    assert _measured_fps([0.0, 0.01]) == 60.0
    assert _measured_fps([0.0, 10.0]) == 1.0


def test_photos_are_unique_atomic_and_collision_safe(tmp_path: Path) -> None:
    service = CaptureService(tmp_path / "captures")
    payload = b"\xff\xd8photo-bytes\xff\xd9"

    def save(index: int) -> str:
        return service.save_photo(payload + bytes([index]))

    with ThreadPoolExecutor(max_workers=6) as pool:
        names = list(pool.map(save, range(12)))
    assert len(set(names)) == 12
    directory = tmp_path / "captures"
    for name in names:
        assert name.startswith("photo_")
        assert name.endswith(".jpg")
        assert (directory / name).read_bytes().startswith(b"\xff\xd8photo-bytes")
    # No temp files left behind.
    assert [p.name for p in directory.iterdir() if p.name.startswith(".")] == []


def test_recorder_measures_fps_and_writes_playable_avi(tmp_path: Path) -> None:
    service = CaptureService(tmp_path / "captures")
    frame = _jpeg()
    filename = service.start_recording()
    assert filename.startswith("video_") and filename.endswith(".avi")
    assert service.is_recording() is True
    with pytest.raises(RuntimeError, match="already recording"):
        service.start_recording()

    interval = 1.0 / 25.0
    start = time.monotonic()
    for index in range(12):
        service.feed(frame)
        time.sleep(max(0.0, start + (index + 1) * interval - time.monotonic()))
    info = service.recording_info()
    assert info is not None
    assert info["filename"] == filename
    result = service.stop_recording()
    assert result is not None
    assert result.status == "completed"
    assert result.filename == filename
    assert result.path is not None and result.path.name == filename
    assert result.frames_written == 12
    assert result.fps_measured is True
    assert 15.0 <= result.fps <= 40.0
    assert result.size_bytes > 0
    assert result.error is None
    assert service.is_recording() is False
    assert service.stop_recording() is None
    status = service.recording_status()
    assert status["recording"] is False
    assert status["info"] is None
    assert status["last_result"] == result.as_dict()

    output = result.path
    assert output is not None
    assert output.is_file() and output.stat().st_size > 0
    capture = cv2.VideoCapture(str(output))
    try:
        assert capture.isOpened()
        fps = capture.get(cv2.CAP_PROP_FPS)
        frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        assert 15.0 <= fps <= 40.0
        assert frames >= 8
        ok, decoded = capture.read()
        assert ok
        assert decoded.shape[:2] == (120, 160)
    finally:
        capture.release()


def test_feed_drops_oldest_without_blocking_frame_pump(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    service = CaptureService(tmp_path / "captures")
    monkeypatch.setattr(capture_module, "_QUEUE_SIZE", 3)
    monkeypatch.setattr(service, "_record_worker", lambda session: release.wait(2.0))
    service.start_recording()
    try:
        started = time.monotonic()
        for index in range(10):
            service.feed(f"frame-{index}".encode())
        elapsed = time.monotonic() - started
        assert elapsed < 0.2
        info = service.recording_info()
        assert info is not None
        assert info["frames_dropped"] == 7
        session = service._session
        assert session is not None
        queued = []
        while not session.queue.empty():
            queued.append(session.queue.get_nowait()[1])
        assert queued == [b"frame-7", b"frame-8", b"frame-9"]
    finally:
        release.set()
        service.stop_recording()


def test_list_resolve_delete_and_traversal_protection(tmp_path: Path) -> None:
    directory = tmp_path / "captures"
    service = CaptureService(directory)
    assert service.list_captures() == []
    directory.mkdir()
    photo = directory / "photo_20261229_120000_001.jpg"
    video = directory / "video_20261229_120001_002.avi"
    other = directory / "notes.txt"
    hidden = directory / ".hidden.jpg"
    sub = directory / "sub"
    sub.mkdir()
    nested = sub / "nested.jpg"
    outside = tmp_path / "outside.jpg"
    for path, data in (
        (photo, b"photo"),
        (video, b"video"),
        (other, b"notes"),
        (hidden, b"hidden"),
        (nested, b"nested"),
        (outside, b"outside"),
    ):
        path.write_bytes(data)
    photo.touch()
    video.touch()

    listed = service.list_captures()
    assert {item["name"] for item in listed} == {photo.name, video.name}
    kinds = {item["name"]: item["kind"] for item in listed}
    assert kinds[photo.name] == "photo"
    assert kinds[video.name] == "video"
    urls = {item["name"]: item["url"] for item in listed}
    assert urls[photo.name] == f"/captures/{photo.name}"

    assert service.resolve(photo.name) == photo.resolve()
    for bad in (
        "",
        ".",
        "..",
        "../outside.jpg",
        "sub/nested.jpg",
        "sub\\nested.jpg",
        str(outside),
        ".hidden.jpg",
        "notes.txt",
        "missing.jpg",
        "photo_20261229_120000_001.jpg.tmp",
    ):
        assert service.resolve(bad) is None, bad

    assert service.delete("../outside.jpg") is False
    assert outside.exists()
    assert service.delete("notes.txt") is False
    assert other.exists()
    assert service.delete(photo.name) is True
    assert not photo.exists()
    assert service.delete(photo.name) is False


def test_delete_refuses_active_recording(tmp_path: Path) -> None:
    service = CaptureService(tmp_path / "captures")
    filename = service.start_recording()
    # Refused even before the worker has created the AVI file on disk.
    with pytest.raises(RuntimeError, match="active recording"):
        service.delete(filename)
    service.feed(_jpeg())
    result = service.stop_recording()
    assert result is not None and result.status == "completed"
    assert (tmp_path / "captures" / filename).exists()
    assert service.delete(filename) is True
    assert not (tmp_path / "captures" / filename).exists()


def test_close_stops_active_recording(tmp_path: Path) -> None:
    service = CaptureService(tmp_path / "captures")
    service.start_recording()
    assert service.is_recording() is True
    service.close()
    assert service.is_recording() is False



def test_sample_fps_marks_fallback_as_unmeasured() -> None:
    assert _sample_fps([]) == (25.0, False)
    assert _sample_fps([1.0]) == (25.0, False)
    assert _sample_fps([1.0, 1.0]) == (25.0, False)
    fps, measured = _sample_fps([0.0, 0.05, 0.1])
    assert measured is True
    assert fps == pytest.approx(20.0)


def test_zero_frame_stop_is_an_honest_failure_and_cleans_up(tmp_path: Path) -> None:
    directory = tmp_path / "captures"
    service = CaptureService(directory)
    filename = service.start_recording()
    result = service.stop_recording()
    assert result is not None
    assert result.status == "failed"
    assert result.filename is None
    assert result.path is None
    assert result.frames_written == 0
    assert result.error == "No frames were captured"
    assert service.is_recording() is False
    assert service.recording_info() is None
    assert not (directory / filename).exists()
    assert service.list_captures() == []
    # A fresh recording can start immediately after a failed zero-frame one.
    service.feed(_jpeg())
    second = service.start_recording()
    service.feed(_jpeg())
    completed = service.stop_recording()
    assert completed is not None and completed.status == "completed"
    assert completed.filename == second
    assert service.last_recording_result() == completed


def test_worker_error_clears_active_session_and_reports_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "captures"
    service = CaptureService(directory)

    def boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(service, "_open_writer", boom)
    filename = service.start_recording()
    service.feed(_jpeg())
    # Wait for the honest terminal outcome, not just "not recording": the
    # worker flips the state, cleans up and then publishes last_result.
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        last = service.last_recording_result()
        if last is not None and last.status == "failed":
            break
        time.sleep(0.01)
    assert service.is_recording() is False
    assert service.recording_info() is None
    # The failed session was cleaned up and its partial file removed.
    assert service.stop_recording() is None
    last = service.last_recording_result()
    assert last is not None
    assert last.status == "failed"
    assert last.filename is None and last.path is None
    assert last.error == "boom"
    assert not (directory / filename).exists()
    assert service.recording_status()["last_result"]["status"] == "failed"
    # A new session is allowed after the failure.
    monkeypatch.undo()
    service.feed(_jpeg())
    assert service.start_recording() != filename
    service.feed(_jpeg())
    result = service.stop_recording()
    assert result is not None and result.status == "completed"


def test_stop_timeout_marks_failed_and_blocks_overlapping_recorder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "captures"
    service = CaptureService(directory, stop_timeout_s=0.2)
    release = threading.Event()

    def stuck_worker(session) -> None:
        release.wait(5.0)

    monkeypatch.setattr(service, "_record_worker", stuck_worker)
    filename = service.start_recording()
    # The stuck thread already captured its target; restore the real worker so
    # a fresh recording can succeed after the lingering one exits.
    monkeypatch.undo()
    try:
        result = service.stop_recording()
        assert result is not None
        assert result.status == "failed"
        assert result.filename is None and result.path is None
        assert "did not stop" in (result.error or "")
        # The old worker is still writing, so a new recording is refused and
        # the lingering file stays protected from listing/deletion.
        directory.mkdir(parents=True, exist_ok=True)
        with pytest.raises(RuntimeError, match="still stopping"):
            service.start_recording()
    finally:
        release.set()
    lingering = service._lingering_sessions[0]
    deadline = time.monotonic() + 2.0
    while lingering.thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert service.start_recording() != filename
    service.feed(_jpeg())
    time.sleep(0.1)
    final = service.stop_recording()
    assert final is not None and final.status == "completed"
