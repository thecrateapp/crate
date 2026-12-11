"""FED7 Task 5: the integrity check runs after caught-up delta syncs only."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from crate.federation import integrity, integrity_check
from crate.worker_handlers import federation as handler
from tests.test_federation_integrity_repair import (
    cursor_row,
    new_peer,
    owner_items,
    replicate,
    seed_owner,
    set_applied_cursor,
)

OPAQUE = "c" * 48
LOCAL = {
    "node_uid": "22222222-2222-2222-2222-222222222222",
    "active_key_id": "key-local",
    "private_key_ref": "federation/keys/key-local.pem",
}
DELTA_OK = {
    "status": "completed",
    "mode": "delta",
    "synced": 3,
    "pages": 1,
    "cursor": OPAQUE,
    "caught_up": True,
}


REAL_FIRST_CHECK_DUE = integrity.first_check_due
PEER = "11111111-1111-1111-1111-111111111111"


@pytest.fixture(autouse=True)
def first_check_always_due(monkeypatch):
    """Never-checked peers are due here; the P11 spread has its own tests."""
    monkeypatch.setattr(integrity, "first_check_due", lambda *a, **k: True)


@pytest.fixture
def session_env(monkeypatch):
    """Everything around the delta branch stubbed; integrity calls recorded."""
    state = SimpleNamespace(delta=dict(DELTA_OK), checks=[], recorded=[], renewed=[])

    monkeypatch.setattr(
        handler, "_sync_peer_catalog_delta", lambda **kw: dict(state.delta)
    )
    monkeypatch.setattr(
        handler, "_renew_catalog_lease", lambda *a, **k: state.renewed.append(a)
    )
    monkeypatch.setattr(
        "crate.federation.events.emit_catalog_sync_completed", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "crate.federation.events.emit_catalog_sync_failed", lambda *a, **k: None
    )

    def fake_check(**kwargs):
        state.checks.append(kwargs)
        return {"status": "completed", "mismatched": 2, "repaired": 2, "extra": 1}

    monkeypatch.setattr(integrity_check, "run_integrity_check", fake_check)
    monkeypatch.setattr(
        "crate.db.repositories.federation_integrity.record_integrity_result",
        lambda node_uid, **kw: state.recorded.append((node_uid, kw)),
    )

    def run(stored: dict, params: dict | None = None):
        return handler._sync_peer_catalog_session(
            "11111111-1111-1111-1111-111111111111",
            params or {},
            peer={
                "node_uid": "11111111-1111-1111-1111-111111111111",
                "api_base_url": "https://peer.example.test",
            },
            local_node=dict(LOCAL),
            stored_cursor=stored,
            page_size=500,
            sync_generation=4,
            on_page=None,
        )

    state.run = run
    return state


def _due() -> datetime:
    return datetime.now(UTC) - timedelta(minutes=1)


def test_sync_runs_integrity_when_due_and_caught_up(session_env):
    for next_at in (None, _due()):
        session_env.checks.clear()
        result = session_env.run({"cursor": OPAQUE, "integrity_next_at": next_at})
        assert result["integrity"] == {
            "status": "completed",
            "mismatched": 2,
            "repaired": 2,
        }
        assert result["status"] == "completed"
        assert len(session_env.checks) == 1
        call = session_env.checks[0]
        assert call["sync_generation"] == 4
        assert call["peer"]["node_uid"] == "11111111-1111-1111-1111-111111111111"


def test_sync_skips_integrity_when_not_due_or_not_caught_up(session_env):
    future = datetime.now(UTC) + timedelta(hours=3)
    result = session_env.run({"cursor": OPAQUE, "integrity_next_at": future})
    assert "integrity" not in result

    # max_pages stopped on a page with has_more: not caught up.
    session_env.delta = {**DELTA_OK, "caught_up": False}
    result = session_env.run({"cursor": OPAQUE, "integrity_next_at": None})
    assert "integrity" not in result
    assert session_env.checks == []


def test_delta_caught_up_flag_follows_has_more(monkeypatch):
    pages = [
        {
            "items": [],
            "next_cursor": "n1" * 30,
            "has_more": True,
            "scanned_sequence": 1,
        },
        {
            "items": [],
            "next_cursor": "n2" * 30,
            "has_more": False,
            "scanned_sequence": 2,
        },
    ]
    monkeypatch.setattr(
        "crate.federation.client.federated_get",
        lambda **kw: SimpleNamespace(
            status_code=200, raise_for_status=lambda: None, json=lambda: pages.pop(0)
        ),
    )
    monkeypatch.setattr(
        "crate.db.jobs.global_catalog_reconciliation.apply_federation_delta_page",
        lambda **kw: {"applied": 0},
    )
    monkeypatch.setattr(handler, "_refresh_summary_if_announced", lambda *a: None)

    def delta(max_pages):
        return handler._sync_peer_catalog_delta(
            peer={"node_uid": "n", "api_base_url": "https://p.test"},
            local_node=dict(LOCAL),
            cursor=OPAQUE,
            page_size=1,
            sync_generation=1,
            max_pages=max_pages,
        )

    assert delta(1)["caught_up"] is False
    assert delta(None)["caught_up"] is True


def test_integrity_not_run_from_manifest_or_partial_checkpoint(
    session_env, monkeypatch
):
    # A partial checkpoint (JSON, not an opaque cursor) and force_full both
    # enter the manifest/snapshot path, where the check must never run.
    def stop_after_branch(*_a, **_k):
        raise RuntimeError("manifest path reached")

    monkeypatch.setattr(handler, "_bootstrap_from_snapshot", lambda *a, **k: None)
    monkeypatch.setattr(handler, "federated_get", stop_after_branch, raising=False)
    monkeypatch.setattr("crate.federation.client.federated_get", stop_after_branch)
    monkeypatch.setattr(
        handler.repo, "update_peer", lambda *a, **k: None, raising=False
    )
    monkeypatch.setattr(
        "crate.federation.catalog.record_catalog_sync_error", lambda *a, **k: True
    )
    partial = json.dumps({"status": "partial", "page_size": 500, "next_page": 2})
    for stored, params in (
        ({"cursor": partial, "integrity_next_at": None}, {}),
        ({"cursor": OPAQUE, "integrity_next_at": None}, {"force_full": True}),
        ({"cursor": OPAQUE, "integrity_next_at": None}, {"start_page": 0}),
    ):
        result = session_env.run(stored, params)
        assert "integrity" not in result
    assert session_env.checks == []
    assert session_env.recorded == []


def test_integrity_failure_does_not_fail_sync(session_env, monkeypatch):
    def boom(**kwargs):
        raise ValueError("secret query text")

    monkeypatch.setattr(integrity_check, "run_integrity_check", boom)
    result = session_env.run({"cursor": OPAQUE, "integrity_next_at": None})
    assert result["status"] == "completed"
    assert result["synced"] == 3
    assert result["integrity"] == {"status": "failed", "mismatched": 0, "repaired": 0}
    ((node_uid, kw),) = session_env.recorded
    assert kw["result"]["status"] == "failed"
    assert kw["result"]["error"] == "ValueError"
    assert kw["sync_generation"] == 4
    assert kw["next_at"] - datetime.now(UTC) > timedelta(minutes=59)
    assert kw["next_at"] - datetime.now(UTC) <= timedelta(hours=1)


def test_integrity_fence_propagates(session_env, monkeypatch):
    from crate.federation.catalog import CatalogSyncFenced

    def fenced(**kwargs):
        raise CatalogSyncFenced("n", expected_generation=4, current_generation=5)

    monkeypatch.setattr(integrity_check, "run_integrity_check", fenced)
    with pytest.raises(CatalogSyncFenced):
        session_env.run({"cursor": OPAQUE, "integrity_next_at": None})
    assert session_env.recorded == []


def test_old_owner_without_route_keeps_sync_result(pg_db, monkeypatch):
    seed_owner(pg_db)
    node_uid, generation = new_peer()
    replicate(node_uid, generation, owner_items())
    set_applied_cursor(node_uid, generation, 1)

    monkeypatch.setattr(
        handler, "_sync_peer_catalog_delta", lambda **kw: dict(DELTA_OK)
    )
    monkeypatch.setattr(handler, "_renew_catalog_lease", lambda *a, **k: None)
    monkeypatch.setattr(
        "crate.federation.events.emit_catalog_sync_completed", lambda *a, **k: None
    )
    monkeypatch.setattr(
        integrity_check,
        "federated_get",
        lambda **kw: SimpleNamespace(status_code=404, json=lambda: {}),
    )
    before = datetime.now(UTC)
    result = handler._sync_peer_catalog_session(
        node_uid,
        {},
        peer={"node_uid": node_uid, "api_base_url": "https://old.example.test"},
        local_node=dict(LOCAL),
        stored_cursor={"cursor": OPAQUE, "integrity_next_at": None},
        page_size=500,
        sync_generation=generation,
        on_page=None,
    )
    integrity = result.pop("integrity")
    assert result == DELTA_OK
    assert integrity == {"status": "unsupported", "mismatched": 0, "repaired": 0}
    row = cursor_row(node_uid)
    assert row["integrity_json"]["status"] == "unsupported"
    assert (
        timedelta(hours=23, minutes=59)
        < row["integrity_next_at"] - before
        < timedelta(hours=24, minutes=1)
    )


def test_integrity_due_spreads_the_first_check(monkeypatch):
    """Ruling P11: a never-checked peer is due from its own daily offset."""
    monkeypatch.setattr(integrity, "first_check_due", REAL_FIRST_CHECK_DUE)
    local = LOCAL["node_uid"]
    offset = integrity.first_check_offset(PEER, local)
    day = datetime(2026, 11, 30, tzinfo=UTC)
    opens = day + offset
    never = {"cursor": OPAQUE, "integrity_next_at": None}
    assert not handler._integrity_due(
        never, PEER, local_uid=local, now=opens - timedelta(seconds=1)
    )
    assert handler._integrity_due(never, PEER, local_uid=local, now=opens)
    assert handler._integrity_due(
        never, PEER, local_uid=local, now=opens + timedelta(hours=11, minutes=59)
    )
    # A recorded next time still decides once the peer was checked.
    future = {"cursor": OPAQUE, "integrity_next_at": opens + timedelta(hours=1)}
    assert not handler._integrity_due(future, PEER, local_uid=local, now=opens)
    assert handler._integrity_due(
        {"cursor": OPAQUE, "integrity_next_at": (opens - timedelta(seconds=1))},
        PEER,
        local_uid=local,
        now=opens,
    )


def test_sync_skips_never_checked_peer_before_its_offset(session_env, monkeypatch):
    monkeypatch.setattr(integrity, "first_check_due", lambda *a, **k: False)
    result = session_env.run({"cursor": OPAQUE, "integrity_next_at": None})
    assert "integrity" not in result
    assert session_env.checks == []
