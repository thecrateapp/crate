"""The metadata lease hides global-catalogue sources, never deletes them (FED4)."""

import json
import uuid

import pytest
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE
from tests.test_global_catalog_remote_sources import _insert_remote_item

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

REVOKED = "lease_revoked_at = NOW()"
EXPIRED = "lease_expires_at = NOW() - INTERVAL '1 hour'"


def _set_lease(node_uid: str, assignment: str | None) -> None:
    """Create or update the peer's cursor row; ``None`` leaves it absent."""
    from crate.db.tx import transaction_scope

    if assignment is None:
        return
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO federation_catalog_cursors (node_uid) "
                "VALUES (CAST(:uid AS uuid)) ON CONFLICT (node_uid) DO NOTHING"
            ),
            {"uid": node_uid},
        )
        session.execute(
            text(
                f"UPDATE federation_catalog_cursors SET {assignment} "
                "WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": node_uid},
        )


def _item_count(node_uid: str) -> int:
    from crate.db.tx import read_scope

    with read_scope() as session:
        return session.execute(
            text(
                "SELECT count(*) FROM federation_catalog_items "
                "WHERE node_uid = CAST(:uid AS uuid) AND deleted_at IS NULL"
            ),
            {"uid": node_uid},
        ).scalar_one()


def _live_sources(node_uid: str) -> int:
    from crate.db.tx import read_scope

    with read_scope() as session:
        return session.execute(
            text(
                "SELECT count(*) FROM global_catalog_sources "
                "WHERE node_uid = CAST(:uid AS uuid) AND source_deleted_at IS NULL"
            ),
            {"uid": node_uid},
        ).scalar_one()


def _peer_with_item(name: str) -> str:
    node_uid = str(uuid.uuid4())
    _insert_remote_item(
        node_uid=node_uid,
        remote_entity_uid=f"artist-{name}",
        entity_type="artist",
        title=name,
    )
    return node_uid


@pytest.mark.parametrize("assignment", [REVOKED, EXPIRED])
def test_global_sources_hide_revoked_and_expired_leases(pg_db, assignment):
    from crate.federation.global_sources import get_remote_source, iter_remote_sources

    hidden = _peer_with_item("Hidden")
    visible = _peer_with_item("Visible")
    nocursor = _peer_with_item("NoCursor")
    _set_lease(visible, "lease_expires_at = NOW() + INTERVAL '10 hours'")
    assert {s["node_uid"] for s in iter_remote_sources()} == {hidden, visible, nocursor}

    _set_lease(hidden, assignment)

    assert {s["node_uid"] for s in iter_remote_sources()} == {visible, nocursor}
    assert list(iter_remote_sources(node_uid=hidden)) == []
    assert get_remote_source(hidden, "artist", "artist-Hidden") is None
    assert get_remote_source(visible, "artist", "artist-Visible") is not None
    assert get_remote_source(nocursor, "artist", "artist-NoCursor") is not None
    assert _item_count(hidden) == 1  # hidden, never deleted

    _set_lease(
        hidden, "lease_revoked_at = NULL, lease_expires_at = NOW() + INTERVAL '1 day'"
    )
    assert get_remote_source(hidden, "artist", "artist-Hidden") is not None


def test_expired_lease_never_prunes_sources(pg_db):
    from crate.db.jobs.global_catalog_reconciliation import (
        prune_remote_catalog_sources_batch,
    )
    from crate.federation.global_reconciliation import reconcile_remote_catalog

    node_uid = _peer_with_item("Lapsed")
    assert reconcile_remote_catalog()["status"] == "completed"
    assert _live_sources(node_uid) == 1

    _set_lease(node_uid, EXPIRED)
    assert prune_remote_catalog_sources_batch()["sources_pruned"] == 0
    _set_lease(node_uid, REVOKED)
    assert prune_remote_catalog_sources_batch()["sources_pruned"] == 0

    assert _live_sources(node_uid) == 1
    assert _item_count(node_uid) == 1


def test_resolver_skips_peer_without_valid_lease_or_on_demand(pg_db):
    from crate.db.tx import transaction_scope
    from crate.federation.global_source_resolver import (
        NoGlobalSource,
        resolve_global_source,
    )

    def seed(kind: str) -> tuple[str, str]:
        artist_uid, node_uid = str(uuid.uuid4()), str(uuid.uuid4())
        with transaction_scope() as session:
            session.execute(
                text(
                    "INSERT INTO federation_nodes (node_uid, display_name, "
                    "api_base_url, active_key_id, trust_state, health_json) "
                    "VALUES (:n, 'N', :u, 'k', 'approved', "
                    "CAST('{\"healthy\": true}' AS jsonb))"
                ),
                {"n": node_uid, "u": f"http://{node_uid}.example.test"},
            )
            session.execute(
                text(
                    "INSERT INTO global_catalog_artists (global_artist_uid, "
                    "canonical_name, sort_name, normalized_name, source_count, "
                    "has_remote) VALUES (:a, :k, :k, :k, 1, true)"
                ),
                {"a": artist_uid, "k": f"artist {kind}"},
            )
            session.execute(
                text(
                    "INSERT INTO global_catalog_sources (entity_type, "
                    "global_entity_uid, source_kind, node_uid, remote_entity_uid, "
                    "source_payload_json, match_key) VALUES ('artist', :a, "
                    "'federated', :n, 'artist-1', CAST(:p AS jsonb), :k)"
                ),
                {
                    "a": artist_uid,
                    "n": node_uid,
                    "p": json.dumps({"facets": {"metadata": {"available": True}}}),
                    "k": f"artist:{kind}",
                },
            )
        return artist_uid, node_uid

    def resolve(artist_uid: str) -> dict:
        return resolve_global_source(
            global_entity_uid=artist_uid, entity_type="artist", facet="metadata"
        )

    ok_artist, _ = seed("ok")
    assert resolve(ok_artist)["kind"] == "remote"

    for kind, assignment in (("revoked", REVOKED), ("expired", EXPIRED)):
        artist_uid, node_uid = seed(kind)
        assert resolve(artist_uid)["kind"] == "remote"
        _set_lease(node_uid, assignment)
        with pytest.raises(NoGlobalSource):
            resolve(artist_uid)
        assert _live_sources(node_uid) == 1  # hidden, never deleted

    artist_uid, node_uid = seed("on_demand")
    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE federation_nodes SET policy_json = "
                "jsonb_build_object('replication', 'on_demand') "
                "WHERE node_uid = CAST(:n AS uuid)"
            ),
            {"n": node_uid},
        )
    with pytest.raises(NoGlobalSource):
        resolve(artist_uid)


@pytest.mark.parametrize("assignment", [REVOKED, EXPIRED])
def test_lease_never_tombstones_through_reconcile(pg_db, assignment):
    from crate.db.repositories.global_catalog_dirty_sources import (
        enqueue_federated_dirty_source,
    )
    from crate.db.tx import read_scope, transaction_scope
    from crate.federation.global_reconciliation import reconcile_dirty_catalog_sources

    node_uid = _peer_with_item("Queued")
    with transaction_scope() as session:
        enqueue_federated_dirty_source(
            "artist", node_uid, "artist-Queued", "upsert", session=session
        )
    reconcile_dirty_catalog_sources(limit=10)
    assert _live_sources(node_uid) == 1

    _set_lease(node_uid, assignment)
    with transaction_scope() as session:
        enqueue_federated_dirty_source(
            "artist", node_uid, "artist-Queued", "upsert", session=session
        )
    reconcile_dirty_catalog_sources(limit=10)

    assert _live_sources(node_uid) == 1
    with read_scope() as session:
        assert (
            session.execute(
                text("SELECT count(*) FROM global_catalog_artists WHERE has_remote")
            ).scalar_one()
            >= 1
        )
