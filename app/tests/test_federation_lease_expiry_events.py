"""FED4b: lease transitions refresh caches, and an expiry is announced once."""

from __future__ import annotations

import uuid
from datetime import timedelta
from importlib import import_module

import pytest
from sqlalchemy import text

from crate.db.queries.federation_visibility import (
    clear_hidden_peer_cache,
    hidden_peer_uids,
)
from tests.conftest import approve_federation_node
from tests.test_agent_access_migration import RecordingExecutor

NODE = "33333333-3333-3333-3333-333333333333"


@pytest.fixture(autouse=True)
def _fresh_hidden_cache():
    clear_hidden_peer_cache()
    yield
    clear_hidden_peer_cache()


@pytest.fixture
def events(monkeypatch):
    seen: list[dict] = []
    monkeypatch.setattr(
        "crate.federation.events.emit_global_catalog_source_changed",
        lambda **kw: seen.append(kw),
    )
    return seen


def _cursor(node: str = NODE, *, expires_in: timedelta, revoked: bool = False):
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        approve_federation_node(session, node)
        session.execute(
            text(
                "INSERT INTO federation_catalog_cursors "
                "(node_uid, lease_expires_at, lease_revoked_at) VALUES "
                "(CAST(:n AS uuid), NOW() + make_interval(secs => :s), "
                "CASE WHEN :r THEN NOW() END) "
                "ON CONFLICT (node_uid) DO UPDATE SET "
                "lease_expires_at = EXCLUDED.lease_expires_at, "
                "lease_revoked_at = EXCLUDED.lease_revoked_at"
            ),
            {"n": node, "s": expires_in.total_seconds(), "r": revoked},
        )
        # A peer is only hidden while it has something live to hide.
        session.execute(
            text(
                "INSERT INTO global_catalog_sources (entity_type, global_entity_uid, "
                "source_kind, node_uid, remote_entity_uid, match_key) "
                "SELECT 'artist', gen_random_uuid(), 'federated', CAST(:n AS uuid), "
                "'r-live', 'mk-live-' || :n WHERE NOT EXISTS (SELECT 1 FROM "
                "global_catalog_sources WHERE node_uid = CAST(:n AS uuid))"
            ),
            {"n": node},
        )


def _set_expiry(node: str, expires_in: timedelta):
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE federation_catalog_cursors SET "
                "lease_expires_at = NOW() + make_interval(secs => :s) "
                "WHERE node_uid = CAST(:n AS uuid)"
            ),
            {"n": node, "s": expires_in.total_seconds()},
        )


def test_expiry_is_announced_once(pg_db, events, monkeypatch):
    from crate.worker_handlers import federation as handlers

    monkeypatch.setattr(
        "crate.db.repositories.global_content_cache.invalidate_source_cache",
        lambda uid, *a: 0,
    )
    _cursor(expires_in=timedelta(hours=-1))
    assert handlers._announce_expired_leases() == [NODE]
    assert handlers._announce_expired_leases() == []
    assert [e["reason"] for e in events] == ["lease_expired"]
    assert events[0]["node_uid"] == NODE

    # A renewal writes a later expiry; its own crossing is announced again.
    _set_expiry(NODE, timedelta(hours=24))
    assert handlers._announce_expired_leases() == []
    _set_expiry(NODE, timedelta(seconds=-5))
    assert handlers._announce_expired_leases() == [NODE]
    assert [e["reason"] for e in events] == ["lease_expired", "lease_expired"]


def test_valid_and_revoked_leases_are_not_announced_as_expired(pg_db, events):
    from crate.worker_handlers import federation as handlers

    other = str(uuid.uuid4())
    _cursor(expires_in=timedelta(hours=5))
    _cursor(other, expires_in=timedelta(hours=-5), revoked=True)
    assert handlers._announce_expired_leases() == []
    assert events == []


def test_concurrent_claims_announce_a_crossing_once(pg_db):
    from crate.db.repositories.federation_catalog import (
        claim_expired_lease_announcements,
    )

    _cursor(expires_in=timedelta(hours=-1))
    first = claim_expired_lease_announcements()
    second = claim_expired_lease_announcements()
    assert [uid for uid, _ in first] == [NODE] and second == []


def test_expiry_refreshes_hidden_cache_and_purges_content(pg_db, events):
    from crate.db.repositories.global_content_cache import (
        get_cached_json_facet,
        store_json_facet,
    )
    from crate.worker_handlers import federation as handlers

    selection = {
        "entity_type": "album",
        "global_entity_uid": str(uuid.uuid4()),
        "facet": "tracks",
        "node_uid": NODE,
        "remote_entity_uid": "r1",
    }
    _cursor(expires_in=timedelta(hours=5))
    store_json_facet(selection, {"ok": True})
    assert hidden_peer_uids() == frozenset()  # memoised
    _set_expiry(NODE, timedelta(seconds=-1))
    handlers._announce_expired_leases()
    assert hidden_peer_uids() == frozenset({NODE})
    assert get_cached_json_facet(selection) is None


def test_revocation_purges_content_cache(pg_db, events):
    from crate.db.repositories.global_content_cache import (
        get_cached_json_facet,
        store_json_facet,
    )
    from crate.worker_handlers import federation as handlers

    selection = {
        "entity_type": "album",
        "global_entity_uid": str(uuid.uuid4()),
        "facet": "tracks",
        "node_uid": NODE,
        "remote_entity_uid": "r1",
    }
    _cursor(expires_in=timedelta(hours=5))
    store_json_facet(selection, {"ok": True})
    assert get_cached_json_facet(selection) is not None
    handlers._announce_catalog_access(NODE, restored=False, http_status=403)
    assert get_cached_json_facet(selection) is None
    assert [e["reason"] for e in events] == ["lease_revoked"]


def test_restore_clears_hidden_cache_without_purging(pg_db, events):
    from crate.worker_handlers import federation as handlers

    _cursor(expires_in=timedelta(hours=5), revoked=True)
    assert hidden_peer_uids() == frozenset({NODE})
    _cursor(expires_in=timedelta(hours=5))
    handlers._announce_catalog_access(NODE, restored=True)
    assert hidden_peer_uids() == frozenset()
    assert [e["reason"] for e in events] == ["lease_restored"]


def test_lease_events_refresh_genre_snapshot(monkeypatch):
    from crate import projector

    for reason in ("lease_revoked", "lease_restored", "lease_expired"):
        actions, _ = projector._projection_actions(
            {
                "event_type": "global_catalog.source.changed",
                "scope": "global_catalog",
                "payload_json": {"node_uid": NODE, "reason": reason},
            }
        )
        assert ("global-catalog-genres", None) in actions
        assert ("ops", None) in actions
    actions, _ = projector._projection_actions(
        {
            "event_type": "global_catalog.source.changed",
            "scope": "global_catalog",
            "payload_json": {"node_uid": NODE, "reason": "item_upserted"},
        }
    )
    assert ("global-catalog-genres", None) not in actions

    from crate.db.jobs import global_catalog_genres

    calls = []
    monkeypatch.setattr(
        global_catalog_genres,
        "refresh_global_catalog_genre_snapshots",
        lambda: calls.append(1),
    )
    monkeypatch.setattr(
        "crate.api.cache_events.broadcast_committed_invalidation",
        lambda *_scopes: calls.append(2),
    )
    assert projector._execute_projection_action(("global-catalog-genres", None)) == (
        0,
        0,
    )
    assert calls == [1, 2]


def test_migration_186_up_and_down(monkeypatch, pg_db):
    from crate.db.schema_sections.federation_catalog_lease_expiry_v186 import (
        create_federation_catalog_lease_expiry_v186_schema,
        drop_federation_catalog_lease_expiry_v186_schema,
    )
    from crate.db.tx import transaction_scope
    from tests.test_agent_access_migration import SessionExecutor

    migration = import_module(
        "crate.db.migrations.versions.186_federation_lease_expiry_marker"
    )
    assert migration.revision == "186" and migration.down_revision == "185"
    migrated, section = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", migrated)
    migration.upgrade()
    create_federation_catalog_lease_expiry_v186_schema(section)
    assert migrated.statements == section.statements
    assert "lease_expiry_announced_at" in migrated.statements[0]
    down, expected = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", down)
    migration.downgrade()
    drop_federation_catalog_lease_expiry_v186_schema(expected)
    assert down.statements == expected.statements

    column = (
        "SELECT count(*) FROM information_schema.columns WHERE "
        "table_name = 'federation_catalog_cursors' "
        "AND column_name = 'lease_expiry_announced_at'"
    )
    with transaction_scope() as session:
        executor = SessionExecutor(session)
        drop_federation_catalog_lease_expiry_v186_schema(executor)
        assert session.execute(text(column)).scalar() == 0
        create_federation_catalog_lease_expiry_v186_schema(executor)
        create_federation_catalog_lease_expiry_v186_schema(executor)
        assert session.execute(text(column)).scalar() == 1


def test_failed_emit_releases_the_marker_and_retries(pg_db, monkeypatch):
    from crate.worker_handlers import federation as handlers

    purged = []
    monkeypatch.setattr(
        "crate.db.repositories.global_content_cache.invalidate_source_cache",
        lambda uid, *a: purged.append(uid),
    )

    def boom(**kw):
        raise RuntimeError("redis down")

    monkeypatch.setattr(
        "crate.federation.events.emit_global_catalog_source_changed", boom
    )
    _cursor(expires_in=timedelta(hours=-1))
    handlers._announce_expired_leases()
    assert purged == []
    seen = []
    monkeypatch.setattr(
        "crate.federation.events.emit_global_catalog_source_changed",
        lambda **kw: seen.append(kw),
    )
    assert handlers._announce_expired_leases() == [NODE]
    assert [e["reason"] for e in seen] == ["lease_expired"]
    assert purged == [NODE]


def test_purge_failure_does_not_lose_the_event_or_audit(pg_db, events, monkeypatch):
    from crate.worker_handlers import federation as handlers

    def boom(*a, **kw):
        raise RuntimeError("disk")

    monkeypatch.setattr(
        "crate.db.repositories.global_content_cache.invalidate_source_cache", boom
    )
    _cursor(expires_in=timedelta(hours=5))
    handlers._announce_catalog_access(NODE, restored=False, http_status=403)
    assert [e["reason"] for e in events] == ["lease_revoked"]
    from crate.db.tx import read_scope

    with read_scope() as session:
        audited = session.execute(
            text(
                "SELECT count(*) FROM federation_audit_events "
                "WHERE event_type = 'peer.catalog_access_revoked'"
            )
        ).scalar()
    assert audited == 1
    _cursor(expires_in=timedelta(hours=-1))
    handlers._announce_expired_leases()
    assert [e["reason"] for e in events] == ["lease_revoked", "lease_expired"]


def test_sweep_runs_even_if_the_peer_loop_raises(pg_db, events, monkeypatch):
    from crate.db.repositories import federation as repo
    from crate.worker_handlers import federation as handlers

    monkeypatch.setattr(
        "crate.db.repositories.global_content_cache.invalidate_source_cache",
        lambda uid, *a: 0,
    )
    _cursor(expires_in=timedelta(hours=-1))
    monkeypatch.setattr(
        repo,
        "list_peers",
        lambda **kw: [{"node_uid": NODE, "display_name": "p"}],
    )
    monkeypatch.setattr(
        "crate.federation.replication.peer_replication_mode", lambda peer: "full"
    )

    def boom(*a, **kw):
        raise RuntimeError("peer loop")

    monkeypatch.setattr(handlers, "_sync_single_peer_catalog", boom)
    with pytest.raises(RuntimeError):
        handlers._handle_catalog_sync("t1", {}, {})
    assert [e["reason"] for e in events] == ["lease_expired"]


def test_hidden_cache_failure_does_not_skip_the_revocation_purge(
    pg_db, events, monkeypatch
):
    from crate.worker_handlers import federation as handlers

    purged = []

    def boom():
        raise RuntimeError("cache")

    monkeypatch.setattr(
        "crate.db.queries.federation_visibility.clear_hidden_peer_cache", boom
    )
    monkeypatch.setattr(
        "crate.db.repositories.global_content_cache.invalidate_source_cache",
        lambda uid, *a: purged.append(uid),
    )
    handlers._announce_catalog_access(NODE, restored=False, http_status=403)
    assert purged == [NODE]


def test_release_does_not_clobber_a_newer_claim(pg_db):
    from crate.db.repositories.federation_catalog import (
        claim_expired_lease_announcements,
        release_lease_expiry_announcement,
    )

    _cursor(expires_in=timedelta(hours=-2))
    ((_, first_expiry),) = claim_expired_lease_announcements()
    _set_expiry(NODE, timedelta(seconds=-1))
    ((_, second_expiry),) = claim_expired_lease_announcements()
    assert second_expiry != first_expiry
    assert release_lease_expiry_announcement(NODE, first_expiry) is False
    assert claim_expired_lease_announcements() == []
    assert release_lease_expiry_announcement(NODE, second_expiry) is True
    assert [u for u, _ in claim_expired_lease_announcements()] == [NODE]


@pytest.mark.parametrize(
    "expires_in,restored",
    [(timedelta(hours=-1), True), (timedelta(hours=2), False)],
    ids=["after-expiry", "half-life"],
)
def test_renewal_after_expiry_is_announced_as_a_restore(
    pg_db, events, monkeypatch, expires_in, restored
):
    from crate import projector
    from crate.db.repositories.federation_catalog_fence import (
        begin_catalog_sync_session,
    )
    from crate.db.tx import read_scope, transaction_scope
    from crate.worker_handlers import federation as handlers

    broadcasts: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        "crate.api.cache_events.broadcast_invalidation",
        lambda *scopes: broadcasts.append(scopes),
    )
    _cursor(expires_in=expires_in)
    with transaction_scope() as session:
        generation = begin_catalog_sync_session(NODE, session=session)
    if restored:
        assert hidden_peer_uids() == frozenset({NODE})

    handlers._renew_catalog_lease(NODE, generation)

    if not restored:
        assert events == []
        assert broadcasts == []
        return
    assert [e["reason"] for e in events] == ["lease_restored"]
    assert broadcasts == [("global_catalog",)]
    assert hidden_peer_uids() == frozenset()
    actions, _ = projector._projection_actions(
        {
            "event_type": "global_catalog.source.changed",
            "scope": "global_catalog",
            "payload_json": {"node_uid": NODE, "reason": events[0]["reason"]},
        }
    )
    assert ("global-catalog-genres", None) in actions
    with read_scope() as session:
        audited = session.execute(
            text(
                "SELECT count(*) FROM federation_audit_events "
                "WHERE event_type = 'peer.catalog_access_restored' "
                "AND node_uid = CAST(:n AS uuid)"
            ),
            {"n": NODE},
        ).scalar_one()
    assert audited == 1


# ── Final review I1: the projector re-reads the hidden peers ─────────


def _lease_event(reason: str, event_id: str = "1-0") -> dict:
    return {
        "id": event_id,
        "event_type": "global_catalog.source.changed",
        "scope": "global_catalog",
        "subject_key": NODE,
        "payload_json": {"node_uid": NODE, "reason": reason},
    }


def _run_projector(monkeypatch, events: list[dict]) -> list[bool]:
    """Process ``events``; report whether the memo was empty at each action."""
    from crate import projector
    from crate.db.queries import federation_visibility

    seen: list[bool] = []
    monkeypatch.setattr(projector, "list_domain_events", lambda **_k: events)
    monkeypatch.setattr(projector, "mark_domain_events_processed", lambda ids: None)
    monkeypatch.setattr(projector, "mark_domain_event_failed", lambda *a: None)
    monkeypatch.setattr(
        projector,
        "_execute_projection_action",
        lambda action: seen.append(federation_visibility._cache is None) or (0, 0),
    )
    projector.process_domain_events()
    return seen


@pytest.mark.parametrize(
    "event",
    [
        _lease_event("lease_revoked"),
        _lease_event("lease_restored"),
        _lease_event("lease_expired"),
        {
            "id": "1-0",
            "event_type": "ui.invalidate",
            "scope": "ui.invalidate",
            "subject_key": "global_catalog",
            "payload_json": {"scope": "global_catalog"},
        },
        {
            "id": "1-0",
            "event_type": "ui.invalidate",
            "scope": "ui.invalidate",
            "subject_key": "*",
            "payload_json": {"scope": "*"},
        },
    ],
    ids=["revoked", "restored", "expired", "invalidate-global", "invalidate-all"],
)
def test_projector_forgets_hidden_peers_before_visibility_batches(monkeypatch, event):
    from crate.db.queries import federation_visibility

    federation_visibility._cache = (float("inf"), frozenset())
    seen = _run_projector(monkeypatch, [event])
    # Cleared before any action ran (a "*" invalidation runs none here).
    assert all(seen)
    assert federation_visibility._cache is None


def test_projector_keeps_the_memo_for_unrelated_batches(monkeypatch):
    from crate.db.queries import federation_visibility

    memo = (float("inf"), frozenset())
    federation_visibility._cache = memo
    seen = _run_projector(monkeypatch, [_lease_event("item_upserted")])
    assert seen and not any(seen)
    assert federation_visibility._cache is memo


def test_genre_snapshot_refresh_forgets_hidden_peers(monkeypatch):
    from crate.db.jobs import global_catalog_genres
    from crate.db.queries import federation_visibility, global_catalog

    federation_visibility._cache = (float("inf"), frozenset())
    seen: list[bool] = []
    monkeypatch.setattr(
        global_catalog,
        "list_global_catalog_genres",
        lambda: seen.append(federation_visibility._cache is None) or [],
    )
    monkeypatch.setattr(
        "crate.db.ui_snapshot_writes.upsert_ui_snapshot", lambda *a, **k: None
    )
    global_catalog_genres.refresh_global_catalog_genre_snapshots()
    assert seen == [True]


def test_projector_rebuilds_genre_snapshot_from_the_new_hidden_set(pg_db, monkeypatch):
    """Cross-process: the projector's memo predates the revocation (I1)."""
    from crate import projector
    from crate.db.ui_snapshot_reads import get_ui_snapshot
    from crate.genre_taxonomy import CORE_TAXONOMY_ID
    from tests.test_global_catalog_visibility import GENRE_SLUG, _browse_world

    w = _browse_world()
    # Start with the peer visible: the projector warms its memo (e.g. while
    # warming a home snapshot) before the sync worker revokes the lease.
    _cursor(w["hidden_peer"], expires_in=timedelta(hours=5))
    assert hidden_peer_uids() == frozenset()
    from crate.db.jobs.global_catalog_genres import (
        refresh_global_catalog_genre_snapshots,
    )

    refresh_global_catalog_genre_snapshots()
    with_peer = _snapshot_genre(get_ui_snapshot, CORE_TAXONOMY_ID, GENRE_SLUG)
    assert "Zorblax ghost" in with_peer["top_artists"]
    from crate.db.queries import federation_visibility

    # The projector's memo, warmed while the peer was visible, never expires
    # on its own during this test.
    federation_visibility._cache = (float("inf"), frozenset())

    _cursor(w["hidden_peer"], expires_in=timedelta(hours=5), revoked=True)
    events = [_lease_event("lease_revoked")]
    events[0]["payload_json"]["node_uid"] = w["hidden_peer"]
    monkeypatch.setattr(projector, "list_domain_events", lambda **_k: events)
    monkeypatch.setattr(projector, "mark_domain_events_processed", lambda ids: None)
    monkeypatch.setattr(projector, "get_cached_ops_snapshot", lambda **_k: None)
    monkeypatch.setattr(projector, "_warm_recent_home_discovery_snapshots", lambda: 0)
    # Only the projector entry point may clear the memo here.
    monkeypatch.setattr(
        "crate.db.jobs.global_catalog_genres.clear_hidden_peer_cache",
        lambda: None,
    )
    result = projector.process_domain_events()
    assert result["failed"] == 0
    rebuilt = _snapshot_genre(get_ui_snapshot, CORE_TAXONOMY_ID, GENRE_SLUG)
    assert "Zorblax ghost" not in rebuilt["top_artists"]
    assert "Zorblax kept" in rebuilt["top_artists"]


def _snapshot_genre(get_ui_snapshot, subject: str, slug: str) -> dict:
    snapshot = get_ui_snapshot("global-catalog-genres", subject)
    assert snapshot is not None
    return next(
        item
        for item in snapshot["payload_json"]["items"]
        if item["canonical_slug"] == slug
    )


# ── Final review M3/M5: expiry latency and audit ─────────────────────


def test_expiry_is_announced_before_a_long_peer_loop(pg_db, events, monkeypatch):
    from crate.db.repositories import federation as repo
    from crate.worker_handlers import federation as handlers

    monkeypatch.setattr(
        "crate.db.repositories.global_content_cache.invalidate_source_cache",
        lambda uid, *a: 0,
    )
    _cursor(expires_in=timedelta(hours=-1))
    monkeypatch.setattr(
        repo,
        "list_peers",
        lambda **kw: [{"node_uid": NODE, "display_name": "p"}],
    )
    monkeypatch.setattr(
        "crate.federation.replication.peer_replication_mode", lambda peer: "full"
    )
    announced_before_sync: list[list[str]] = []

    def slow_sync(*a, **kw):
        # A long initial import: the announcement must not wait for it.
        announced_before_sync.append([e["reason"] for e in events])
        return {"synced": 0}

    monkeypatch.setattr(handlers, "_sync_single_peer_catalog", slow_sync)
    handlers._handle_catalog_sync("t1", {}, {})
    assert announced_before_sync == [["lease_expired"]]
    # The closing sweep finds nothing new: the claim makes repeats free.
    assert [e["reason"] for e in events] == ["lease_expired"]


def test_expiry_is_audited(pg_db, events, monkeypatch):
    from crate.db.tx import read_scope
    from crate.worker_handlers import federation as handlers

    monkeypatch.setattr(
        "crate.db.repositories.global_content_cache.invalidate_source_cache",
        lambda uid, *a: 0,
    )
    _cursor(expires_in=timedelta(hours=-1))
    assert handlers._announce_expired_leases() == [NODE]
    assert handlers._announce_expired_leases() == []
    with read_scope() as session:
        rows = (
            session.execute(
                text(
                    "SELECT node_uid::text AS node_uid, status, metadata_json "
                    "FROM federation_audit_events "
                    "WHERE event_type = 'peer.catalog_access_expired'"
                )
            )
            .mappings()
            .all()
        )
    assert [dict(r) for r in rows] == [
        {"node_uid": NODE, "status": "expired", "metadata_json": {"node_uid": NODE}}
    ]


def test_expiry_audit_failure_does_not_lose_the_event(pg_db, events, monkeypatch):
    from crate.worker_handlers import federation as handlers

    monkeypatch.setattr(
        "crate.db.repositories.global_content_cache.invalidate_source_cache",
        lambda uid, *a: 0,
    )

    def boom(**_kw):
        raise RuntimeError("audit")

    monkeypatch.setattr(handlers.repo, "record_audit_event", boom)
    _cursor(expires_in=timedelta(hours=-1))
    assert handlers._announce_expired_leases() == [NODE]
    assert [e["reason"] for e in events] == ["lease_expired"]
