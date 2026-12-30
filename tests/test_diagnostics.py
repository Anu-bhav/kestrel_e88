from __future__ import annotations

import json
from pathlib import Path

from kestrel_e88.services.diagnostics import DiagnosticsRecorder


def _read_lines(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_record_flush_snapshot_and_export(tmp_path: Path) -> None:
    recorder = DiagnosticsRecorder(tmp_path / "diag")
    try:
        recorder.record("startup", drone_ip="127.0.0.1")
        recorder.record("command", command="takeoff", source="ui:tab")
        assert recorder.flush(timeout=2.0) is True
        log = tmp_path / "diag" / "events.jsonl"
        assert log.is_file()
        entries = _read_lines(log)
        assert [entry["event"] for entry in entries] == ["startup", "command"]
        assert entries[0]["data"] == {"drone_ip": "127.0.0.1"}
        assert entries[1]["data"] == {"command": "takeoff", "source": "ui:tab"}
        assert "ts" in entries[0] and "time" in entries[0]

        snapshot = recorder.snapshot(limit=1)
        assert snapshot["enabled"] is True
        assert snapshot["events_total"] == 2
        assert snapshot["events_dropped"] == 0
        assert snapshot["pending"] == 0
        assert snapshot["log_size_bytes"] == log.stat().st_size
        assert len(snapshot["recent"]) == 1
        assert snapshot["recent"][0]["event"] == "command"
        assert recorder.snapshot(limit=0)["recent"] == []
        assert recorder.export_path() == log
    finally:
        recorder.close()


def test_ring_buffer_is_bounded(tmp_path: Path) -> None:
    recorder = DiagnosticsRecorder(tmp_path / "diag", enabled=False, ring_size=3)
    for index in range(5):
        recorder.record("tick", index=index)
    snapshot = recorder.snapshot(limit=10)
    assert snapshot["enabled"] is False
    assert snapshot["events_total"] == 5
    assert [item["data"]["index"] for item in snapshot["recent"]] == [2, 3, 4]
    assert not (tmp_path / "diag" / "events.jsonl").exists()
    assert recorder.export_path() is None
    assert recorder.flush() is True


def test_size_rotation_keeps_bounded_backups(tmp_path: Path) -> None:
    recorder = DiagnosticsRecorder(
        tmp_path / "diag", max_bytes=1024, backups=2, ring_size=10
    )
    try:
        for index in range(40):
            recorder.record("status_sample", index=index, payload="x" * 80)
        assert recorder.flush(timeout=2.0) is True
        directory = tmp_path / "diag"
        current = directory / "events.jsonl"
        first = directory / "events.jsonl.1"
        second = directory / "events.jsonl.2"
        assert current.is_file() and first.is_file() and second.is_file()
        assert not (directory / "events.jsonl.3").exists()
        # Every retained file is valid JSONL and current stays under the limit.
        for path in (current, first, second):
            lines = _read_lines(path)
            assert lines, path
        assert current.stat().st_size <= 1024
        newest = _read_lines(current)[-1]
        assert newest["data"]["index"] == 39
        snapshot = recorder.snapshot(limit=1)
        assert snapshot["log_size_bytes"] == current.stat().st_size
        assert snapshot["events_total"] == 40
    finally:
        recorder.close()


def test_close_drains_queue_and_ignores_late_records(tmp_path: Path) -> None:
    recorder = DiagnosticsRecorder(tmp_path / "diag")
    for index in range(25):
        recorder.record("burst", index=index)
    recorder.close()
    recorder.close()  # idempotent
    log = tmp_path / "diag" / "events.jsonl"
    assert [entry["data"]["index"] for entry in _read_lines(log)] == list(range(25))
    recorder.record("after_close")
    assert recorder.snapshot()["events_total"] == 25
