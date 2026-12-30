"""In-memory registry of browser-pushed input snapshots."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from kestrel_e88.web.schemas import UiInputSnapshot

UI_SNAPSHOT_STALE_S = 0.5


@dataclass
class _Stored:
    snapshot: UiInputSnapshot
    received_at: float


class UiInputRegistry:
    """Latest input snapshot per browser client (event-loop friendly)."""

    def __init__(self, stale_after_s: float = UI_SNAPSHOT_STALE_S) -> None:
        self.stale_after_s = stale_after_s
        self._lock = threading.Lock()
        self._clients: dict[str, _Stored] = {}
        self._connections: dict[str, object] = {}

    def claim(self, client_id: str, connection_id: object) -> bool:
        """Bind *client_id* to one WebSocket connection until released."""
        with self._lock:
            current = self._connections.get(client_id)
            if current is not None and current is not connection_id:
                return False
            self._connections[client_id] = connection_id
            return True

    def owns(self, client_id: str, connection_id: object) -> bool:
        with self._lock:
            return self._connections.get(client_id) is connection_id

    def release(self, client_id: str, connection_id: object) -> bool:
        """Remove the entry only when this connection still owns it."""
        with self._lock:
            if self._connections.get(client_id) is not connection_id:
                return False
            self._connections.pop(client_id, None)
            return self._clients.pop(client_id, None) is not None

    def update(self, snapshot: UiInputSnapshot, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else now
        with self._lock:
            self._clients[snapshot.client_id] = _Stored(snapshot, ts)

    def latest(
        self, client_id: str, now: float | None = None
    ) -> tuple[UiInputSnapshot, float] | None:
        ts = time.monotonic() if now is None else now
        with self._lock:
            stored = self._clients.get(client_id)
        if stored is None:
            return None
        age = ts - stored.received_at
        if age > self.stale_after_s:
            return None
        return stored.snapshot, age

    def remove(self, client_id: str) -> bool:
        with self._lock:
            self._connections.pop(client_id, None)
            return self._clients.pop(client_id, None) is not None

    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def client_ids(self) -> list[str]:
        with self._lock:
            return list(self._clients)
