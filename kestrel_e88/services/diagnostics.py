"""Lightweight JSONL flight/diagnostics event recorder with rotation."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import queue
import threading
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_LOG_NAME = "events.jsonl"
_QUEUE_SIZE = 1000


class DiagnosticsRecorder:
    """Thread-safe ring buffer + background JSONL writer.

    ``record`` never blocks the caller: events go into the ring buffer and a
    bounded queue drained by a writer thread. When the active file exceeds
    ``max_bytes`` it is rotated to ``events.jsonl.1`` .. ``.N``.
    """

    def __init__(
        self,
        directory: os.PathLike[str] | str,
        *,
        enabled: bool = True,
        max_bytes: int = 2_000_000,
        backups: int = 3,
        ring_size: int = 500,
    ) -> None:
        self.directory = Path(directory)
        self.enabled = enabled
        self.max_bytes = max(1024, max_bytes)
        self.backups = max(1, backups)
        self.log_path = self.directory / _LOG_NAME
        self._ring: deque[dict[str, Any]] = deque(maxlen=ring_size)
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pending = 0
        self._size = self.log_path.stat().st_size if self.log_path.exists() else 0
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=_QUEUE_SIZE)
        self._closed = False
        self._events_total = 0
        self._dropped = 0
        self._writer: threading.Thread | None = None
        self._file: Any = None
        if self.enabled:
            self.directory.mkdir(parents=True, exist_ok=True)
            self.log_path.touch(exist_ok=True)
            self._writer = threading.Thread(
                target=self._writer_loop, name="DiagnosticsWriter", daemon=True
            )
            self._writer.start()

    def record(self, event: str, **fields: Any) -> None:
        entry: dict[str, Any] = {
            "ts": round(time.time(), 3),
            "time": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "event": event,
        }
        if fields:
            entry["data"] = fields
        with self._lock:
            if self._closed:
                return
            self._ring.append(entry)
            self._events_total += 1
            if not self.enabled:
                return
            try:
                self._queue.put_nowait(entry)
                self._pending += 1
            except queue.Full:
                self._dropped += 1

    def _writer_loop(self) -> None:
        while True:
            try:
                entry = self._queue.get(timeout=0.2)
            except queue.Empty:
                if self._closed:
                    break
                continue
            try:
                if entry is None:
                    break
                self._write_entry(entry)
            except Exception:
                logger.exception("[diagnostics] failed to write event")
            finally:
                with self._cond:
                    self._pending = max(0, self._pending - 1)
                    self._cond.notify_all()
        self._close_file()

    def _write_entry(self, entry: dict[str, Any]) -> None:
        line = json.dumps(entry, separators=(",", ":"), default=str) + "\n"
        encoded = line.encode("utf-8")
        self.directory.mkdir(parents=True, exist_ok=True)
        if self._file is None:
            self._file = open(self.log_path, "ab")  # noqa: SIM115 - kept open for streaming
            self._size = self.log_path.stat().st_size
        if self._size > 0 and self._size + len(encoded) > self.max_bytes:
            self._close_file()
            self._rotate()
            self._file = open(self.log_path, "ab")  # noqa: SIM115 - kept open for streaming
            self._size = 0
        self._file.write(encoded)
        self._file.flush()
        self._size += len(encoded)

    def _rotate(self) -> None:
        for index in range(self.backups, 0, -1):
            src = self.log_path.with_name(f"{_LOG_NAME}.{index - 1}") if index > 1 else self.log_path
            dst = self.log_path.with_name(f"{_LOG_NAME}.{index}")
            if src.exists():
                with contextlib.suppress(OSError):
                    os.replace(src, dst)

    def _close_file(self) -> None:
        if self._file is not None:
            with contextlib.suppress(OSError):
                self._file.close()
            self._file = None

    def flush(self, timeout: float = 2.0) -> bool:
        """Wait until queued events have been written (used by tests/export)."""
        if not self.enabled:
            return True
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._pending > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(timeout=remaining)
        return True

    def snapshot(self, limit: int = 100) -> dict[str, Any]:
        with self._lock:
            recent = list(self._ring)[-limit:] if limit > 0 else []
            total = self._events_total
            dropped = self._dropped
            pending = self._pending
            size = self._size
        return {
            "enabled": self.enabled,
            "log_file": str(self.log_path),
            "log_size_bytes": size,
            "events_total": total,
            "events_dropped": dropped,
            "pending": pending,
            "recent": recent,
        }

    def export_path(self) -> Path | None:
        self.flush()
        if self.log_path.is_file():
            return self.log_path
        return None

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        if self._writer is not None and self._writer.is_alive():
            with contextlib.suppress(queue.Full):
                self._queue.put_nowait(None)
            self._writer.join(timeout=2.0)
        else:
            self._close_file()
