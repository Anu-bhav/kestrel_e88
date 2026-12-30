from __future__ import annotations

import pytest

from kestrel_e88.web.schemas import TouchState, UiInputSnapshot
from kestrel_e88.web.ui_input import UI_SNAPSHOT_STALE_S, UiInputRegistry


def test_registry_stores_latest_snapshot_per_client_and_tracks_age() -> None:
    registry = UiInputRegistry(stale_after_s=0.5)
    assert registry.client_count() == 0
    assert registry.client_ids() == []
    assert registry.latest("tab-a") is None

    first = UiInputSnapshot(client_id="tab-a", keys=["w"], seq=1)
    registry.update(first, now=100.0)
    stored, age = registry.latest("tab-a", now=100.25)
    assert stored == first
    assert age == pytest.approx(0.25)

    second = UiInputSnapshot(client_id="tab-a", keys=["d"], seq=2)
    registry.update(second, now=100.3)
    stored, age = registry.latest("tab-a", now=100.35)
    assert stored.keys == ["d"]
    assert stored.seq == 2
    assert age == pytest.approx(0.05)
    assert registry.client_count() == 1

    other = UiInputSnapshot(client_id="tab-b", touch=TouchState(active=True, left_x=0.5))
    registry.update(other, now=100.35)
    assert sorted(registry.client_ids()) == ["tab-a", "tab-b"]
    assert registry.latest("tab-b", now=100.35)[0].touch.left_x == 0.5


def test_registry_expires_stale_snapshots_without_removing_them() -> None:
    registry = UiInputRegistry(stale_after_s=0.5)
    registry.update(UiInputSnapshot(client_id="tab-a", keys=["w"], seq=1), now=10.0)
    # Exactly at the boundary is still fresh; anything older is ignored.
    assert registry.latest("tab-a", now=10.5) is not None
    assert registry.latest("tab-a", now=10.5001) is None
    assert registry.client_count() == 1

    # A fresh snapshot restores visibility, and removal is explicit.
    registry.update(UiInputSnapshot(client_id="tab-a", keys=["s"], seq=2), now=20.0)
    assert registry.latest("tab-a", now=20.1)[0].keys == ["s"]
    assert registry.remove("tab-a") is True
    assert registry.remove("tab-a") is False
    assert registry.latest("tab-a", now=20.1) is None
    assert registry.client_count() == 0


def test_default_stale_window_matches_frontend_timeout_contract() -> None:
    assert UI_SNAPSHOT_STALE_S == 0.5
    assert UiInputRegistry().stale_after_s == 0.5


def test_registry_claim_binds_client_id_to_one_connection() -> None:
    registry = UiInputRegistry()
    conn_a = object()
    conn_b = object()

    assert registry.claim("tab-a", conn_a) is True
    assert registry.owns("tab-a", conn_a) is True
    assert registry.owns("tab-a", conn_b) is False
    # Re-claiming by the same connection is idempotent; another is refused.
    assert registry.claim("tab-a", conn_a) is True
    assert registry.claim("tab-a", conn_b) is False

    snapshot = UiInputSnapshot(client_id="tab-a", keys=["w"], seq=1)
    registry.update(snapshot, now=5.0)
    # A non-owning connection cannot release or remove the client's data.
    assert registry.release("tab-a", conn_b) is False
    assert registry.latest("tab-a", now=5.1) is not None
    assert registry.client_count() == 1

    assert registry.release("tab-a", conn_a) is True
    assert registry.latest("tab-a", now=5.1) is None
    assert registry.client_count() == 0
    assert registry.owns("tab-a", conn_a) is False
    # Releasing twice is a no-op.
    assert registry.release("tab-a", conn_a) is False

    # Once released, another connection can claim the id.
    assert registry.claim("tab-a", conn_b) is True
    assert registry.owns("tab-a", conn_b) is True
