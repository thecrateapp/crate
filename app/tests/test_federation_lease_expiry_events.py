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

    calls = []
    monkeypatch.setattr(
        projector, "refresh_global_catalog_genre_snapshots", lambda: calls.append(1)
    )
    assert projector._execute_projection_action(("global-catalog-genres", None)) == (
        0,
        0,
    )
    assert calls == [1]


def test_migration_172_up_and_down(monkeypatch, pg_db):
    from crate.db.schema_sections.federation_catalog_lease_expiry_v172 import (
        create_federation_catalog_lease_expiry_v172_schema,
        drop_federation_catalog_lease_expiry_v172_schema,
    )
    from crate.db.tx import transaction_scope
    from tests.test_agent_access_migration import SessionExecutor

    migration = import_module(
        "crate.db.migrations.versions.172_federation_lease_expiry_marker"
    )
    assert migration.revision == "172" and migration.down_revision == "171"
    migrated, section = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", migrated)
    migration.upgrade()
    create_federation_catalog_lease_expiry_v172_schema(section)
    assert migrated.statements == section.statements
    assert "lease_expiry_announced_at" in migrated.statements[0]
    down, expected = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", down)
    migration.downgrade()
    drop_federation_catalog_lease_expiry_v172_schema(expected)
    assert down.statements == expected.statements

    column = (
        "SELECT count(*) FROM information_schema.columns WHERE "
        "table_name = 'federation_catalog_cursors' "
        "AND column_name = 'lease_expiry_announced_at'"
    )
    with transaction_scope() as session:
        executor = SessionExecutor(session)
        drop_federation_catalog_lease_expiry_v172_schema(executor)
        assert session.execute(text(column)).scalar() == 0
        create_federation_catalog_lease_expiry_v172_schema(executor)
        create_federation_catalog_lease_expiry_v172_schema(executor)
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
