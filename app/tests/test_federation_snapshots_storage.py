"""FED3: owner snapshot rows and receiver snapshot imports."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from crate.db.jobs.federation_catalog_changes import (
    catalog_high_water_mark,
    publish_pending_catalog_changes,
)
from crate.db.jobs.federation_catalog_snapshots import (
    delete_catalog_snapshots_except,
    record_catalog_snapshot,
    retire_catalog_snapshots,
    snapshot_read_session,
)
from crate.db.queries.federation_catalog_snapshots import (
    get_catalog_snapshot,
    get_ready_catalog_snapshot,
    list_ready_catalog_snapshots,
)
from crate.db.queries.federation_manifest import list_federation_manifest_rows
from crate.db.queries.federation_snapshot_import import (
    get_published_snapshot_import,
    get_snapshot_import,
)
from crate.federation.catalog_scope import catalog_policy_params
from crate.db.tx import read_scope, transaction_scope
from tests.conftest import approve_federation_node


def _row(scope: str, watermark: int, **overrides) -> dict:
    data = {
        "generation_uid": str(uuid.uuid4()),
        "scope_digest": scope,
        "contract": "crate.federation.snapshot/1",
        "schema_version": 1,
        "watermark": watermark,
        "total_items": 3,
        "block_items": 5000,
        "blocks": [{"index": 0, "items": 3, "bytes": 10, "sha256": "ab"}],
        "storage_dir": f"{scope}/{watermark}",
    }
    data.update(overrides)
    return data


def test_record_and_read_snapshots(pg_db):
    older, newer = _row("a", 5), _row("a", 9)
    record_catalog_snapshot(older)
    record_catalog_snapshot(newer)
    record_catalog_snapshot(_row("b", 1))

    got = get_ready_catalog_snapshot("a")
    assert got["generation_uid"] == newer["generation_uid"]
    assert got["blocks"] == newer["blocks"] and got["status"] == "ready"
    assert got["watermark"] == 9 and got["storage_dir"] == "a/9"
    assert get_ready_catalog_snapshot("missing") is None
    assert get_catalog_snapshot(older["generation_uid"])["watermark"] == 5
    assert get_catalog_snapshot(str(uuid.uuid4())) is None
    assert [r["watermark"] for r in list_ready_catalog_snapshots()] == [9, 5, 1]


def test_snapshot_status_only_allows_ready(pg_db):
    """M4: retired generations are deleted, never kept, so 'retired' is not a
    valid status."""
    row = _row("a", 5)
    record_catalog_snapshot(row)
    with pytest.raises(IntegrityError), transaction_scope() as session:
        session.execute(
            text(
                "UPDATE federation_catalog_snapshots SET status = 'retired' "
                "WHERE generation_uid = CAST(:g AS uuid)"
            ),
            {"g": row["generation_uid"]},
        )


def test_retire_keeps_newest_two(pg_db):
    rows = [_row("a", w) for w in (1, 2, 3, 4)]
    for row in rows:
        record_catalog_snapshot(row)
    record_catalog_snapshot(_row("b", 1))

    retired = retire_catalog_snapshots("a", keep=2)
    assert sorted(r["storage_dir"] for r in retired) == ["a/1", "a/2"]
    assert retire_catalog_snapshots("a", keep=2) == []
    assert get_catalog_snapshot(rows[0]["generation_uid"]) is None
    assert get_catalog_snapshot(rows[3]["generation_uid"]) is not None
    assert get_ready_catalog_snapshot("a")["watermark"] == 4
    assert len(list_ready_catalog_snapshots()) == 3  # a: 2 kept, b: 1


def test_delete_except_returns_removed_rows(pg_db):
    record_catalog_snapshot(_row("a", 1))
    record_catalog_snapshot(_row("b", 1))
    removed = delete_catalog_snapshots_except(["a"])
    assert [r["storage_dir"] for r in removed] == ["b/1"]
    assert [r["scope_digest"] for r in list_ready_catalog_snapshots()] == ["a"]


def _publish_change() -> None:
    # upsert_artist queues a catalogue change; publishing moves the feed mark.
    assert publish_pending_catalog_changes() >= 1


def test_snapshot_read_session_is_repeatable_read(pg_db):
    params = catalog_policy_params({})
    page = dict(
        after_entity_type="", after_entity_uid="", limit=50, policy_params=params
    )
    pg_db.upsert_artist({"name": "Before Snapshot", "entity_uid": str(uuid.uuid4())})
    _publish_change()
    with snapshot_read_session() as session:
        assert (
            session.execute(text("SHOW transaction_isolation")).scalar_one()
            == "repeatable read"
        )
        mark = catalog_high_water_mark(session=session)
        before = list_federation_manifest_rows(**page, session=session)
        assert len(before) == 1

        # Committed from another connection after the first read.
        pg_db.upsert_artist({"name": "After Snapshot", "entity_uid": str(uuid.uuid4())})
        _publish_change()

        assert catalog_high_water_mark(session=session) == mark
        assert list_federation_manifest_rows(**page, session=session) == before
        with pytest.raises(DBAPIError):
            session.execute(
                text(
                    "INSERT INTO federation_catalog_snapshots (generation_uid, "
                    "scope_digest, contract, schema_version, watermark, total_items, "
                    "block_items, storage_dir, status) VALUES "
                    "(gen_random_uuid(), 'x', 'c', 1, 1, 1, 1, 'x', 'ready')"
                )
            )

    assert catalog_high_water_mark() > mark
    assert len(list_federation_manifest_rows(**page)) == 2


def _node() -> str:
    node_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, node_uid)
    return node_uid


def _import(node_uid: str, status: str, generation_uid: str | None = None) -> str:
    generation_uid = generation_uid or str(uuid.uuid4())
    with transaction_scope() as session:
        session.execute(
            text(
                """
                INSERT INTO federation_snapshot_imports
                    (node_uid, generation_uid, scope_digest, watermark, total_items,
                     block_count, manifest_json, sync_session_uid, sync_generation,
                     status)
                VALUES (CAST(:n AS uuid), CAST(:g AS uuid), 's', 7, 3, 1,
                        CAST('{"k": 1}' AS jsonb), gen_random_uuid(), 2, :status)
                """
            ),
            {"n": node_uid, "g": generation_uid, "status": status},
        )
    return generation_uid


def test_one_published_import_per_peer(pg_db):
    node = _node()
    _import(node, "published")
    _import(node, "superseded")
    _import(_node(), "published")
    with pytest.raises(IntegrityError):
        _import(node, "published")


def test_import_reads(pg_db):
    node = _node()
    importing = _import(node, "importing")
    assert get_published_snapshot_import(node) is None
    got = get_snapshot_import(node, importing)
    assert got["status"] == "importing" and got["manifest_json"] == {"k": 1}
    assert got["next_block"] == 0 and got["items_applied"] == 0
    assert got["node_uid"] == node and got["generation_uid"] == importing
    assert get_snapshot_import(node, str(uuid.uuid4())) is None

    published = _import(node, "published")
    assert get_published_snapshot_import(node)["generation_uid"] == published


def test_peer_delete_cascades_imports(pg_db):
    node = _node()
    _import(node, "published")
    with transaction_scope() as session:
        session.execute(
            text("DELETE FROM federation_nodes WHERE node_uid = CAST(:u AS uuid)"),
            {"u": node},
        )
    assert get_published_snapshot_import(node) is None
    with read_scope() as session:
        assert (
            session.execute(
                text("SELECT COUNT(*) FROM federation_snapshot_imports")
            ).scalar_one()
            == 0
        )
