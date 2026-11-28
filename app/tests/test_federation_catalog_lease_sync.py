"""FED4.3: the catalog sync task renews and revokes the per-peer metadata lease.

The fake owner is a monkeypatched ``federated_get`` (snapshot, manifest and
delta routes) plus a monkeypatched ``download_block``; the receiver side
(fence, cursor, lease, replica rows) is real PostgreSQL.

Only the lease state is asserted here, through ``lease_valid_sql`` on the
cursor row: the read paths start honouring it in FED4 Task 5.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest
from sqlalchemy import text

from crate.federation.snapshot_format import block_digest, encode_block
from tests.conftest import approve_federation_node

LOCAL = {
    "node_uid": "22222222-2222-2222-2222-222222222222",
    "active_key_id": "key-local",
    "private_key_ref": "federation/keys/key-local.pem",
}
SNAPSHOT_PATH = "/api/federation/v1/catalog/snapshot"
MANIFEST_PATH = "/api/federation/v1/catalog/manifest"
DELTA_PATH = "/api/federation/v1/catalog/delta"
DELTA_NEXT = "delta-next-" + "y" * 48


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None):
        self.status_code = status_code
        self.payload = payload or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


def _artist(uid: str) -> dict:
    return {"entity_type": "artist", "remote_entity_uid": uid, "title": uid}


def _snapshot(blocks: list[list[dict]], *, watermark: int = 100):
    generation_uid = str(uuid.uuid4())
    encoded = [encode_block(items) for items in blocks]
    manifest = {
        "contract": "crate.federation.snapshot/1",
        "schema_version": 1,
        "sender": {"node_uid": str(uuid.uuid4())},
        "scope_digest": "scope-digest",
        "generation_uid": generation_uid,
        "watermark": watermark,
        "created_at": "2026-11-27T10:00:00+00:00",
        "total_items": sum(len(items) for items in blocks),
        "block_items": 5000,
        "delta_cursor": f"delta-cursor-{watermark}-" + "x" * 48,
        "blocks": [
            {
                "index": index,
                "items": len(items),
                "bytes": len(data),
                "sha256": block_digest(data),
                "token": f"secret-token-{index}",
            }
            for index, (items, data) in enumerate(zip(blocks, encoded, strict=True))
        ],
    }
    return manifest, dict(enumerate(encoded))


def _manifest_page(uid: str, *, sequence: int = 50) -> FakeResponse:
    return FakeResponse(
        200,
        {
            "revision": "rev-1",
            "items": [{"entity_type": "artist", "entity_uid": uid, "title": uid}],
            "has_more": False,
            "snapshot_cursor": "manifest-snapshot-" + "z" * 48,
            "snapshot_sequence": sequence,
        },
    )


def _empty_delta() -> FakeResponse:
    return FakeResponse(
        200,
        {
            "items": [],
            "next_cursor": DELTA_NEXT,
            "scanned_sequence": 10_000,
            "has_more": False,
        },
    )


@pytest.fixture
def owner(pg_db, monkeypatch):
    """A real receiver peer row plus a scripted fake owner."""
    del pg_db
    from crate.db.repositories import tasks_mutations, tasks_shared
    from crate.db.tx import transaction_scope
    from crate.federation import search_fanout, snapshot_import
    from crate.worker_handlers import federation as handlers

    monkeypatch.setattr(tasks_mutations, "dispatch_task", lambda *args: None)
    monkeypatch.setattr(tasks_shared, "publish_tasks_surface_signal", lambda: None)
    monkeypatch.setattr(tasks_shared, "_publish_task_transition_signal", lambda _: None)
    for name in ("emit_catalog_sync_completed", "emit_catalog_sync_failed"):
        monkeypatch.setattr(f"crate.federation.events.{name}", lambda *_a, **_k: None)
    monkeypatch.setattr(handlers.repo, "get_local_node", lambda: dict(LOCAL))

    node_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, node_uid)

    state = SimpleNamespace(
        uid=node_uid,
        snapshot=[],
        manifest=[],
        delta=[],  # default: an empty page
        blocks={},
        paths=[],
        forgotten=[],
        source_events=[],
        now=None,  # None: the real clock
    )

    def answer(queue: list, route: str):
        assert queue, f"unexpected request to {route}"
        reply = queue.pop(0)
        if callable(reply):
            reply = reply()
        if isinstance(reply, Exception):
            raise reply
        return reply

    def federated_get(**kwargs):
        path = kwargs["path"]
        state.paths.append(path)
        route = urlsplit(path).path
        if route == SNAPSHOT_PATH:
            return answer(state.snapshot, route)
        if route == MANIFEST_PATH:
            return answer(state.manifest, route)
        if route == DELTA_PATH:
            if state.delta:
                return answer(state.delta, route)
            return _empty_delta()
        raise AssertionError(f"unexpected path {path}")

    def download_block(peer, local_node, block, *, generation_uid):
        del peer, local_node
        return state.blocks[generation_uid][int(block["index"])]

    def forget(uid: str) -> int:
        state.forgotten.append(uid)
        return 0

    monkeypatch.setattr("crate.federation.client.federated_get", federated_get)
    monkeypatch.setattr(snapshot_import, "download_block", download_block)
    monkeypatch.setattr(snapshot_import, "_sleep", lambda _s: None)
    monkeypatch.setattr(search_fanout, "forget_peer_search_cache", forget)
    monkeypatch.setattr(
        "crate.federation.events.emit_global_catalog_source_changed",
        lambda **kwargs: state.source_events.append(kwargs),
    )
    monkeypatch.setattr(handlers, "_now", lambda: state.now or datetime.now(UTC))

    def serve(manifest, encoded):
        state.blocks[manifest["generation_uid"]] = encoded
        state.snapshot.append(FakeResponse(200, manifest))

    def publish(uids=("a-1", "a-2", "a-3")):
        manifest, encoded = _snapshot([[_artist(uid) for uid in uids]])
        serve(manifest, encoded)
        result = sync()
        assert result["status"] == "completed", result
        assert result["mode"] == "snapshot"
        state.paths.clear()

    def sync(**params):
        return handlers._sync_single_peer_catalog(node_uid, params)

    state.serve = serve
    state.publish = publish
    state.sync = sync
    return state


def _lease(node_uid: str) -> dict:
    from crate.db.tx import read_scope
    from crate.federation.leases import lease_valid_sql

    with read_scope() as session:
        return dict(
            session.execute(
                text(
                    "SELECT c.lease_expires_at, c.lease_revoked_at, c.retry_after, "
                    "c.consecutive_failures, c.last_error, "
                    "EXTRACT(EPOCH FROM c.retry_after - NOW()) AS retry_in_s, "
                    f"{lease_valid_sql('c')} AS valid "
                    "FROM federation_catalog_cursors c "
                    "WHERE c.node_uid = CAST(:uid AS uuid)"
                ),
                {"uid": node_uid},
            )
            .mappings()
            .one()
        )


def _set_lease(node_uid: str, *, expires_at_sql: str) -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE federation_catalog_cursors "
                f"SET lease_expires_at = {expires_at_sql} "
                "WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": node_uid},
        )


def _cursor_sql(node_uid: str, assignment: str) -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                f"UPDATE federation_catalog_cursors SET {assignment} "
                "WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": node_uid},
        )


def _audit(node_uid: str) -> list[dict]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        return [
            dict(row)
            for row in session.execute(
                text(
                    "SELECT event_type, status, metadata_json "
                    "FROM federation_audit_events "
                    "WHERE node_uid = CAST(:uid AS uuid) "
                    "AND event_type LIKE 'peer.catalog_access_%' ORDER BY id"
                ),
                {"uid": node_uid},
            ).mappings()
        ]


def _live_items(node_uid: str) -> set[str]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        return set(
            session.execute(
                text(
                    "SELECT remote_entity_uid FROM federation_catalog_items "
                    "WHERE node_uid = CAST(:uid AS uuid) AND deleted_at IS NULL"
                ),
                {"uid": node_uid},
            ).scalars()
        )


def _routes(paths: list[str]) -> list[str]:
    return [urlsplit(path).path for path in paths]


@pytest.fixture
def renewals(monkeypatch):
    """Record every lease renewal the sync task makes and whether it wrote."""
    from crate.db.repositories import federation_catalog

    calls: list[bool] = []
    real = federation_catalog.renew_catalog_lease

    def spy(node_uid, **kwargs):
        wrote = real(node_uid, **kwargs)
        calls.append(wrote)
        return wrote

    monkeypatch.setattr(federation_catalog, "renew_catalog_lease", spy)
    return calls


# ── Renewal ───────────────────────────────────────────────────────────────


def test_successful_poll_renews_only_at_half_life(owner, renewals):
    owner.publish()
    _set_lease(owner.uid, expires_at_sql="NULL")
    renewals.clear()
    start = datetime.now(UTC)

    owner.now = start
    assert owner.sync()["status"] == "completed"
    assert _lease(owner.uid)["lease_expires_at"] == start + timedelta(hours=24)

    owner.now = start + timedelta(minutes=2)
    assert owner.sync()["status"] == "completed"
    assert _lease(owner.uid)["lease_expires_at"] == start + timedelta(hours=24)
    # One renewal call per poll, not per page; only the first one wrote.
    assert renewals == ["renewed", None]

    owner.now = start + timedelta(hours=13)
    assert owner.sync()["status"] == "completed"
    assert renewals == ["renewed", None, "renewed"]
    lease = _lease(owner.uid)
    assert lease["lease_expires_at"] == start + timedelta(hours=37)
    assert lease["lease_revoked_at"] is None
    assert lease["valid"] is True


def test_snapshot_publish_and_manifest_bootstrap_start_a_lease(owner):
    from crate.db.tx import transaction_scope

    owner.now = datetime.now(UTC)
    owner.publish()
    lease = _lease(owner.uid)
    assert lease["lease_expires_at"] == owner.now + timedelta(hours=24)
    assert lease["valid"] is True

    other = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, other)
    owner.snapshot.append(FakeResponse(404, {"detail": "Not Found"}))
    owner.manifest.append(_manifest_page("legacy-artist"))
    from crate.worker_handlers import federation as handlers

    result = handlers._sync_single_peer_catalog(other, {})

    assert result["status"] == "completed"
    assert _routes(owner.paths) == [SNAPSHOT_PATH, MANIFEST_PATH, DELTA_PATH]
    lease = _lease(other)
    assert lease["lease_expires_at"] == owner.now + timedelta(hours=24)
    assert lease["lease_revoked_at"] is None
    assert lease["valid"] is True


def test_snapshot_publish_renews_even_when_the_catch_up_fails(owner):
    owner.now = datetime.now(UTC)
    manifest, encoded = _snapshot([[_artist("a-1")]])
    owner.serve(manifest, encoded)
    owner.delta.append(FakeResponse(503, {"detail": "busy"}))

    result = owner.sync()

    assert result["status"] == "failed"
    assert result["phase"] == "catch_up_deltas"
    assert _lease(owner.uid)["lease_expires_at"] == owner.now + timedelta(hours=24)


# ── Revocation ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("status", [401, 403])
def test_revocation_hides_rows_at_next_poll_and_keeps_them(owner, status):
    owner.publish()
    owner.delta.append(FakeResponse(status, {"detail": "secret body text"}))

    result = owner.sync()

    assert result == {"status": "revoked", "http_status": status, "synced": 0}
    assert "secret body text" not in repr(result)
    lease = _lease(owner.uid)
    assert lease["lease_revoked_at"] is not None
    assert lease["valid"] is False
    # Revocation is not a failure (no error, no failure count), but it backs
    # off the next scheduled poll (F8).
    assert lease["retry_after"] is not None
    assert lease["consecutive_failures"] == 0
    assert lease["last_error"] is None
    # Rows are kept, untouched (FED-D7: expiry and revocation never delete).
    assert _live_items(owner.uid) == {"a-1", "a-2", "a-3"}
    assert owner.forgotten == [owner.uid]


def test_still_revoked_owner_is_revoked_once(owner):
    owner.publish()
    denied = FakeResponse(403, {"detail": "capability_denied"})
    owner.delta.extend([denied, denied])

    assert owner.sync()["status"] == "revoked"
    first = _lease(owner.uid)["lease_revoked_at"]
    assert first is not None

    result = owner.sync(ignore_backoff=True)

    # Still revoked: same result, but no second write and no second forget.
    assert result == {"status": "revoked", "http_status": 403, "synced": 0}
    assert _lease(owner.uid)["lease_revoked_at"] == first
    assert owner.forgotten == [owner.uid]


def test_revocation_in_a_superseded_session_is_fenced(owner):
    from crate.db.repositories.federation_catalog_fence import (
        begin_catalog_sync_session,
    )

    owner.publish()

    def superseded_then_denied():
        # A newer run starts after this run's request went out.
        begin_catalog_sync_session(owner.uid)
        return FakeResponse(403, {"detail": "capability_denied"})

    owner.delta.append(superseded_then_denied)

    result = owner.sync()

    assert result["status"] == "fenced"
    lease = _lease(owner.uid)
    assert lease["lease_revoked_at"] is None
    assert lease["valid"] is True
    assert owner.forgotten == []


def test_regrant_restores_visibility_without_bootstrap(owner):
    owner.publish()
    owner.delta.append(FakeResponse(403, {"detail": "capability_denied"}))
    assert owner.sync()["status"] == "revoked"
    assert _lease(owner.uid)["valid"] is False

    # F8: a scheduled run waits out the revocation backoff; "sync now"
    # (ignore_backoff) shows a re-grant at once.
    assert owner.sync()["status"] == "backoff"
    result = owner.sync(ignore_backoff=True)

    assert result["status"] == "completed"
    assert result["mode"] == "delta"
    lease = _lease(owner.uid)
    assert lease["lease_revoked_at"] is None
    assert lease["retry_after"] is None
    assert lease["valid"] is True
    assert _live_items(owner.uid) == {"a-1", "a-2", "a-3"}
    routes = _routes(owner.paths)
    assert SNAPSHOT_PATH not in routes
    assert MANIFEST_PATH not in routes
    assert routes == [DELTA_PATH, DELTA_PATH]


def test_revoked_peer_backs_off(owner):
    owner.publish()
    denied = FakeResponse(403, {"detail": "capability_denied"})
    owner.delta.extend([denied, denied, denied])

    assert owner.sync()["status"] == "revoked"
    first = _lease(owner.uid)
    assert 20 <= first["retry_in_s"] <= 40
    owner.paths.clear()

    # A scheduled run inside the window makes no owner request.
    result = owner.sync()
    assert result["status"] == "backoff"
    assert owner.paths == []

    # Ten minutes later, past the window: it polls again, is refused, and
    # the delay grows with the time the peer has been revoked.
    _cursor_sql(
        owner.uid,
        "lease_revoked_at = NOW() - INTERVAL '10 minutes', "
        "retry_after = NOW() - INTERVAL '1 second'",
    )
    assert owner.sync()["status"] == "revoked"
    assert _routes(owner.paths) == [DELTA_PATH]
    second = _lease(owner.uid)
    assert 590 <= second["retry_in_s"] <= 610

    # A day later the delay is capped at one hour.
    _cursor_sql(
        owner.uid,
        "lease_revoked_at = NOW() - INTERVAL '1 day', "
        "retry_after = NOW() - INTERVAL '1 second'",
    )
    assert owner.sync()["status"] == "revoked"
    capped = _lease(owner.uid)
    assert 3590 <= capped["retry_in_s"] <= 3600
    # Never a failure: no failure count, no error, no failure event.
    assert capped["consecutive_failures"] == 0
    assert capped["last_error"] is None
    assert _lease(owner.uid)["lease_revoked_at"] is not None


def test_revocation_and_restore_are_audited_and_announced(owner):
    owner.publish()
    owner.source_events.clear()
    denied = FakeResponse(403, {"detail": "secret body text"})
    owner.delta.extend([denied, denied])

    assert owner.sync()["status"] == "revoked"
    assert owner.sync(ignore_backoff=True)["status"] == "revoked"

    # Only the new revocation is recorded, with the node and HTTP status only.
    assert _audit(owner.uid) == [
        {
            "event_type": "peer.catalog_access_revoked",
            "status": "revoked",
            "metadata_json": {"node_uid": owner.uid, "http_status": 403},
        }
    ]
    assert "secret body text" not in repr(_audit(owner.uid))
    assert owner.source_events == [{"node_uid": owner.uid, "reason": "lease_revoked"}]

    assert owner.sync(ignore_backoff=True)["status"] == "completed"
    assert owner.sync()["status"] == "completed"

    # Only the renewal that cleared the revocation is recorded.
    assert [event["event_type"] for event in _audit(owner.uid)] == [
        "peer.catalog_access_revoked",
        "peer.catalog_access_restored",
    ]
    assert _audit(owner.uid)[1]["metadata_json"] == {"node_uid": owner.uid}
    assert owner.source_events == [
        {"node_uid": owner.uid, "reason": "lease_revoked"},
        {"node_uid": owner.uid, "reason": "lease_restored"},
    ]


def test_renewal_without_a_revocation_is_not_announced(owner):
    owner.publish()
    _set_lease(owner.uid, expires_at_sql="NULL")
    owner.source_events.clear()

    assert owner.sync()["status"] == "completed"

    assert _audit(owner.uid) == []
    assert owner.source_events == []


def test_discovery_only_owner_stays_a_live_search_candidate(owner, monkeypatch):
    # C1/F7: Discovery grants catalog.search without catalog.sync. The owner
    # refuses the snapshot and the manifest, which revokes the metadata lease,
    # but live search keeps its own scope.
    from crate.api import capabilities
    from crate.federation import search_fanout

    owner.snapshot.append(FakeResponse(403, {"detail": "capability_denied"}))
    owner.manifest.append(FakeResponse(403, {"detail": "capability_denied"}))

    assert owner.sync()["status"] == "revoked"
    assert _lease(owner.uid)["lease_revoked_at"] is not None

    candidates = search_fanout._get_approved_peers_for_search()
    assert owner.uid in {str(peer["node_uid"]) for peer in candidates}

    monkeypatch.setattr(capabilities, "get_local_node", lambda: dict(LOCAL))
    request = SimpleNamespace(state=SimpleNamespace(user=None))
    assert capabilities._federated_search_available(request) is True


def test_snapshot_403_then_manifest_403_revokes(owner):
    # F2: a snapshot 403 still means "unsupported"; the manifest 403 revokes.
    owner.snapshot.append(FakeResponse(403, {"detail": "capability_denied"}))
    owner.manifest.append(FakeResponse(403, {"detail": "capability_denied"}))

    result = owner.sync()

    assert result == {"status": "revoked", "http_status": 403, "synced": 0}
    assert _routes(owner.paths) == [SNAPSHOT_PATH, MANIFEST_PATH]
    assert _lease(owner.uid)["lease_revoked_at"] is not None
    assert owner.forgotten == [owner.uid]


def test_snapshot_401_revokes_without_the_manifest(owner):
    owner.snapshot.append(FakeResponse(401, {"detail": "unknown signer"}))

    result = owner.sync()

    assert result == {"status": "revoked", "http_status": 401, "synced": 0}
    assert _routes(owner.paths) == [SNAPSHOT_PATH]
    assert _lease(owner.uid)["lease_revoked_at"] is not None


def test_manifest_401_on_a_force_manifest_run_revokes(owner):
    owner.manifest.append(FakeResponse(401, {"detail": "unknown signer"}))

    result = owner.sync(force_manifest=True)

    assert result == {"status": "revoked", "http_status": 401, "synced": 0}
    assert _lease(owner.uid)["lease_revoked_at"] is not None


def test_catch_up_403_after_a_snapshot_publish_revokes(owner):
    manifest, encoded = _snapshot([[_artist("a-1")]])
    owner.serve(manifest, encoded)
    owner.delta.append(FakeResponse(403, {"detail": "capability_denied"}))

    result = owner.sync()

    assert result == {"status": "revoked", "http_status": 403, "synced": 0}
    assert _lease(owner.uid)["valid"] is False
    assert _live_items(owner.uid) == {"a-1"}


# ── Failures that are not revocations ─────────────────────────────────────


def test_offline_peer_hidden_at_lease_expiry(owner):
    owner.publish()
    _set_lease(owner.uid, expires_at_sql="NOW() - INTERVAL '1 hour'")
    owner.delta.append(httpx.ConnectError("owner unreachable"))

    result = owner.sync()

    assert result["status"] == "failed"
    lease = _lease(owner.uid)
    assert lease["lease_revoked_at"] is None
    assert lease["valid"] is False
    assert _live_items(owner.uid) == {"a-1", "a-2", "a-3"}
    assert owner.forgotten == []


def test_server_error_does_not_revoke_the_lease(owner):
    owner.publish()
    owner.delta.append(FakeResponse(503, {"detail": "busy"}))

    result = owner.sync()

    assert result["status"] == "failed"
    lease = _lease(owner.uid)
    assert lease["lease_revoked_at"] is None
    assert lease["valid"] is True
    # Today's failure path: the error is recorded and backoff applies.
    assert lease["retry_after"] is not None
    assert _live_items(owner.uid) == {"a-1", "a-2", "a-3"}
    assert owner.forgotten == []


# ── Search fan-out cache ──────────────────────────────────────────────────


def test_forget_peer_search_cache_drops_only_that_peer(pg_db, monkeypatch):
    del pg_db
    from crate.db import cache_store
    from crate.federation import search_fanout

    class FakeRedis:
        def __init__(self, keys):
            self.keys = set(keys)

        def scan(self, cursor, match, count):
            del cursor, count
            prefix = match.rstrip("*")
            return 0, sorted(key for key in self.keys if key.startswith(prefix))

        def delete(self, *keys):
            removed = len(self.keys & set(keys))
            self.keys -= set(keys)
            return removed

    peer, other = str(uuid.uuid4()), str(uuid.uuid4())
    user = {"id": 7}
    mine = [
        search_fanout.peer_cache_key(peer, "radiohead", limit=10, user=user),
        search_fanout.peer_cache_key(peer, "portishead", limit=10, user=None),
        search_fanout.peer_backoff_key(peer),
    ]
    theirs = search_fanout.peer_cache_key(other, "radiohead", limit=10, user=user)
    redis = FakeRedis(f"cache:{key}" for key in [*mine, theirs])
    monkeypatch.setattr(cache_store, "get_redis", lambda: redis)
    for key in [*mine, theirs]:
        cache_store._mem_set(key, {"status": "answered"}, 60)

    answers, backoff = mine[:2], mine[2]
    assert search_fanout.forget_peer_search_cache(peer) == 2

    # The owner's 429 backoff survives a revocation; other peers are untouched.
    assert redis.keys == {f"cache:{backoff}", f"cache:{theirs}"}
    assert cache_store.get_caches(answers) == {}
    assert backoff in cache_store.get_caches([backoff])
    assert search_fanout.forget_peer_search_cache(peer) == 0
    assert search_fanout.forget_peer_search_cache("") == 0


def test_delete_cache_prefix_stays_fire_and_forget(pg_db):
    del pg_db
    from crate.db import cache_store

    cache_store.set_cache("fanout-test:a", {"v": 1}, ttl=60)
    assert cache_store.delete_cache_prefix("fanout-test:") is None
    assert cache_store.get_caches(["fanout-test:a"]) == {}


def test_forget_peer_search_cache_on_the_memory_cache():
    from crate.federation import search_fanout

    cache = search_fanout.MemoryFanoutCache()
    peer, other = str(uuid.uuid4()), str(uuid.uuid4())
    key = search_fanout.peer_cache_key(peer, "radiohead", limit=10, user=None)
    kept = search_fanout.peer_cache_key(other, "radiohead", limit=10, user=None)
    cache.set(key, {"status": "answered"}, 60)
    cache.set(kept, {"status": "answered"}, 60)

    backoff = search_fanout.peer_backoff_key(peer)
    cache.set(backoff, {"status": "rate_limited"}, 60)

    assert search_fanout.forget_peer_search_cache(peer, cache=cache) == 1
    assert cache.get_many([key, kept, backoff]) == {
        kept: {"status": "answered"},
        backoff: {"status": "rate_limited"},
    }
    assert (
        search_fanout.forget_peer_search_cache(
            peer, cache=search_fanout.NullFanoutCache()
        )
        == 0
    )
