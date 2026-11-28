"""FED3: owner-side GET /catalog/snapshot and /catalog/snapshot/blocks/{g}/{i}."""

from __future__ import annotations

import asyncio
import json
import shutil
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from crate.api import federation
from crate.federation import snapshot_builder
from crate.federation.catalog import decode_catalog_cursor
from crate.federation.catalog_scope import catalog_scope_digest
from crate.federation.snapshot_builder import build_catalog_snapshot, snapshot_root
from crate.federation.snapshot_format import (
    SNAPSHOT_CONTRACT,
    block_digest,
    decode_block,
    decode_snapshot_token,
    encode_snapshot_token,
)

OPEN: dict = {}
NARROW: dict = {"catalog_filter": {"deny_entity_uids": [str(uuid.uuid4())]}}


def _seed(pg_db, count: int = 3) -> None:
    pg_db.upsert_artist({"name": "Snap Api Artist"})
    for i in range(count):
        pg_db.upsert_album(
            {
                "artist": "Snap Api Artist",
                "name": f"Api Album {i:02d}",
                "path": f"/music/Snap Api Artist/Api Album {i:02d}",
                "track_count": 0,
                "entity_uid": str(uuid.uuid4()),
            }
        )


class _World:
    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.policies: dict[str, dict | None] = {}
        self.enqueued: list[tuple] = []
        monkeypatch.setattr(
            federation,
            "peer_sync_policy",
            lambda peer: (
                None
                if self.policies.get(peer["node_uid"]) is None
                else (self.policies[peer["node_uid"]], False)
            ),
        )

        def deny(peer, capability, **_kw):
            raise HTTPException(status_code=403, detail="capability_denied")

        monkeypatch.setattr(federation, "_require_capability", deny)
        monkeypatch.setattr(federation, "_local_node_uid", lambda: "owner")
        monkeypatch.setattr(
            federation,
            "create_task_dedup",
            lambda *args, **kwargs: self.enqueued.append((args, kwargs)),
        )

    def as_peer(self, uid: str) -> None:
        async def peer(_request):
            return {"node_uid": uid}

        self.monkeypatch.setattr(federation, "_require_signed_node_request", peer)


@pytest.fixture
def world(monkeypatch):
    return _World(monkeypatch)


def _request(**headers: str):
    return SimpleNamespace(headers=headers)


def _manifest(**headers: str):
    return asyncio.run(federation.catalog_snapshot(_request(**headers)))


def _block(generation_uid: str, index: int, token: str):
    return asyncio.run(
        federation.catalog_snapshot_block(
            generation_uid, index, _request(), token=token
        )
    )


def _body(response) -> dict:
    return json.loads(response.body)


def _ready(world, uid: str = "p1", policy: dict | None = OPEN):
    world.policies[uid] = policy
    world.as_peer(uid)
    return build_catalog_snapshot(policy or OPEN, False, block_items=2)


def test_manifest_lists_blocks_with_tokens_and_delta_cursor(pg_db, world):
    _seed(pg_db)
    row = _ready(world)
    response = _manifest()
    assert response.status_code == 200
    assert response.headers["etag"] == f'"{row["generation_uid"]}"'
    body = _body(response)
    assert body["contract"] == SNAPSHOT_CONTRACT
    assert body["schema_version"] == 1
    assert body["sender"] == {"node_uid": "owner"}
    assert body["generation_uid"] == row["generation_uid"]
    assert body["scope_digest"] == catalog_scope_digest(OPEN)
    assert body["total_items"] == row["total_items"]
    assert body["block_items"] == 2
    assert body["watermark"] == row["watermark"]
    assert body["created_at"]
    assert [b["index"] for b in body["blocks"]] == list(range(len(row["blocks"])))
    assert len(body["blocks"]) >= 2
    for meta, served in zip(row["blocks"], body["blocks"], strict=True):
        assert served["sha256"] == meta["sha256"]
        assert served["bytes"] == meta["bytes"]
        assert served["items"] == meta["items"]
        claims = decode_snapshot_token(served["token"], peer_uid="p1")
        assert claims["generation_uid"] == row["generation_uid"]
        assert claims["scope_digest"] == body["scope_digest"]
    cursor = decode_catalog_cursor(body["delta_cursor"], peer_uid="p1")
    assert cursor["mode"] == "delta"
    assert cursor["position"]["sequence"] == row["watermark"]
    assert cursor["position"]["policy_digest"] == body["scope_digest"]


def test_manifest_denied_grant_is_403(pg_db, world):
    world.policies["p1"] = None
    world.as_peer("p1")
    with pytest.raises(HTTPException) as exc:
        _manifest()
    assert exc.value.status_code == 403


def test_manifest_pending_enqueues_and_never_builds(pg_db, world, monkeypatch):
    def boom(*_a, **_kw):
        raise AssertionError("a request must never build a snapshot")

    monkeypatch.setattr(snapshot_builder, "build_catalog_snapshot", boom)
    world.policies["p1"] = OPEN
    world.as_peer("p1")
    response = _manifest()
    assert response.status_code == 404
    assert _body(response)["code"] == "snapshot_pending"
    assert world.enqueued == [
        (
            ("federation_build_catalog_snapshots", {}),
            {"dedup_key": "schedule:federation_build_catalog_snapshots"},
        )
    ]


def test_manifest_behind_the_retention_floor_is_pending(pg_db, world, monkeypatch):
    """M3: a generation whose watermark fell below the change-retention floor
    can no longer catch up with deltas, so it is not offered: the route
    answers snapshot_pending and queues the rebuild instead."""
    _seed(pg_db)
    row = _ready(world)
    # /catalog/delta answers 410 for a cursor below floor - 1.
    monkeypatch.setattr(
        federation, "catalog_retention_floor", lambda: int(row["watermark"]) + 2
    )
    response = _manifest()
    assert response.status_code == 404
    assert _body(response)["code"] == "snapshot_pending"
    assert [args for args, _ in world.enqueued] == [
        ("federation_build_catalog_snapshots", {})
    ]

    monkeypatch.setattr(
        federation, "catalog_retention_floor", lambda: int(row["watermark"]) + 1
    )
    world.enqueued.clear()
    assert _manifest().status_code == 200
    assert world.enqueued == []


def test_manifest_304_on_same_generation(pg_db, world):
    _seed(pg_db)
    row = _ready(world)
    etag = f'"{row["generation_uid"]}"'
    response = _manifest(**{"if-none-match": etag})
    assert response.status_code == 304
    assert response.headers["etag"] == etag
    assert not response.body
    assert _manifest(**{"if-none-match": '"other"'}).status_code == 200


def test_block_served_matches_digest(pg_db, world):
    _seed(pg_db)
    row = _ready(world)
    served = _body(_manifest())["blocks"]
    items = 0
    for meta in served:
        response = _block(row["generation_uid"], meta["index"], meta["token"])
        assert response.media_type == "application/gzip"
        data = open(response.path, "rb").read()
        assert block_digest(data) == meta["sha256"]
        assert int(response.headers["content-length"]) == meta["bytes"]
        items += len(decode_block(data))
    assert items == row["total_items"]


def test_block_rejects_token_for_other_peer(pg_db, world):
    _seed(pg_db)
    row = _ready(world)
    token = _body(_manifest())["blocks"][0]["token"]
    world.policies["p2"] = OPEN
    world.as_peer("p2")
    with pytest.raises(HTTPException) as exc:
        _block(row["generation_uid"], 0, token)
    assert exc.value.status_code == 403


def test_block_rejects_token_for_other_generation_and_garbage(pg_db, world):
    _seed(pg_db)
    row = _ready(world)
    token = _body(_manifest())["blocks"][0]["token"]
    for generation, tok in ((str(uuid.uuid4()), token), (row["generation_uid"], "x")):
        with pytest.raises(HTTPException) as exc:
            _block(generation, 0, tok)
        assert exc.value.status_code == 403


def test_block_rejects_token_after_scope_change(pg_db, world):
    _seed(pg_db)
    row = _ready(world)
    token = _body(_manifest())["blocks"][0]["token"]
    world.policies["p1"] = NARROW
    response = _block(row["generation_uid"], 0, token)
    assert response.status_code == 410
    assert _body(response)["code"] == "snapshot_scope_changed"


def test_block_retired_generation_is_gone(pg_db, world):
    _seed(pg_db)
    row = _ready(world)
    token = _body(_manifest())["blocks"][0]["token"]
    from crate.db.tx import transaction_scope
    from sqlalchemy import text

    with transaction_scope() as session:
        session.execute(
            text(
                "DELETE FROM federation_catalog_snapshots "
                "WHERE generation_uid = CAST(:g AS uuid)"
            ),
            {"g": row["generation_uid"]},
        )
    response = _block(row["generation_uid"], 0, token)
    assert response.status_code == 410
    assert _body(response)["code"] == "snapshot_retired"


def test_block_missing_file_and_bad_index_are_gone(pg_db, world):
    _seed(pg_db)
    row = _ready(world)
    token = _body(_manifest())["blocks"][0]["token"]
    out_of_range = _block(row["generation_uid"], 99, token)
    assert out_of_range.status_code == 410
    assert _body(out_of_range)["code"] == "snapshot_retired"
    shutil.rmtree(snapshot_root() / row["storage_dir"])
    missing = _block(row["generation_uid"], 0, token)
    assert missing.status_code == 410
    assert _body(missing)["code"] == "snapshot_retired"


def test_expired_token_is_403(pg_db, world):
    _seed(pg_db)
    row = _ready(world)
    token = encode_snapshot_token(
        peer_uid="p1",
        scope_digest=row["scope_digest"],
        generation_uid=row["generation_uid"],
        expires_at=1,
    )
    with pytest.raises(HTTPException) as exc:
        _block(row["generation_uid"], 0, token)
    assert exc.value.status_code == 403
