"""FED-D8: replication mode defaults to full."""

from __future__ import annotations

import json

from crate.federation.replication import REPLICATION_MODES, peer_replication_mode


def test_replication_mode_defaults_to_full():
    assert REPLICATION_MODES == ("full", "on_demand")
    assert peer_replication_mode({}) == "full"
    assert peer_replication_mode({"policy_json": None}) == "full"
    assert peer_replication_mode({"policy_json": {}}) == "full"
    assert peer_replication_mode({"policy_json": {"replication": "weird"}}) == "full"
    assert peer_replication_mode({"policy_json": "not json"}) == "full"
    assert peer_replication_mode({"policy_json": {"replication": "full"}}) == "full"
    assert (
        peer_replication_mode({"policy_json": {"replication": "on_demand"}})
        == "on_demand"
    )
    assert (
        peer_replication_mode({"policy_json": json.dumps({"replication": "on_demand"})})
        == "on_demand"
    )


# ── The peer loop and the opt-in endpoint ─────────────────────────────────


def _approved_peer(policy: dict | None = None) -> str:
    import uuid

    from crate.db.repositories import federation as repo
    from crate.db.tx import transaction_scope
    from tests.conftest import approve_federation_node

    node_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, node_uid)
    if policy is not None:
        repo.update_peer(node_uid, policy_json=policy)
    return node_uid


def test_on_demand_peer_is_not_synced(pg_db, monkeypatch):
    del pg_db
    from crate.worker_handlers import federation as handlers

    full_uid = _approved_peer()
    on_demand_uid = _approved_peer({"replication": "on_demand", "max_streams": 2})
    synced: list[str] = []

    def fake_sync(node_uid, params, **_kwargs):
        synced.append(node_uid)
        return {"synced": 1}

    monkeypatch.setattr(handlers, "_sync_single_peer_catalog", fake_sync)
    monkeypatch.setattr(handlers, "emit_progress", lambda *_a, **_k: None)

    result = handlers._handle_catalog_sync("task-1", {}, {})

    assert on_demand_uid not in synced
    assert full_uid in synced
    assert on_demand_uid not in {row["node_uid"] for row in result["results"]}


def test_explicit_sync_of_an_on_demand_peer_is_skipped(pg_db, monkeypatch):
    del pg_db
    from crate.worker_handlers import federation as handlers

    node_uid = _approved_peer({"replication": "on_demand"})
    monkeypatch.setattr(
        "crate.federation.client.federated_get",
        lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("an on_demand peer must not be fetched")
        ),
    )

    result = handlers._sync_single_peer_catalog(node_uid, {})

    assert result == {"status": "skipped", "reason": "on_demand", "synced": 0}


def test_replication_patch_updates_policy_and_audits(pg_db, test_app):
    del pg_db
    from unittest.mock import patch

    from crate.db.repositories import federation as repo

    node_uid = _approved_peer({"max_streams": 3})

    with patch(
        "crate.db.repositories.tasks.create_task_dedup", return_value="task-sync"
    ) as enqueue:
        response = test_app.patch(
            f"/api/admin/federation/nodes/{node_uid}/replication",
            json={"mode": "on_demand"},
        )
        assert response.status_code == 200
        assert response.json() == {
            "mode": "on_demand",
            "previous_mode": "full",
            "task_id": None,
        }
        enqueue.assert_not_called()
        policy = repo.get_peer(node_uid)["policy_json"]
        assert policy == {"max_streams": 3, "replication": "on_demand"}

        response = test_app.patch(
            f"/api/admin/federation/nodes/{node_uid}/replication",
            json={"mode": "full"},
        )
        assert response.status_code == 200
        assert response.json() == {
            "mode": "full",
            "previous_mode": "on_demand",
            "task_id": "task-sync",
        }
        enqueue.assert_called_once_with(
            "federation_sync_catalog",
            {"node_uid": node_uid},
            dedup_key=f"federation:sync:{node_uid}",
        )

    assert repo.get_peer(node_uid)["policy_json"] == {
        "max_streams": 3,
        "replication": "full",
    }
    events = [
        event
        for event in repo.list_audit_events(node_uid=node_uid)
        if event["event_type"] == "peer.replication_updated"
    ]
    assert len(events) == 2
    metadata = [
        json.loads(e["metadata_json"])
        if isinstance(e["metadata_json"], str)
        else e["metadata_json"]
        for e in events
    ]
    assert {m["mode"] for m in metadata} == {"full", "on_demand"}


def test_replication_patch_rejects_unknown_modes_and_peers(pg_db, test_app):
    del pg_db
    node_uid = _approved_peer()

    bad_mode = test_app.patch(
        f"/api/admin/federation/nodes/{node_uid}/replication",
        json={"mode": "partial"},
    )
    missing = test_app.patch(
        "/api/admin/federation/nodes/00000000-0000-4000-8000-000000000000/replication",
        json={"mode": "full"},
    )

    assert bad_mode.status_code == 422
    assert missing.status_code == 404
