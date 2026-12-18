"""FED7: owner-side GET /catalog/integrity and /catalog/integrity/buckets."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from crate.api import federation
from crate.db.jobs import federation_catalog_digests as digests
from crate.db.jobs.federation_catalog_changes import publish_pending_catalog_changes
from crate.db.queries.federation_manifest import list_federation_manifest_rows
from crate.db.tx import transaction_scope
from crate.federation.catalog_scope import catalog_scope_digest, catalog_policy_params
from crate.federation.contracts import CAPABILITIES, CAPABILITY_ENDPOINTS
from crate.federation.integrity import INTEGRITY_CONTRACT
from crate.federation.integrity_builder import (
    build_catalog_digest_set,
    iter_bucket_manifest_items,
)
from crate.db.jobs.federation_catalog_snapshots import snapshot_read_session

OPEN: dict = {}
DIGEST = catalog_scope_digest(OPEN)


class _World:
    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.policies: dict[str, dict | None] = {}
        self.enqueued: list[tuple] = []
        self.denied: list[str] = []
        monkeypatch.setattr(
            federation,
            "peer_sync_policy",
            lambda peer: (
                None
                if self.policies.get(peer["node_uid"]) is None
                else (self.policies[peer["node_uid"]], True)
            ),
        )

        def deny(peer, capability, **_kw):
            self.denied.append(capability)
            raise HTTPException(status_code=403, detail="capability_denied")

        monkeypatch.setattr(federation, "_require_capability", deny)
        monkeypatch.setattr(
            federation,
            "create_task_dedup",
            lambda *args, **kwargs: self.enqueued.append((args, kwargs)),
        )

    def as_peer(self, uid: str = "p1", policy: dict | None = OPEN) -> None:
        self.policies[uid] = policy

        async def peer(_request):
            return {"node_uid": uid}

        self.monkeypatch.setattr(federation, "_require_signed_node_request", peer)


@pytest.fixture
def world(monkeypatch):
    return _World(monkeypatch)


def _seed(pg_db, albums=6, tracks=40, zero_uids=0) -> None:
    pg_db.upsert_artist({"name": "Integrity Artist"})
    ids = []
    for i in range(albums):
        ids.append(
            pg_db.upsert_album(
                {
                    "artist": "Integrity Artist",
                    "name": f"Album {i}",
                    "path": f"/music/Integrity Artist/Album {i}",
                    "track_count": 0,
                    "entity_uid": str(uuid.uuid4()),
                }
            )
        )
    for t in range(tracks):
        pg_db.upsert_track(
            {
                "album_id": ids[t % albums],
                "artist": "Integrity Artist",
                "album": f"Album {t % albums}",
                "filename": f"t{t}.flac",
                "title": f"Song {t}",
                "path": f"/music/Integrity Artist/Album {t % albums}/t{t}.flac",
                "duration": 100.0,
                "format": "flac",
                "track_number": t,
                "entity_uid": (
                    f"0{t:07x}-0000-4000-8000-000000000000"
                    if t < zero_uids
                    else str(uuid.uuid4())
                ),
            }
        )
    publish_pending_catalog_changes()


def _integrity():
    return asyncio.run(federation.catalog_integrity(SimpleNamespace(headers={})))


def _buckets(ids: str, scope_digest: str = DIGEST):
    return asyncio.run(
        federation.catalog_integrity_buckets(
            SimpleNamespace(headers={}), scope_digest=scope_digest, ids=ids
        )
    )


def _body(response) -> dict:
    return json.loads(response.body)


def test_integrity_pending_queues_build(pg_db, world):
    world.as_peer()
    response = _integrity()
    assert response.status_code == 404
    assert _body(response)["code"] == "integrity_pending"
    assert world.enqueued == [
        (
            ("federation_build_catalog_digests", {}),
            {"dedup_key": "federation_build_catalog_digests"},
        )
    ]
    row = digests.get_digest_set(DIGEST)
    assert row["requested_at"] is not None
    assert row["built_at"] is None


def test_integrity_serves_fresh_set_and_refuses_stale(pg_db, world):
    _seed(pg_db)
    world.as_peer()
    row = build_catalog_digest_set(OPEN, True)
    response = _integrity()
    assert response.status_code == 200
    body = _body(response)
    assert set(body) == {
        "contract",
        "scope_digest",
        "watermark",
        "built_at",
        "total_items",
        "prefix_lens",
        "buckets",
        "outbox_pending",
    }
    assert body["outbox_pending"] is False
    assert body["contract"] == INTEGRITY_CONTRACT
    assert body["scope_digest"] == DIGEST
    assert body["watermark"] == row["watermark"]
    assert body["total_items"] == row["total_items"]
    assert body["buckets"] == row["buckets_json"]
    assert body["prefix_lens"] == row["prefix_json"]
    assert world.enqueued == []

    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE federation_catalog_digest_sets "
                "SET built_at = :t WHERE scope_digest = :d"
            ),
            {"t": datetime.now(timezone.utc) - timedelta(minutes=61), "d": DIGEST},
        )
    stale = _integrity()
    assert stale.status_code == 404
    assert _body(stale)["code"] == "integrity_pending"
    assert len(world.enqueued) == 1


def test_integrity_requested_never_built_is_missing(pg_db, world):
    world.as_peer()
    digests.request_digest_set(DIGEST)
    assert _integrity().status_code == 404
    assert _integrity().status_code == 404
    assert len(world.enqueued) == 2


def test_integrity_denied_without_sync_grant(pg_db, world):
    world.as_peer("p1", None)
    with pytest.raises(HTTPException) as exc:
        _integrity()
    assert exc.value.status_code == 403
    assert world.denied == ["catalog.sync"]
    with pytest.raises(HTTPException) as exc:
        _buckets("track:0")
    assert exc.value.status_code == 403
    assert world.denied == ["catalog.sync", "catalog.sync"]


def _manifest_items(entity_type: str, prefix: str) -> list[dict]:
    with snapshot_read_session() as session:
        rows = list_federation_manifest_rows(
            after_entity_type="",
            after_entity_uid="",
            limit=10_000,
            policy_params=catalog_policy_params(OPEN),
            session=session,
        )
    return [
        r
        for r in rows
        if r["entity_type"] == entity_type
        and str(r["remote_entity_uid"]).startswith(prefix)
    ]


def test_bucket_route_returns_items_and_digest(pg_db, world):
    _seed(pg_db)
    world.as_peer()
    row = build_catalog_digest_set(OPEN, True)
    track_ids = [b for b in row["buckets_json"] if b.startswith("track:")]
    bucket_id = track_ids[0]
    prefix = bucket_id.split(":", 1)[1]
    response = _buckets(f"{bucket_id},album:ffff")
    assert response.status_code == 200
    body = _body(response)
    assert body["contract"] == INTEGRITY_CONTRACT
    assert body["scope_digest"] == DIGEST
    assert body["watermark"] == row["watermark"]
    served = body["buckets"][bucket_id]
    assert served["digest"] == row["buckets_json"][bucket_id]
    expected = _manifest_items("track", prefix)
    assert expected
    assert [i["remote_entity_uid"] for i in served["items"]] == [
        str(r["remote_entity_uid"]) for r in expected
    ]
    assert body["buckets"]["album:ffff"] == {"digest": None, "items": []}


def test_iter_bucket_manifest_items_pages_in_order(pg_db):
    _seed(pg_db, zero_uids=7)
    with snapshot_read_session() as session:
        items = list(
            iter_bucket_manifest_items(
                OPEN,
                True,
                entity_type="track",
                prefix="0",
                session=session,
                page_size=3,
            )
        )
        wide = list(
            iter_bucket_manifest_items(
                OPEN, True, entity_type="track", prefix="0", session=session
            )
        )
    assert len(items) >= 7 > 3
    assert items == wide
    uids = [i["remote_entity_uid"] for i in items]
    assert uids == sorted(uids)
    assert all(u.startswith("0") for u in uids)


def test_bucket_route_caps_response_and_stops_reading(pg_db, world, monkeypatch):
    _seed(pg_db, zero_uids=7)
    world.as_peer()
    monkeypatch.setattr(federation, "MAX_BUCKET_RESPONSE_ITEMS", 5)
    read = []
    real = federation.iter_bucket_manifest_items

    def spy(*args, **kwargs):
        for item in real(*args, **kwargs):
            read.append(item)
            yield item

    monkeypatch.setattr(federation, "iter_bucket_manifest_items", spy)
    response = _buckets("track:0,track:1,track:2,track:3")
    assert response.status_code == 413
    assert _body(response)["code"] == "bucket_response_too_large"
    assert len(read) == 6  # stopped at cap + 1, not the whole catalogue

    read.clear()
    monkeypatch.setattr(federation, "MAX_BUCKET_RESPONSE_ITEMS", 4096)
    assert _buckets("track:0").status_code == 200


def test_bucket_route_validates_ids(pg_db, world):
    world.as_peer()
    too_many = ",".join(f"track:{i:02x}" for i in range(17))
    for bad in (too_many, "genre:00", "track:0a,track:0a", "track:xyz", "", "track:"):
        response = _buckets(bad)
        assert response.status_code == 400, bad
        assert _body(response)["code"] == "invalid_bucket_ids"


def test_bucket_route_scope_changed(pg_db, world):
    world.as_peer()
    response = _buckets("track:0a", scope_digest="stale" + DIGEST[5:])
    assert response.status_code == 410
    assert _body(response)["code"] == "integrity_scope_changed"


def test_integrity_serves_outbox_pending(pg_db, world):
    """Ruling P9: the set says when unpublished changes are in it."""
    _seed(pg_db)
    world.as_peer()
    pg_db.upsert_artist({"name": "Unpublished Artist"})
    row = build_catalog_digest_set(OPEN, True)
    assert row["outbox_pending"] is True
    body = _body(_integrity())
    assert body["outbox_pending"] is True
    assert body["contract"] == INTEGRITY_CONTRACT


def test_bucket_route_requires_scope_digest(pg_db, world):
    world.as_peer()
    response = _buckets("track:0a", scope_digest="")
    assert response.status_code == 400
    assert _body(response)["code"] == "missing_scope_digest"


def test_bucket_route_signed_round_trip(pg_db, world, monkeypatch):
    """A really signed GET with ':' and ',' in the query verifies and is served."""
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from crate.federation import abuse, client as federation_client
    from crate.federation.integrity_check import bucket_request_path

    peer_uid = str(uuid.uuid4())
    private_key = Ed25519PrivateKey.generate()
    public_b64 = base64.b64encode(
        private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
    ).decode()
    peer = {
        "node_uid": peer_uid,
        "trust_state": "approved",
        "disabled_at": None,
        "public_keys_json": [
            {"key_id": "key-peer", "public_key": public_b64, "status": "active"}
        ],
    }
    world.policies[peer_uid] = OPEN
    # Only peer lookup and nonce storage are stubbed; the signature is real.
    monkeypatch.setattr(
        federation.repo, "get_peer", lambda uid: peer if uid == peer_uid else None
    )
    monkeypatch.setattr(
        federation.trust_repo, "get_peer_verification_key", lambda *_a: None
    )
    monkeypatch.setattr(
        federation.trust_repo, "list_peer_verification_keys", lambda _uid: []
    )
    monkeypatch.setattr(federation, "_request_redis", lambda _request: None)
    nonces: list[str] = []
    monkeypatch.setattr(
        abuse,
        "check_and_record_nonce",
        lambda _redis, nonce, _node: nonce not in nonces and not nonces.append(nonce),
    )
    monkeypatch.setattr(federation_client, "load_private_key", lambda _id: private_key)

    _seed(pg_db)
    row = build_catalog_digest_set(OPEN, True)
    ids = ["track:3fa", "album:0c"]
    path = bucket_request_path(DIGEST, ids)
    assert "ids=track:3fa,album:0c" in path

    app = FastAPI()
    app.include_router(federation.router)
    client = TestClient(app)

    def signed(target: str) -> dict[str, str]:
        return federation_client.build_signed_headers(
            method="GET",
            url=f"http://testserver{target}",
            node_id=peer_uid,
            key_id="key-peer",
            private_key_ref="federation/keys/key-peer.pem",
        )

    response = client.get(path, headers=signed(path))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["contract"] == INTEGRITY_CONTRACT
    assert body["scope_digest"] == DIGEST
    assert set(body["buckets"]) == set(ids)
    assert body["watermark"] == row["watermark"]

    # The same headers on another query fail: the query is really signed.
    other = bucket_request_path(DIGEST, ["track:3fb", "album:0c"])
    tampered = client.get(other, headers=signed(path))
    assert tampered.status_code == 401
    assert tampered.json()["detail"] == "Invalid signature"


def test_capability_maps_both_routes():
    assert "catalog.integrity" in CAPABILITIES
    assert CAPABILITY_ENDPOINTS["catalog.integrity"] == (
        ("GET", "/api/federation/v1/catalog/integrity"),
        ("GET", "/api/federation/v1/catalog/integrity/buckets"),
    )
