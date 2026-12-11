"""Searching the local source index of replicated peers (FED3, Task 8).

``federation_catalog_items`` is the source index. A peer with a published,
fresh full replica answers search from it; a peer that is revoked, disabled or
switched to ``on_demand`` stops appearing from that moment (Review Focus 5).
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text

from tests.conftest import approve_federation_node
from tests.sql_statements import recorded_statements


def _insert_item(
    session,
    node_uid: str,
    entity_type: str,
    title: str,
    *,
    artist: str | None = None,
    album: str | None = None,
    expires_at: str | None = None,
) -> None:
    session.execute(
        text(
            """
            INSERT INTO federation_catalog_items (
                node_uid, remote_entity_uid, entity_type, title, artist, album,
                search_vector, expires_at
            )
            VALUES (
                CAST(:node_uid AS uuid), :uid, :entity_type, :title, :artist,
                :album, to_tsvector('simple', concat_ws(' ', :title, :artist, :album)),
                CAST(:expires_at AS timestamptz)
            )
            """
        ),
        {
            "node_uid": node_uid,
            "uid": f"{entity_type}-{uuid.uuid4()}",
            "entity_type": entity_type,
            "title": title,
            "artist": artist,
            "album": album,
            "expires_at": expires_at,
        },
    )


def _mark_synced(session, node_uid: str) -> None:
    session.execute(
        text(
            "INSERT INTO federation_catalog_cursors (node_uid, full_sync_completed_at) "
            "VALUES (CAST(:uid AS uuid), NOW())"
        ),
        {"uid": node_uid},
    )


def _peer(*, synced: bool = True) -> str:
    from crate.db.tx import transaction_scope

    node_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, node_uid)
        if synced:
            _mark_synced(session, node_uid)
    return node_uid


def _joy_division_catalogue(node_uid: str, *, suffix: str = "") -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        _insert_item(session, node_uid, "artist", f"Joy Division{suffix}")
        _insert_item(
            session, node_uid, "album", f"Closer{suffix}", artist="Joy Division"
        )
        _insert_item(
            session,
            node_uid,
            "track",
            f"Isolation{suffix}",
            artist="Joy Division",
            album="Closer",
        )


def _update_node(node_uid: str, assignment: str) -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                f"UPDATE federation_nodes SET {assignment} "
                "WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": node_uid},
        )


def test_source_index_search_ranks_per_type_in_one_query(pg_db):
    del pg_db
    from crate.db.queries.federation_source_index import search_source_index

    weak, strong = _peer(), _peer()
    # The weak peer's rows are inserted first, so a tie on id would keep them;
    # the strong peer repeats the terms and must win on rank.
    _joy_division_catalogue(weak)
    _joy_division_catalogue(strong, suffix=" Joy Division")

    with recorded_statements() as statements:
        rows = search_source_index(
            "joy division", node_uids=[weak, strong], limit_per_type=1
        )

    assert sorted(row["entity_type"] for row in rows) == ["album", "artist", "track"]
    assert {row["node_uid"] for row in rows} == {strong}
    assert all(row["title"].endswith(" Joy Division") for row in rows)
    assert all(row["remote_entity_uid"] for row in rows)
    index_reads = [sql for sql in statements if "federation_catalog_items" in sql]
    assert len(index_reads) == 1
    assert len(statements) == 1


def test_source_index_search_returns_nothing_without_peers_or_terms(pg_db):
    del pg_db
    from crate.db.queries.federation_source_index import search_source_index

    node_uid = _peer()
    _joy_division_catalogue(node_uid)

    assert search_source_index("joy", node_uids=[], limit_per_type=5) == []
    assert search_source_index("  !! ", node_uids=[node_uid], limit_per_type=5) == []


@pytest.mark.parametrize(
    "assignment",
    [
        "trust_state = 'revoked'",
        "disabled_at = NOW()",
        "policy_json = jsonb_build_object('replication', 'on_demand')",
    ],
)
def test_revoked_disabled_or_on_demand_peer_rows_are_hidden(pg_db, assignment):
    del pg_db
    from crate.db.queries.federation_source_index import (
        replica_ready_node_uids,
        search_source_index,
    )

    hidden, visible = _peer(), _peer()
    _joy_division_catalogue(hidden)
    _joy_division_catalogue(visible)
    assert replica_ready_node_uids([hidden, visible]) == {hidden, visible}

    _update_node(hidden, assignment)

    assert replica_ready_node_uids([hidden, visible]) == {visible}
    rows = search_source_index(
        "joy division", node_uids=[hidden, visible], limit_per_type=10
    )
    assert rows
    assert {row["node_uid"] for row in rows} == {visible}


def test_full_replication_policy_keeps_the_peer_ready(pg_db):
    del pg_db
    from crate.db.queries.federation_source_index import replica_ready_node_uids

    node_uid = _peer()
    _update_node(node_uid, "policy_json = jsonb_build_object('replication', 'full')")

    assert replica_ready_node_uids([node_uid]) == {node_uid}


def test_expired_rows_are_hidden(pg_db):
    del pg_db
    from crate.db.queries.federation_source_index import search_source_index
    from crate.db.tx import transaction_scope

    node_uid = _peer()
    with transaction_scope() as session:
        _insert_item(
            session,
            node_uid,
            "track",
            "Isolation",
            artist="Joy Division",
            expires_at="2000-01-01T00:00:00+00:00",
        )
        _insert_item(
            session,
            node_uid,
            "track",
            "Atmosphere",
            artist="Joy Division",
            expires_at="2999-01-01T00:00:00+00:00",
        )
        _insert_item(session, node_uid, "track", "Transmission", artist="Joy Division")
        session.execute(
            text(
                "INSERT INTO federation_catalog_items "
                "(node_uid, remote_entity_uid, entity_type, title, artist, "
                " search_vector, deleted_at) "
                "VALUES (CAST(:uid AS uuid), 'gone', 'track', 'Shadowplay', "
                " 'Joy Division', to_tsvector('simple', 'Shadowplay Joy Division'), "
                " NOW())"
            ),
            {"uid": node_uid},
        )

    rows = search_source_index("joy division", node_uids=[node_uid], limit_per_type=10)

    assert sorted(row["title"] for row in rows) == ["Atmosphere", "Transmission"]


def test_replica_ready_needs_a_completed_sync_or_a_published_import(pg_db):
    del pg_db
    from crate.db.queries.federation_source_index import replica_ready_node_uids
    from crate.db.tx import transaction_scope

    synced = _peer()
    never = _peer(synced=False)
    imported = _peer(synced=False)
    with transaction_scope() as session:
        session.execute(
            text(
                """
                INSERT INTO federation_snapshot_imports (
                    node_uid, generation_uid, scope_digest, watermark, total_items,
                    block_count, manifest_json, sync_session_uid, sync_generation,
                    status, published_at
                )
                VALUES (
                    CAST(:uid AS uuid), CAST(:generation AS uuid), 'scope', 10, 0, 0,
                    CAST(:manifest AS jsonb), CAST(:session_uid AS uuid), 1,
                    'published', NOW()
                )
                """
            ),
            {
                "uid": imported,
                "generation": str(uuid.uuid4()),
                "manifest": json.dumps({}),
                "session_uid": str(uuid.uuid4()),
            },
        )

    with recorded_statements() as statements:
        ready = replica_ready_node_uids([synced, never, imported])

    assert ready == {synced, imported}
    assert len(statements) == 1
    assert replica_ready_node_uids([]) == set()


@pytest.mark.parametrize(
    "assignment",
    ["lease_revoked_at = NOW()", "lease_expires_at = NOW() - INTERVAL '1 hour'"],
)
def test_source_index_hides_revoked_and_expired_leases(pg_db, assignment):
    del pg_db
    from crate.db.queries.federation_source_index import (
        replica_ready_node_uids,
        search_source_index,
    )
    from crate.db.tx import read_scope, transaction_scope

    hidden, visible = _peer(), _peer()
    _joy_division_catalogue(hidden)
    _joy_division_catalogue(visible)
    with transaction_scope() as session:
        session.execute(
            text(
                f"UPDATE federation_catalog_cursors SET {assignment} "
                "WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": hidden},
        )

    assert replica_ready_node_uids([hidden, visible]) == {visible}
    rows = search_source_index(
        "joy division", node_uids=[hidden, visible], limit_per_type=10
    )
    assert rows
    assert {row["node_uid"] for row in rows} == {visible}
    with read_scope() as session:  # hidden, never deleted
        assert (
            session.execute(
                text(
                    "SELECT count(*) FROM federation_catalog_items "
                    "WHERE node_uid = CAST(:uid AS uuid) AND deleted_at IS NULL"
                ),
                {"uid": hidden},
            ).scalar_one()
            == 3
        )

    with transaction_scope() as session:  # renewal restores them
        session.execute(
            text(
                "UPDATE federation_catalog_cursors SET lease_revoked_at = NULL, "
                "lease_expires_at = NOW() + INTERVAL '1 day' "
                "WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": hidden},
        )
    assert replica_ready_node_uids([hidden]) == {hidden}
