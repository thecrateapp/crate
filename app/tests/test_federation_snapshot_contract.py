"""FED3 owner → receiver contract, end to end through the real routes (R18).

One node plays both roles in one disposable PostgreSQL, as the capacity test
does: it owns the library and approves a peer row, and it also syncs that peer
row as a receiver. The receiver's signed transport (``federated_get`` and the
block client) is bridged to a FastAPI ``TestClient`` mounting the real
federation router, so the snapshot manifest, the block route and the delta
route answer with their real JSON, real tokens, real files and the real
``peer_sync_policy`` over real grants. Only the signature check is replaced
(it is FED1's and tested on its own): the request is attributed to the peer.
"""

from __future__ import annotations

import uuid
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.conftest import approve_federation_node

LOCAL = {
    "node_uid": "33333333-3333-3333-3333-333333333333",
    "active_key_id": "key-local",
    "private_key_ref": "federation/keys/key-local.pem",
}
SNAPSHOT_PATH = "/api/federation/v1/catalog/snapshot"
DELTA_PATH = "/api/federation/v1/catalog/delta"


def _seed_album(pg_db, name: str) -> str:
    uid = str(uuid.uuid4())
    pg_db.upsert_album(
        {
            "artist": "Contract Artist",
            "name": name,
            "path": f"/music/Contract Artist/{name}",
            "track_count": 0,
            "entity_uid": uid,
        }
    )
    return uid


class _BlockClient:
    """The receiver's block client, answering from the TestClient."""

    def __init__(self, client: TestClient):
        self._client = client

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def stream(self, path: str):
        return self._client.stream("GET", path)


@pytest.fixture
def node(pg_db, monkeypatch, tmp_path):
    from crate.api import federation as federation_api
    from crate.db.repositories import federation as federation_repo
    from crate.db.repositories import tasks_mutations, tasks_shared
    from crate.db.tx import transaction_scope
    from crate.federation import snapshot_builder, snapshot_import

    monkeypatch.setenv(
        "CRATE_FEDERATION_CURSOR_SECRET", "contract-test-secret-at-least-32-bytes"
    )
    monkeypatch.setattr(tasks_mutations, "dispatch_task", lambda *_args: None)
    monkeypatch.setattr(tasks_shared, "publish_tasks_surface_signal", lambda: None)
    monkeypatch.setattr(tasks_shared, "_publish_task_transition_signal", lambda _: None)
    for name in ("emit_catalog_sync_completed", "emit_catalog_sync_failed"):
        monkeypatch.setattr(f"crate.federation.events.{name}", lambda *_a, **_k: None)
    monkeypatch.setattr(federation_repo, "get_local_node", lambda: dict(LOCAL))
    monkeypatch.setattr(snapshot_builder, "snapshot_root", lambda: tmp_path)

    peer_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, peer_uid)
    federation_repo.upsert_peer_grant(
        node_uid=peer_uid,
        principal_selector=f"peer:{peer_uid}",
        capabilities_json=["catalog.sync", "catalog.metadata.genres"],
    )

    async def signed_as_peer(_request, body_bytes=None):
        del body_bytes
        return federation_repo.get_peer(peer_uid)

    monkeypatch.setattr(federation_api, "_require_signed_node_request", signed_as_peer)
    app = FastAPI()
    app.include_router(federation_api.router)
    client = TestClient(app)
    calls: list[tuple[str, int, dict]] = []

    def federated_get(**kwargs):
        response = client.get(kwargs["path"])
        try:
            body = response.json()
        except ValueError:
            body = {}
        calls.append((kwargs["path"], response.status_code, body))
        return response

    monkeypatch.setattr("crate.federation.client.federated_get", federated_get)
    monkeypatch.setattr(
        snapshot_import, "_block_client", lambda *_args: _BlockClient(client)
    )
    return {"uid": peer_uid, "calls": calls}


def _items(node_uid: str) -> dict[str, dict]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        rows = session.execute(
            text(
                "SELECT remote_entity_uid, title, deleted_at "
                "FROM federation_catalog_items WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": node_uid},
        ).mappings()
        return {row["remote_entity_uid"]: dict(row) for row in rows}


def test_snapshot_bootstrap_and_catch_up_against_the_real_routes(pg_db, node):
    from crate.db.jobs.federation_catalog_changes import (
        publish_pending_catalog_changes,
    )
    from crate.db.queries.federation_snapshot_import import get_snapshot_import
    from crate.federation.snapshot_builder import refresh_catalog_snapshots
    from crate.worker_handlers import federation as handlers

    pg_db.upsert_artist({"name": "Contract Artist"})
    before = [_seed_album(pg_db, f"Before {i}") for i in range(3)]
    publish_pending_catalog_changes()
    refreshed = refresh_catalog_snapshots()
    assert len(refreshed["built"]) == 1, refreshed
    # Committed after the watermark: only the catch-up delta can bring it.
    after = _seed_album(pg_db, "After the snapshot")
    publish_pending_catalog_changes()

    result = handlers._sync_single_peer_catalog(node["uid"], {})

    assert result["status"] == "completed", result
    assert result["mode"] == "snapshot"
    routes = [(urlsplit(path).path, status) for path, status, _ in node["calls"]]
    assert routes == [(SNAPSHOT_PATH, 200), (DELTA_PATH, 200)]
    manifest = node["calls"][0][2]
    assert manifest["scope_digest"] == refreshed["built"][0]
    delta_query = parse_qs(urlsplit(node["calls"][1][0]).query)
    assert delta_query["cursor"] == [manifest["delta_cursor"]]
    imported = get_snapshot_import(node["uid"], manifest["generation_uid"])
    assert imported["status"] == "published"
    items = _items(node["uid"])
    for uid in [*before, after]:
        assert uid in items and items[uid]["deleted_at"] is None
    assert result["delta_synced"] >= 1
