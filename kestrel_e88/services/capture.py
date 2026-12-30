"""Non-blocking photo capture and background AVI recording."""

from __future__ import annotations

import contextlib
import logging
import os
import queue
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from queue import Queue
from typing import Any, Literal
from urllib.parse import quote

import cv2
import numpy as np

logger = logging.getLogger(__name__)

ALLOWED_CAPTURE_SUFFIXES = {".jpg", ".jpeg", ".avi"}
_MIN_FPS = 1.0
_MAX_FPS = 60.0
_FPS_FALLBACK = 25.0
_FPS_SAMPLE_FRAMES = 8
_FPS_SAMPLE_SECONDS = 0.6
_QUEUE_SIZE = 30
DEFAULT_STOP_TIMEOUT_S = 2.0

SessionState = Literal["recording", "completed", "failed"]


def _unique_name(prefix: str, suffix: str, directory: Path) -> str:
    while True:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        millis = int((time.time() % 1.0) * 1000)
        candidate = f"{prefix}_{stamp}_{millis:03d}{suffix}"
        if not (directory / candidate).exists():
            return candidate
        time.sleep(0.002)


def _sample_fps(timestamps: list[float]) -> tuple[float, bool]:
    """Return ``(fps, measured)``; fallback FPS is nominal, not measured."""
    if len(timestamps) < 2:
        return _FPS_FALLBACK, False
    span = timestamps[-1] - timestamps[0]
    if span <= 0:
        return _FPS_FALLBACK, False
    fps = (len(timestamps) - 1) / span
    return max(_MIN_FPS, min(_MAX_FPS, fps)), True


def _measured_fps(timestamps: list[float]) -> float:
    return _sample_fps(timestamps)[0]


@dataclass
class _RecordingSession:
    path: Path
    state: SessionState = "recording"
    queue: Queue[tuple[float, bytes]] = field(
        default_factory=lambda: queue.Queue(maxsize=_QUEUE_SIZE)
    )
    stop_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    dropped: int = 0
    frames_written: int = 0
    fps: float = 0.0
    fps_measured: bool = False
    error: str | None = None
    started_ts: float = field(default_factory=time.time)
    finished_ts: float | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def info(self) -> dict[str, Any]:
        return {
            "filename": self.path.name,
            "state": self.state,
            "frames_written": self.frames_written,
            "frames_dropped": self.dropped,
            "fps": round(self.fps, 2),
            "fps_measured": self.fps_measured,
            "error": self.error,
            "started_ts": self.started_ts,
            "finished_ts": self.finished_ts,
        }


@dataclass(frozen=True)
class RecordingResult:
    """Honest outcome of a recording session."""

    status: Literal["completed", "failed"]
    filename: str | None
    path: Path | None
    frames_written: int
    frames_dropped: int
    fps: float
    fps_measured: bool
    error: str | None = None
    size_bytes: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "filename": self.filename,
            "frames_written": self.frames_written,
            "frames_dropped": self.frames_dropped,
            "fps": round(self.fps, 2),
            "fps_measured": self.fps_measured,
            "error": self.error,
            "size_bytes": self.size_bytes,
        }


class CaptureService:
    """Owns the captures directory, photo writes and a background recorder."""

    def __init__(
        self,
        captures_dir: os.PathLike[str] | str,
        *,
        stop_timeout_s: float = DEFAULT_STOP_TIMEOUT_S,
    ) -> None:
        self.captures_dir = Path(captures_dir)
        self.stop_timeout_s = max(0.01, float(stop_timeout_s))
        self._lock = threading.Lock()
        self._photo_lock = threading.Lock()
        self._session: _RecordingSession | None = None
        self._lingering_sessions: list[_RecordingSession] = []
        self._last_result: RecordingResult | None = None
        self._fourcc = cv2.VideoWriter.fourcc(*"MJPG")

    # ----------------------------------------------------------------- photos
    def save_photo(self, jpeg_bytes: bytes) -> str:
        """Atomically write a JPEG snapshot with a collision-safe filename."""
        with self._photo_lock:
            self.captures_dir.mkdir(parents=True, exist_ok=True)
            filename = _unique_name("photo", ".jpg", self.captures_dir)
            path = self.captures_dir / filename
            tmp = path.with_name(f".{filename}.{threading.get_ident()}.tmp")
            try:
                with open(tmp, "wb") as handle:
                    handle.write(jpeg_bytes)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp, path)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    tmp.unlink()
            return filename

    # -------------------------------------------------------------- recording
    def _prune_lingering_locked(self) -> None:
        self._lingering_sessions = [
            session
            for session in self._lingering_sessions
            if session.thread is not None and session.thread.is_alive()
        ]

    def start_recording(self) -> str:
        with self._lock:
            self._prune_lingering_locked()
            if self._session is not None:
                raise RuntimeError("already recording")
            if self._lingering_sessions:
                raise RuntimeError("previous recorder is still stopping")
            self.captures_dir.mkdir(parents=True, exist_ok=True)
            filename = _unique_name("video", ".avi", self.captures_dir)
            session = _RecordingSession(path=self.captures_dir / filename)
            session.thread = threading.Thread(
                target=self._record_worker,
                args=(session,),
                name="CaptureRecorder",
                daemon=True,
            )
            self._session = session
            session.thread.start()
            return filename

    def feed(self, jpeg_bytes: bytes) -> None:
        """Enqueue a raw frame without blocking the frame pump."""
        with self._lock:
            session = self._session
        if session is None:
            return
        item = (time.monotonic(), jpeg_bytes)
        try:
            session.queue.put_nowait(item)
        except queue.Full:
            with contextlib.suppress(queue.Empty):
                session.queue.get_nowait()
                with session.lock:
                    session.dropped += 1
            with contextlib.suppress(queue.Full):
                session.queue.put_nowait(item)

    def stop_recording(self) -> RecordingResult | None:
        with self._lock:
            session = self._session
            self._session = None
            self._lingering_sessions = [
                item
                for item in self._lingering_sessions
                if item.thread is not None and item.thread.is_alive()
            ]
        if session is None:
            return None
        session.stop_event.set()
        if session.thread and session.thread.is_alive():
            session.thread.join(timeout=self.stop_timeout_s)
        alive = bool(session.thread and session.thread.is_alive())
        if alive:
            with session.lock:
                session.state = "failed"
                session.error = (
                    f"Recorder worker did not stop within {self.stop_timeout_s:.1f}s"
                )
                session.finished_ts = time.time()
            with self._lock:
                self._lingering_sessions.append(session)
        result = self._result_from_session(session)
        with self._lock:
            self._last_result = result
        return result

    def _complete_session(self, session: _RecordingSession) -> None:
        with session.lock:
            if session.state == "recording":
                if session.error is None and session.frames_written <= 0:
                    session.error = "No frames were captured"
                if session.error is None:
                    try:
                        valid = session.path.is_file() and session.path.stat().st_size > 0
                    except OSError:
                        valid = False
                    if not valid:
                        session.error = "Recording file is missing or empty"
                session.state = "failed" if session.error else "completed"
                session.finished_ts = time.time()
            state = session.state
        if state == "failed":
            with contextlib.suppress(OSError):
                session.path.unlink()
        with self._lock:
            self._lingering_sessions = [
                item for item in self._lingering_sessions if item is not session
            ]
            if self._session is session:
                self._session = None
                self._last_result = self._result_from_session(session)

    def _result_from_session(self, session: _RecordingSession) -> RecordingResult:
        with session.lock:
            state = session.state
            error = session.error
            frames = session.frames_written
            dropped = session.dropped
            fps = session.fps
            fps_measured = session.fps_measured
        if state == "recording":
            # Defensive: a worker that has not finalised is not a success.
            state = "failed"
            error = error or "Recorder worker did not finalise"
        if state == "completed":
            try:
                size = session.path.stat().st_size if session.path.is_file() else 0
            except OSError:
                size = 0
            if size <= 0:
                state = "failed"
                error = error or "Recording file is missing or empty"
                with contextlib.suppress(OSError):
                    session.path.unlink()
        if state == "failed":
            return RecordingResult(
                status="failed",
                filename=None,
                path=None,
                frames_written=frames,
                frames_dropped=dropped,
                fps=fps,
                fps_measured=fps_measured,
                error=error or "Recording failed",
            )
        return RecordingResult(
            status="completed",
            filename=session.path.name,
            path=session.path,
            frames_written=frames,
            frames_dropped=dropped,
            fps=fps,
            fps_measured=fps_measured,
            size_bytes=size,
        )

    def is_recording(self) -> bool:
        with self._lock:
            session = self._session
        return bool(session is not None and session.state == "recording")

    def recording_info(self) -> dict[str, Any] | None:
        with self._lock:
            session = self._session
        # Only an actively recording session counts as "info"; a session that
        # has already finalised (completed/failed) is reported through
        # last_recording_result() instead, keeping this consistent with
        # is_recording() even between the worker's state flip and cleanup.
        if session is None or session.state != "recording":
            return None
        return session.info()

    def last_recording_result(self) -> RecordingResult | None:
        with self._lock:
            return self._last_result

    def recording_status(self) -> dict[str, Any]:
        last = self.last_recording_result()
        return {
            "recording": self.is_recording(),
            "info": self.recording_info(),
            "last_result": last.as_dict() if last is not None else None,
        }

    def _protected_names(self) -> set[str]:
        with self._lock:
            names = set()
            if self._session is not None:
                names.add(self._session.path.name)
            for session in self._lingering_sessions:
                if session.thread is not None and session.thread.is_alive():
                    names.add(session.path.name)
            return names

    def _record_worker(self, session: _RecordingSession) -> None:
        writer: cv2.VideoWriter | None = None
        pending: list[tuple[float, np.ndarray]] = []
        timestamps: list[float] = []
        try:
            while True:
                try:
                    ts, jpeg = session.queue.get(timeout=0.05)
                except queue.Empty:
                    if session.stop_event.is_set():
                        break
                    if pending and (time.monotonic() - pending[0][0]) >= _FPS_SAMPLE_SECONDS:
                        writer = self._open_writer(session, pending, timestamps, writer)
                        pending.clear()
                    continue

                img = self._decode(jpeg)
                if img is None:
                    continue
                if writer is None:
                    pending.append((ts, img))
                    timestamps.append(ts)
                    if len(pending) >= _FPS_SAMPLE_FRAMES:
                        writer = self._open_writer(session, pending, timestamps, writer)
                        pending.clear()
                else:
                    writer.write(img)
                    session.frames_written += 1

            # Drain anything that arrived after the stop flag.
            while True:
                try:
                    ts, jpeg = session.queue.get_nowait()
                except queue.Empty:
                    break
                img = self._decode(jpeg)
                if img is None:
                    continue
                if writer is None:
                    pending.append((ts, img))
                    timestamps.append(ts)
                else:
                    writer.write(img)
                    session.frames_written += 1

            if writer is None and pending:
                writer = self._open_writer(session, pending, timestamps, writer)
                pending.clear()
        except Exception as exc:
            with session.lock:
                session.error = str(exc) or type(exc).__name__
                session.state = "failed"
            logger.exception("[capture] recorder worker failed")
        finally:
            if writer is not None:
                writer.release()
            self._complete_session(session)

    def _decode(self, jpeg: bytes) -> np.ndarray | None:
        try:
            img = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        except Exception:
            logger.debug("[capture] failed to decode frame", exc_info=True)
            return None
        return img

    def _open_writer(
        self,
        session: _RecordingSession,
        pending: list[tuple[float, np.ndarray]],
        timestamps: list[float],
        writer: cv2.VideoWriter | None,
    ) -> cv2.VideoWriter:
        if writer is None:
            height, width = pending[0][1].shape[:2]
            fps, measured = _sample_fps(timestamps)
            session.fps = fps
            session.fps_measured = measured
            writer = cv2.VideoWriter()
            writer.open(str(session.path), self._fourcc, fps, (width, height))
            if not writer.isOpened():
                raise RuntimeError(f"could not open video writer for {session.path.name}")
            logger.info("[capture] recording %s at %.1f fps", session.path.name, fps)
        for _ts, img in pending:
            writer.write(img)
            session.frames_written += 1
        return writer

    # ------------------------------------------------------------- management
    def _root(self) -> Path:
        return self.captures_dir.resolve()

    def resolve(self, name: str) -> Path | None:
        """Resolve a capture name safely (no traversal, known suffix only)."""
        if not name or name != Path(name).name or name.startswith("."):
            return None
        if Path(name).suffix.lower() not in ALLOWED_CAPTURE_SUFFIXES:
            return None
        root = self._root()
        candidate = (root / name).resolve()
        if candidate.parent != root or not candidate.is_file():
            return None
        return candidate

    def list_captures(self) -> list[dict[str, Any]]:
        root = self._root()
        if not root.is_dir():
            return []
        protected = self._protected_names()
        items: list[dict[str, Any]] = []
        for path in root.iterdir():
            if not path.is_file() or path.name.startswith("."):
                continue
            if path.name in protected:
                continue
            suffix = path.suffix.lower()
            if suffix not in ALLOWED_CAPTURE_SUFFIXES:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            items.append(
                {
                    "name": path.name,
                    "kind": "video" if suffix == ".avi" else "photo",
                    "size_bytes": stat.st_size,
                    "modified_ts": stat.st_mtime,
                    "url": f"/captures/{quote(path.name)}",
                }
            )
        items.sort(key=lambda item: item["modified_ts"], reverse=True)
        return items

    def delete(self, name: str) -> bool:
        with self._lock:
            protected = set()
            if self._session is not None:
                protected.add(self._session.path.name)
            for session in self._lingering_sessions:
                if session.thread is not None and session.thread.is_alive():
                    protected.add(session.path.name)
        if name in protected:
            raise RuntimeError("Cannot delete the active recording")
        path = self.resolve(name)
        if path is None:
            return False
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        return True

    def close(self) -> None:
        self.stop_recording()
