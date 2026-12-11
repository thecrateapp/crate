"""Receiver-side snapshot block import into the source index (FED3, Task 6).

Blocks are verified, COPYed into staging and upserted into
``federation_catalog_items`` under the FED0 ``sync_generation`` fence. The
import resumes at ``next_block``, and only ``publish_snapshot_import`` tombstones
rows the new generation lacks, so the previous generation stays readable until
the new one is complete.
"""

from __future__ import annotations

import json
import socket
import uuid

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


@pytest.fixture
def peer(pg_db, monkeypatch):
    del pg_db
    from crate.db.repositories import tasks_mutations, tasks_shared
    from crate.db.repositories.federation_catalog_fence import (
        begin_catalog_sync_session,
    )
    from crate.db.tx import transaction_scope

    dispatched: list[tuple] = []
    monkeypatch.setattr(
        tasks_mutations, "dispatch_task", lambda *args: dispatched.append(args)
    )
    monkeypatch.setattr(tasks_shared, "publish_tasks_surface_signal", lambda: None)
    monkeypatch.setattr(tasks_shared, "_publish_task_transition_signal", lambda _: None)
    node_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, node_uid)
    generation = begin_catalog_sync_session(node_uid)
    return {"uid": node_uid, "generation": generation, "dispatched": dispatched}


def _artist(uid: str, title: str | None = None) -> dict:
    return {"entity_type": "artist", "remote_entity_uid": uid, "title": title or uid}


def _manifest(blocks: list[list[dict]], *, watermark: int = 100, generation=None):
    """A snapshot manifest plus the encoded bytes of each of its blocks."""
    generation_uid = generation or str(uuid.uuid4())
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
        "delta_cursor": f"delta-cursor-{watermark}",
        "blocks": [
            {
                "index": index,
                "items": len(items),
                "bytes": len(data),
                "sha256": block_digest(data),
                "token": f"token-{index}",
            }
            for index, (items, data) in enumerate(zip(blocks, encoded, strict=True))
        ],
    }
    return manifest, encoded


def _import_all(peer, manifest, blocks, *, generation=None, publish=True):
    from crate.db.jobs.federation_snapshot_import import (
        apply_snapshot_block,
        begin_snapshot_import,
        publish_snapshot_import,
    )

    sync_generation = generation or peer["generation"]
    begin_snapshot_import(peer["uid"], manifest, sync_generation=sync_generation)
    for index, items in enumerate(blocks):
        apply_snapshot_block(
            node_uid=peer["uid"],
            generation_uid=manifest["generation_uid"],
            block_index=index,
            items=items,
            sync_generation=sync_generation,
        )
    if publish:
        return publish_snapshot_import(
            node_uid=peer["uid"],
            generation_uid=manifest["generation_uid"],
            sync_generation=sync_generation,
        )
    return None


def _import_row(node_uid, generation_uid):
    from crate.db.queries.federation_snapshot_import import get_snapshot_import

    return get_snapshot_import(node_uid, generation_uid)


def _items(node_uid) -> dict[str, dict]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        rows = session.execute(
            text(
                "SELECT remote_entity_uid, title, deleted_at, remote_revision, "
                "last_seen_sync_session_uid::text AS sync_uid "
                "FROM federation_catalog_items WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": node_uid},
        ).mappings()
        return {row["remote_entity_uid"]: dict(row) for row in rows}


def _searchable(node_uid, query, entity_type="artist") -> set[str]:
    from crate.db.repositories.federation_catalog import search_federated_catalog

    return {
        row["remote_entity_uid"]
        for row in search_federated_catalog(
            query, entity_type, limit=100, node_uid=node_uid
        )
    }


def _dirty_sources(node_uid) -> dict[str, dict]:
    from crate.db.tx import read_scope

    with read_scope() as session:
        rows = session.execute(
            text(
                "SELECT remote_entity_uid, operation, source_revision, dedupe_key "
                "FROM global_catalog_dirty_sources "
                "WHERE node_uid = CAST(:uid AS uuid)"
            ),
            {"uid": node_uid},
        ).mappings()
        return {row["remote_entity_uid"]: dict(row) for row in rows}


def _cursor(node_uid):
    from crate.db.repositories.federation_catalog import get_cursor

    return get_cursor(node_uid)


# ── Import and publish ────────────────────────────────────────────────────


def test_blocks_import_into_source_index_and_publish(peer):
    blocks = [
        [_artist("a-1", "Radiohead"), _artist("a-2", "Portishead")],
        [_artist("a-3", "Massive Attack")],
        [
            {
                "entity_type": "track",
                "remote_entity_uid": "t-1",
                "title": "Teardrop",
                "artist": "Massive Attack",
                "album": "Mezzanine",
                "year": 1998,
                "duration_seconds": 330,
                "track_number": 3,
                "disc_number": 1,
            }
        ],
    ]
    manifest, _ = _manifest(blocks, watermark=321)
    result = _import_all(peer, manifest, blocks)

    assert result == {"items": 4, "tombstoned": 0, "watermark": 321}
    assert _searchable(peer["uid"], "radiohead") == {"a-1"}
    assert _searchable(peer["uid"], "massive", "track") == {"t-1"}
    assert _searchable(peer["uid"], "teardrop", "track") == {"t-1"}

    items = _items(peer["uid"])
    assert set(items) == {"a-1", "a-2", "a-3", "t-1"}
    row = _import_row(peer["uid"], manifest["generation_uid"])
    assert row["status"] == "published"
    assert row["published_at"] is not None
    assert row["next_block"] == 3 and row["items_applied"] == 4
    assert {item["remote_revision"] for item in items.values()} == {
        manifest["generation_uid"]
    }
    assert {item["sync_uid"] for item in items.values()} == {row["sync_session_uid"]}

    cursor = _cursor(peer["uid"])
    assert cursor["cursor"] == manifest["delta_cursor"]
    assert cursor["last_applied_cursor"] == 321
    assert cursor["snapshot_cursor"] == 321
    assert str(cursor["sync_session_uid"]) == row["sync_session_uid"]
    assert cursor["last_full_verified_at"] is not None

    dirty = _dirty_sources(peer["uid"])
    assert set(dirty) == {"a-1", "a-2", "a-3", "t-1"}
    assert {d["operation"] for d in dirty.values()} == {"upsert"}
    assert {d["source_revision"] for d in dirty.values()} == {
        manifest["generation_uid"]
    }
    assert dirty["t-1"]["dedupe_key"] == f"federated:{peer['uid']}:track:t-1"
    assert any(
        call[0] == "global_catalog_reconcile_incremental" for call in peer["dispatched"]
    )


def test_publish_marks_a_deleted_session_row_as_a_delete_source(peer):
    from crate.db.jobs.federation_snapshot_import import publish_snapshot_import
    from crate.db.repositories.federation_catalog_fence import (
        declare_catalog_maintenance_write,
    )
    from crate.db.tx import transaction_scope

    blocks = [[_artist("a-1"), _artist("a-2")]]
    manifest, _ = _manifest(blocks)
    _import_all(peer, manifest, blocks, publish=False)
    # A session row tombstoned before publish (for example by a maintenance
    # write) must not be queued for projection as an upsert.
    with transaction_scope() as session:
        declare_catalog_maintenance_write(session)
        session.execute(
            text(
                "UPDATE federation_catalog_items SET deleted_at = NOW() "
                "WHERE node_uid = CAST(:uid AS uuid) AND remote_entity_uid = 'a-2'"
            ),
            {"uid": peer["uid"]},
        )
    publish_snapshot_import(
        node_uid=peer["uid"],
        generation_uid=manifest["generation_uid"],
        sync_generation=peer["generation"],
    )
    dirty = _dirty_sources(peer["uid"])
    assert dirty["a-1"]["operation"] == "upsert"
    assert dirty["a-2"]["operation"] == "delete"


def _advance_cursor(peer, last_applied: int) -> None:
    """Move the cursor past a snapshot the way a fenced delta checkpoint does."""
    from crate.db.repositories.federation_catalog import upsert_cursor

    upsert_cursor(
        peer["uid"],
        f"delta-at-{last_applied}",
        last_applied_cursor=last_applied,
        sync_generation=peer["generation"],
    )


def test_cursor_ahead_of_watermark_refuses_begin(peer):
    from crate.db.jobs.federation_snapshot_import import (
        SnapshotSuperseded,
        begin_snapshot_import,
    )

    uid = peer["uid"]
    resumed, _ = _manifest([[_artist("a-1")]], watermark=100)
    begin_snapshot_import(uid, resumed, sync_generation=peer["generation"])
    _advance_cursor(peer, 500)

    with pytest.raises(SnapshotSuperseded):
        begin_snapshot_import(uid, resumed, sync_generation=peer["generation"])
    assert _import_row(uid, resumed["generation_uid"])["status"] == "superseded"

    fresh, _ = _manifest([[_artist("a-2")]], watermark=300)
    with pytest.raises(SnapshotSuperseded):
        begin_snapshot_import(uid, fresh, sync_generation=peer["generation"])
    assert _import_row(uid, fresh["generation_uid"]) is None
    assert _items(uid) == {}
    assert _cursor(uid)["last_applied_cursor"] == 500

    # A snapshot at or past the cursor still starts.
    current, _ = _manifest([[_artist("a-3")]], watermark=500)
    row = begin_snapshot_import(uid, current, sync_generation=peer["generation"])
    assert row["status"] == "importing"


def test_cursor_advanced_between_blocks_refuses_apply(peer):
    from crate.db.jobs.federation_snapshot_import import (
        SnapshotSuperseded,
        apply_snapshot_block,
        begin_snapshot_import,
        publish_snapshot_import,
    )
    from crate.db.repositories.federation_catalog_fence import (
        declare_catalog_maintenance_write,
    )
    from crate.db.tx import transaction_scope

    uid = peer["uid"]
    old_blocks = [[_artist("x", "Ex"), _artist("y", "Why")]]
    old_manifest, _ = _manifest(old_blocks, watermark=50)
    _import_all(peer, old_manifest, old_blocks)

    blocks = [[_artist("x", "Ex v2")], [_artist("y", "Why v2")]]
    manifest, _ = _manifest(blocks, watermark=100)
    generation_uid = manifest["generation_uid"]
    begin_snapshot_import(uid, manifest, sync_generation=peer["generation"])
    apply_snapshot_block(
        node_uid=uid,
        generation_uid=generation_uid,
        block_index=0,
        items=blocks[0],
        sync_generation=peer["generation"],
    )
    # Deltas delete y after S and move the cursor past S.
    with transaction_scope() as session:
        declare_catalog_maintenance_write(session)
        session.execute(
            text(
                "UPDATE federation_catalog_items SET deleted_at = NOW(), title = 'Why gone' "
                "WHERE node_uid = CAST(:uid AS uuid) AND remote_entity_uid = 'y'"
            ),
            {"uid": uid},
        )
    _advance_cursor(peer, 150)

    with pytest.raises(SnapshotSuperseded):
        apply_snapshot_block(
            node_uid=uid,
            generation_uid=generation_uid,
            block_index=1,
            items=blocks[1],
            sync_generation=peer["generation"],
        )
    items = _items(uid)
    assert items["y"]["deleted_at"] is not None
    assert items["y"]["title"] == "Why gone"
    row = _import_row(uid, generation_uid)
    assert row["status"] == "superseded" and row["next_block"] == 1

    with pytest.raises(SnapshotSuperseded):
        publish_snapshot_import(
            node_uid=uid,
            generation_uid=generation_uid,
            sync_generation=peer["generation"],
        )
    cursor = _cursor(uid)
    assert cursor["last_applied_cursor"] == 150
    assert cursor["cursor"] == "delta-at-150"
    assert _import_row(uid, old_manifest["generation_uid"])["status"] == "published"


def test_publish_refuses_when_the_cursor_passed_the_watermark(peer):
    from crate.db.jobs.federation_snapshot_import import (
        SnapshotSuperseded,
        publish_snapshot_import,
    )

    blocks = [[_artist("a-1")]]
    manifest, _ = _manifest(blocks, watermark=100)
    _import_all(peer, manifest, blocks, publish=False)
    _advance_cursor(peer, 101)
    with pytest.raises(SnapshotSuperseded):
        publish_snapshot_import(
            node_uid=peer["uid"],
            generation_uid=manifest["generation_uid"],
            sync_generation=peer["generation"],
        )
    assert (
        _import_row(peer["uid"], manifest["generation_uid"])["status"] == "superseded"
    )
    assert _cursor(peer["uid"])["last_applied_cursor"] == 101
    assert _dirty_sources(peer["uid"]) == {}


def test_block_item_count_mismatch_is_rejected_before_writes(peer):
    from crate.db.jobs.federation_snapshot_import import (
        apply_snapshot_block,
        begin_snapshot_import,
    )
    from crate.federation.snapshot_format import SnapshotBlockRejected

    blocks = [[_artist("a-1"), _artist("a-2")]]
    manifest, _ = _manifest(blocks)
    begin_snapshot_import(peer["uid"], manifest, sync_generation=peer["generation"])
    with pytest.raises(SnapshotBlockRejected):
        apply_snapshot_block(
            node_uid=peer["uid"],
            generation_uid=manifest["generation_uid"],
            block_index=0,
            items=blocks[0][:1],
            sync_generation=peer["generation"],
        )
    row = _import_row(peer["uid"], manifest["generation_uid"])
    assert row["next_block"] == 0 and row["items_applied"] == 0
    assert row["status"] == "importing"
    assert _items(peer["uid"]) == {}


def test_apply_writes_no_dirty_sources_before_publish(peer):
    blocks = [[_artist("a-1")]]
    manifest, _ = _manifest(blocks)
    _import_all(peer, manifest, blocks, publish=False)
    assert _dirty_sources(peer["uid"]) == {}
    assert not any(
        call[0] == "global_catalog_reconcile_incremental" for call in peer["dispatched"]
    )


def test_snapshot_rows_equal_manifest_rows(peer):
    from crate.db.repositories.federation_catalog_fence import (
        begin_catalog_sync_session,
    )
    from crate.db.repositories.federation_manifest_import import (
        apply_federation_manifest_page,
    )
    from crate.db.tx import read_scope, transaction_scope

    items = [
        {
            "entity_type": "track",
            "remote_entity_uid": "t-1",
            "title": 'Comma, "quote"\nnew line \\N é',
            "artist": "",
            "album": None,
            "year": 2001,
            "duration": 245.7,
            "track_number": 7,
            "disc_number": None,
            "isrc": "GBAYE0000001",
            "nested": {"a": [1, 2, None]},
        },
        {"entity_type": "artist", "remote_entity_uid": "a-1", "name": "Named"},
        {"entity_type": "artist", "remote_entity_uid": "a-2", "title": ""},
        {
            "entity_type": "album",
            "remote_entity_uid": "al-1",
            "title": "NULL",
            "artist": 42,
            "album": True,
            "year": "1999",
            "duration_seconds": None,
        },
    ]
    other = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, other)
    other_generation = begin_catalog_sync_session(other)
    apply_federation_manifest_page(
        node_uid=other,
        items=items,
        revision="manifest-revision",
        sync_session_uid=str(uuid.uuid4()),
        sync_generation=other_generation,
    )
    manifest, _ = _manifest([items])
    _import_all(peer, manifest, [items], publish=False)

    def rows(node_uid):
        with read_scope() as session:
            return {
                row["remote_entity_uid"]: row["doc"]
                for row in session.execute(
                    text(
                        "SELECT remote_entity_uid, to_jsonb(item) - 'id' - 'node_uid'"
                        " - 'remote_revision' - 'last_seen_sync_session_uid'"
                        " - 'indexed_at' - 'created_at' - 'updated_at' AS doc "
                        "FROM federation_catalog_items item "
                        "WHERE node_uid = CAST(:uid AS uuid)"
                    ),
                    {"uid": node_uid},
                ).mappings()
            }

    manifest_rows, snapshot_rows = rows(other), rows(peer["uid"])
    assert set(snapshot_rows) == {"t-1", "a-1", "a-2", "al-1"}
    assert snapshot_rows == manifest_rows
    # NULLs round-trip as NULL and empty strings stay empty through the COPY.
    assert snapshot_rows["a-2"]["title"] == ""
    assert snapshot_rows["a-2"]["year"] is None
    assert snapshot_rows["t-1"]["artist"] == ""
    assert snapshot_rows["t-1"]["album"] is None
    assert snapshot_rows["al-1"]["title"] == "NULL"
    assert snapshot_rows["al-1"]["album"] == "true"
    assert snapshot_rows["t-1"]["title"] == items[0]["title"]


def test_two_blocks_apply_in_one_transaction(peer):
    from crate.db.jobs.federation_snapshot_import import (
        apply_snapshot_block,
        begin_snapshot_import,
    )
    from crate.db.tx import transaction_scope

    blocks = [[_artist("a-1")], [_artist("a-2")]]
    manifest, _ = _manifest(blocks)
    begin_snapshot_import(peer["uid"], manifest, sync_generation=peer["generation"])
    with transaction_scope() as session:
        for index, items in enumerate(blocks):
            assert (
                apply_snapshot_block(
                    node_uid=peer["uid"],
                    generation_uid=manifest["generation_uid"],
                    block_index=index,
                    items=items,
                    sync_generation=peer["generation"],
                    session=session,
                )
                == 1
            )
    assert set(_items(peer["uid"])) == {"a-1", "a-2"}
    assert _import_row(peer["uid"], manifest["generation_uid"])["next_block"] == 2


# ── Resume, ordering and fencing ──────────────────────────────────────────


def test_resume_after_restart_skips_applied_blocks(peer):
    from crate.db.jobs.federation_snapshot_import import (
        apply_snapshot_block,
        begin_snapshot_import,
        publish_snapshot_import,
    )
    from crate.db.repositories.federation_catalog_fence import (
        begin_catalog_sync_session,
    )

    blocks = [[_artist("a-1")], [_artist("a-2"), _artist("a-3")], [_artist("a-4")]]
    manifest, _ = _manifest(blocks)
    uid, generation_uid = peer["uid"], manifest["generation_uid"]
    first = begin_snapshot_import(uid, manifest, sync_generation=peer["generation"])
    assert first["status"] == "importing" and first["next_block"] == 0

    def apply(index, generation):
        return apply_snapshot_block(
            node_uid=uid,
            generation_uid=generation_uid,
            block_index=index,
            items=blocks[index],
            sync_generation=generation,
        )

    assert apply(0, peer["generation"]) == 1
    assert apply(1, peer["generation"]) == 2
    assert apply(1, peer["generation"]) == 0
    assert _import_row(uid, generation_uid)["items_applied"] == 3

    # The worker restarts: a new sync session resumes the same generation.
    restarted = begin_catalog_sync_session(uid)
    refreshed = dict(manifest)
    refreshed["blocks"] = [
        dict(b, token=f"fresh-{b['index']}") for b in manifest["blocks"]
    ]
    resumed = begin_snapshot_import(uid, refreshed, sync_generation=restarted)
    assert resumed["next_block"] == 2
    assert resumed["items_applied"] == 3
    assert resumed["sync_session_uid"] == first["sync_session_uid"]
    assert resumed["sync_generation"] == restarted
    assert resumed["status"] == "importing"
    # M2: the fresh tokens are used by this run only, never stored.
    assert "token" not in resumed["manifest_json"]["blocks"][0]

    assert apply(0, restarted) == 0
    assert apply(2, restarted) == 1
    result = publish_snapshot_import(
        node_uid=uid, generation_uid=generation_uid, sync_generation=restarted
    )
    assert result["items"] == 4
    assert result["tombstoned"] == 0
    assert set(_items(uid)) == {"a-1", "a-2", "a-3", "a-4"}


def test_out_of_order_block_is_refused(peer):
    from crate.db.jobs.federation_snapshot_import import (
        SnapshotOutOfOrder,
        apply_snapshot_block,
        begin_snapshot_import,
    )

    blocks = [[_artist("a-1")], [_artist("a-2")]]
    manifest, _ = _manifest(blocks)
    begin_snapshot_import(peer["uid"], manifest, sync_generation=peer["generation"])
    with pytest.raises(SnapshotOutOfOrder):
        apply_snapshot_block(
            node_uid=peer["uid"],
            generation_uid=manifest["generation_uid"],
            block_index=1,
            items=blocks[1],
            sync_generation=peer["generation"],
        )
    assert _items(peer["uid"]) == {}
    assert _import_row(peer["uid"], manifest["generation_uid"])["next_block"] == 0


def test_stale_session_cannot_apply_or_publish(peer):
    from crate.db.jobs.federation_snapshot_import import (
        apply_snapshot_block,
        begin_snapshot_import,
        fail_snapshot_import,
        publish_snapshot_import,
    )
    from crate.db.repositories.federation_catalog_fence import (
        CatalogSyncFenced,
        begin_catalog_sync_session,
    )

    uid, stale = peer["uid"], peer["generation"]
    # A previously published generation the stale session must not tombstone.
    old_blocks = [[_artist("keep"), _artist("gone")]]
    old_manifest, _ = _manifest(old_blocks, watermark=50)
    _import_all(peer, old_manifest, old_blocks)

    blocks = [[_artist("keep", "Keep v2")], [_artist("new")]]
    manifest, _ = _manifest(blocks, watermark=100)
    generation_uid = manifest["generation_uid"]
    begin_snapshot_import(uid, manifest, sync_generation=stale)
    apply_snapshot_block(
        node_uid=uid,
        generation_uid=generation_uid,
        block_index=0,
        items=blocks[0],
        sync_generation=stale,
    )
    current = begin_catalog_sync_session(uid)
    assert current == stale + 1
    items_before = _items(uid)
    import_before = _import_row(uid, generation_uid)
    cursor_before = _cursor(uid)
    dirty_before = _dirty_sources(uid)

    with pytest.raises(CatalogSyncFenced):
        apply_snapshot_block(
            node_uid=uid,
            generation_uid=generation_uid,
            block_index=1,
            items=blocks[1],
            sync_generation=stale,
        )
    with pytest.raises(CatalogSyncFenced):
        publish_snapshot_import(
            node_uid=uid, generation_uid=generation_uid, sync_generation=stale
        )
    with pytest.raises(CatalogSyncFenced):
        begin_snapshot_import(uid, manifest, sync_generation=stale)
    with pytest.raises(CatalogSyncFenced):
        fail_snapshot_import(uid, generation_uid, "boom", sync_generation=stale)

    assert _items(uid) == items_before
    assert items_before["gone"]["deleted_at"] is None
    assert _import_row(uid, generation_uid) == import_before
    assert _cursor(uid)["cursor"] == cursor_before["cursor"]
    assert _cursor(uid)["sync_session_uid"] == cursor_before["sync_session_uid"]
    assert _dirty_sources(uid) == dirty_before
    published = _import_row(uid, old_manifest["generation_uid"])
    assert published["status"] == "published"


def test_previous_generation_stays_readable_until_publish(peer):
    from crate.db.jobs.federation_snapshot_import import (
        apply_snapshot_block,
        begin_snapshot_import,
        publish_snapshot_import,
    )

    uid = peer["uid"]
    old_blocks = [[_artist("keep", "Keepsake"), _artist("gone", "Goner")]]
    old_manifest, _ = _manifest(old_blocks, watermark=50)
    _import_all(peer, old_manifest, old_blocks)
    assert _searchable(uid, "goner") == {"gone"}

    blocks = [[_artist("keep", "Keepsake")], [_artist("fresh", "Freshman")]]
    manifest, _ = _manifest(blocks, watermark=90)
    begin_snapshot_import(uid, manifest, sync_generation=peer["generation"])
    assert _searchable(uid, "goner") == {"gone"}
    for index, items in enumerate(blocks):
        apply_snapshot_block(
            node_uid=uid,
            generation_uid=manifest["generation_uid"],
            block_index=index,
            items=items,
            sync_generation=peer["generation"],
        )
        assert _searchable(uid, "goner") == {"gone"}
        assert _items(uid)["gone"]["deleted_at"] is None

    result = publish_snapshot_import(
        node_uid=uid,
        generation_uid=manifest["generation_uid"],
        sync_generation=peer["generation"],
    )
    assert result == {"items": 2, "tombstoned": 1, "watermark": 90}
    assert _searchable(uid, "goner") == set()
    assert _items(uid)["gone"]["deleted_at"] is not None
    assert _searchable(uid, "freshman") == {"fresh"}
    assert _dirty_sources(uid)["gone"]["operation"] == "delete"
    assert _import_row(uid, old_manifest["generation_uid"])["status"] == "superseded"
    assert _import_row(uid, manifest["generation_uid"])["status"] == "published"


def test_older_generation_never_overwrites_newer(peer):
    from crate.db.jobs.federation_snapshot_import import (
        SnapshotSuperseded,
        begin_snapshot_import,
        publish_snapshot_import,
    )
    from crate.db.tx import transaction_scope

    uid = peer["uid"]
    older_blocks = [[_artist("a-1", "Older")]]
    older, _ = _manifest(older_blocks, watermark=100)
    _import_all(peer, older, older_blocks, publish=False)

    newer_blocks = [[_artist("a-1", "Newer")]]
    newer, _ = _manifest(newer_blocks, watermark=200)
    _import_all(peer, newer, newer_blocks)
    # Starting the newer import superseded the older one.
    assert _import_row(uid, older["generation_uid"])["status"] == "superseded"

    # A lower watermark cannot start once a newer generation is published.
    with pytest.raises(SnapshotSuperseded):
        begin_snapshot_import(uid, older, sync_generation=peer["generation"])

    # Even if a race left the older import 'importing', publish refuses it.
    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE federation_snapshot_imports SET status = 'importing' "
                "WHERE node_uid = CAST(:n AS uuid) AND generation_uid = CAST(:g AS uuid)"
            ),
            {"n": uid, "g": older["generation_uid"]},
        )
    published_before = _import_row(uid, newer["generation_uid"])
    cursor_before = _cursor(uid)
    with pytest.raises(SnapshotSuperseded):
        publish_snapshot_import(
            node_uid=uid,
            generation_uid=older["generation_uid"],
            sync_generation=peer["generation"],
        )
    assert _import_row(uid, older["generation_uid"])["status"] == "superseded"
    assert _import_row(uid, newer["generation_uid"]) == published_before
    assert _cursor(uid)["cursor"] == cursor_before["cursor"]
    assert _cursor(uid)["last_applied_cursor"] == 200
    assert _items(uid)["a-1"]["title"] == "Newer"


def test_begin_supersedes_another_importing_generation(peer):
    from crate.db.jobs.federation_snapshot_import import begin_snapshot_import

    first, _ = _manifest([[_artist("a-1")]], watermark=100)
    second, _ = _manifest([[_artist("a-1")]], watermark=150)
    begin_snapshot_import(peer["uid"], first, sync_generation=peer["generation"])
    row = begin_snapshot_import(peer["uid"], second, sync_generation=peer["generation"])
    assert row["status"] == "importing"
    assert row["generation_uid"] == second["generation_uid"]
    assert _import_row(peer["uid"], first["generation_uid"])["status"] == "superseded"


def test_publish_refuses_incomplete_import(peer):
    from crate.db.jobs.federation_snapshot_import import (
        SnapshotIncomplete,
        apply_snapshot_block,
        begin_snapshot_import,
        publish_snapshot_import,
    )

    uid = peer["uid"]
    old_blocks = [[_artist("gone")]]
    old_manifest, _ = _manifest(old_blocks, watermark=10)
    _import_all(peer, old_manifest, old_blocks)
    cursor_before = _cursor(uid)

    blocks = [[_artist("a-1")], [_artist("a-2")]]
    manifest, _ = _manifest(blocks, watermark=20)
    begin_snapshot_import(uid, manifest, sync_generation=peer["generation"])
    apply_snapshot_block(
        node_uid=uid,
        generation_uid=manifest["generation_uid"],
        block_index=0,
        items=blocks[0],
        sync_generation=peer["generation"],
    )
    with pytest.raises(SnapshotIncomplete):
        publish_snapshot_import(
            node_uid=uid,
            generation_uid=manifest["generation_uid"],
            sync_generation=peer["generation"],
        )
    assert _import_row(uid, manifest["generation_uid"])["status"] == "importing"
    assert _items(uid)["gone"]["deleted_at"] is None
    assert _cursor(uid)["cursor"] == cursor_before["cursor"]
    assert _import_row(uid, old_manifest["generation_uid"])["status"] == "published"


def test_publish_refuses_item_count_mismatch(peer):
    from crate.db.jobs.federation_snapshot_import import (
        SnapshotIncomplete,
        publish_snapshot_import,
    )

    blocks = [[_artist("a-1"), _artist("a-2")]]
    manifest, _ = _manifest(blocks)
    manifest["total_items"] = 3
    _import_all(peer, manifest, blocks, publish=False)
    with pytest.raises(SnapshotIncomplete):
        publish_snapshot_import(
            node_uid=peer["uid"],
            generation_uid=manifest["generation_uid"],
            sync_generation=peer["generation"],
        )
    assert _import_row(peer["uid"], manifest["generation_uid"])["status"] == "importing"


def test_fail_snapshot_import_marks_the_row_failed(peer):
    from crate.db.jobs.federation_snapshot_import import (
        SnapshotSuperseded,
        apply_snapshot_block,
        begin_snapshot_import,
        fail_snapshot_import,
    )

    blocks = [[_artist("a-1")]]
    manifest, _ = _manifest(blocks)
    begin_snapshot_import(peer["uid"], manifest, sync_generation=peer["generation"])
    fail_snapshot_import(
        peer["uid"],
        manifest["generation_uid"],
        "snapshot_scope_changed",
        sync_generation=peer["generation"],
    )
    row = _import_row(peer["uid"], manifest["generation_uid"])
    assert row["status"] == "failed" and row["error"] == "snapshot_scope_changed"
    with pytest.raises(SnapshotSuperseded):
        apply_snapshot_block(
            node_uid=peer["uid"],
            generation_uid=manifest["generation_uid"],
            block_index=0,
            items=blocks[0],
            sync_generation=peer["generation"],
        )
    assert _items(peer["uid"]) == {}

    # Offered again, a failed generation restarts at block 0 under a new session.
    restarted = begin_snapshot_import(
        peer["uid"], manifest, sync_generation=peer["generation"]
    )
    assert restarted["status"] == "importing" and restarted["error"] is None
    assert restarted["next_block"] == 0 and restarted["items_applied"] == 0
    assert restarted["sync_session_uid"] != row["sync_session_uid"]


# ── Download verification ─────────────────────────────────────────────────


def _public_resolver(host: str, port: int, **kwargs):
    del host, kwargs
    return [
        (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            ("93.184.216.34", port),
        )
    ]


class _Server:
    """Serves block responses through the real SignedFederationClient.stream."""

    def __init__(self, monkeypatch, respond):
        from crate.federation import snapshot_import
        from crate.federation.client import SignedFederationClient
        from crate.federation.url_policy import FederationURLPolicy

        self.requests: list[httpx.Request] = []
        self.chunks_sent = 0

        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return respond(self, request)

        monkeypatch.setattr(
            "crate.federation.client.build_signed_headers",
            lambda **kwargs: {"Host": "peer.example.test", "X-Signed": "yes"},
        )

        def client_for(peer, local_node):
            return SignedFederationClient(
                base_url=peer["api_base_url"],
                node_id=local_node["node_uid"],
                key_id=local_node["active_key_id"],
                private_key_ref=local_node["private_key_ref"],
                policy=FederationURLPolicy(resolver=_public_resolver),
                client=httpx.Client(transport=httpx.MockTransport(handler)),
            )

        monkeypatch.setattr(snapshot_import, "_block_client", client_for)

    def chunked(self, data: bytes, size: int):
        for start in range(0, len(data), size):
            self.chunks_sent += 1
            yield data[start : start + size]


PEER_HTTP = {
    "node_uid": "11111111-1111-1111-1111-111111111111",
    "api_base_url": "https://peer.example.test",
}


def test_download_block_returns_verified_bytes(monkeypatch):
    from crate.federation.snapshot_import import download_block

    manifest, encoded = _manifest([[_artist("a-1")]])
    server = _Server(monkeypatch, lambda s, r: httpx.Response(200, content=encoded[0]))
    data = download_block(
        PEER_HTTP,
        LOCAL,
        manifest["blocks"][0],
        generation_uid=manifest["generation_uid"],
    )
    assert data == encoded[0]
    request = server.requests[0]
    assert request.url.path == (
        f"/api/federation/v1/catalog/snapshot/blocks/{manifest['generation_uid']}/0"
    )
    assert request.url.params["token"] == "token-0"
    assert request.headers["X-Signed"] == "yes"


def test_corrupt_block_is_rejected_without_writes(peer, monkeypatch):
    from crate.db.jobs.federation_snapshot_import import begin_snapshot_import
    from crate.federation.snapshot_format import SnapshotBlockRejected
    from crate.federation.snapshot_import import download_block

    blocks = [[_artist("a-1"), _artist("a-2")]]
    manifest, encoded = _manifest(blocks)
    begin_snapshot_import(peer["uid"], manifest, sync_generation=peer["generation"])
    block = manifest["blocks"][0]
    corrupt = bytearray(encoded[0])
    corrupt[len(corrupt) // 2] ^= 0xFF
    cases = {
        "digest": bytes(corrupt),
        "truncated": encoded[0][:-4],
        "oversized": encoded[0] + b"extra",
    }
    for name, body in cases.items():
        _Server(monkeypatch, lambda s, r, body=body: httpx.Response(200, content=body))
        with pytest.raises(SnapshotBlockRejected):
            download_block(
                PEER_HTTP, LOCAL, block, generation_uid=manifest["generation_uid"]
            )
        assert (
            _import_row(peer["uid"], manifest["generation_uid"])["next_block"] == 0
        ), name
    assert _items(peer["uid"]) == {}


def test_download_stops_reading_past_the_block_size_limit(monkeypatch):
    from crate.federation import snapshot_import
    from crate.federation.snapshot_format import SnapshotBlockRejected

    monkeypatch.setattr(snapshot_import, "SNAPSHOT_MAX_BLOCK_BYTES", 1024)
    manifest, _ = _manifest([[_artist("a-1")]])
    block = dict(manifest["blocks"][0], bytes=1024)
    server = _Server(
        monkeypatch,
        lambda s, r: httpx.Response(200, content=s.chunked(b"x" * 100_000, 256)),
    )
    with pytest.raises(SnapshotBlockRejected):
        snapshot_import.download_block(
            PEER_HTTP, LOCAL, block, generation_uid=manifest["generation_uid"]
        )
    assert server.chunks_sent < 10


def test_download_refuses_a_manifest_block_above_the_limit(monkeypatch):
    from crate.federation import snapshot_import
    from crate.federation.snapshot_format import SnapshotBlockRejected

    manifest, _ = _manifest([[_artist("a-1")]])
    block = dict(
        manifest["blocks"][0], bytes=snapshot_import.SNAPSHOT_MAX_BLOCK_BYTES + 1
    )
    server = _Server(monkeypatch, lambda s, r: httpx.Response(200, content=b""))
    with pytest.raises(SnapshotBlockRejected):
        snapshot_import.download_block(
            PEER_HTTP, LOCAL, block, generation_uid=manifest["generation_uid"]
        )
    assert server.requests == []


def test_malformed_line_rejects_block(peer, monkeypatch):
    import gzip

    from crate.db.jobs.federation_snapshot_import import begin_snapshot_import
    from crate.federation.snapshot_format import SnapshotBlockRejected, decode_block
    from crate.federation.snapshot_import import download_block

    body = gzip.compress(
        (json.dumps(_artist("a-1")) + "\n{not json\n").encode(), mtime=0
    )
    manifest, _ = _manifest([[_artist("a-1"), _artist("a-2")]])
    manifest["blocks"][0].update(bytes=len(body), sha256=block_digest(body))
    begin_snapshot_import(peer["uid"], manifest, sync_generation=peer["generation"])
    _Server(monkeypatch, lambda s, r: httpx.Response(200, content=body))

    data = download_block(
        PEER_HTTP,
        LOCAL,
        manifest["blocks"][0],
        generation_uid=manifest["generation_uid"],
    )
    with pytest.raises(SnapshotBlockRejected):
        decode_block(data)
    assert _import_row(peer["uid"], manifest["generation_uid"])["next_block"] == 0
    assert _items(peer["uid"]) == {}


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (
            410,
            {"code": "snapshot_scope_changed", "message": "x"},
            "SnapshotScopeChanged",
        ),
        (410, {"code": "snapshot_retired", "message": "x"}, "SnapshotRetired"),
    ],
)
def test_download_maps_gone_codes(monkeypatch, status, body, expected):
    from crate.federation import snapshot_format
    from crate.federation.snapshot_import import download_block

    manifest, _ = _manifest([[_artist("a-1")]])
    _Server(monkeypatch, lambda s, r: httpx.Response(status, json=body))
    with pytest.raises(getattr(snapshot_format, expected)):
        download_block(
            PEER_HTTP,
            LOCAL,
            manifest["blocks"][0],
            generation_uid=manifest["generation_uid"],
        )


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (403, {"detail": {"code": "invalid_snapshot_token", "message": "expired"}}),
        (410, {"code": "something_else"}),
        (500, {"detail": "boom"}),
    ],
)
def test_download_raises_http_errors_for_other_failures(monkeypatch, status, body):
    from crate.federation.snapshot_import import download_block

    manifest, _ = _manifest([[_artist("a-1")]])
    _Server(monkeypatch, lambda s, r: httpx.Response(status, json=body))
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        download_block(
            PEER_HTTP,
            LOCAL,
            manifest["blocks"][0],
            generation_uid=manifest["generation_uid"],
        )
    assert excinfo.value.response.status_code == status


def test_stored_manifest_never_keeps_block_tokens(peer):
    """M2: tokens are per-run and never read back, so they are not stored
    (and cannot reach a logged SQL error). A resume still completes, since
    each run brings its own fresh manifest."""
    from crate.db.jobs.federation_snapshot_import import (
        apply_snapshot_block,
        begin_snapshot_import,
        publish_snapshot_import,
    )

    blocks = [[_artist("a-1")], [_artist("a-2")]]
    manifest, _ = _manifest(blocks, watermark=30)

    def stored_blocks() -> list[dict]:
        return _import_row(peer["uid"], manifest["generation_uid"])["manifest_json"][
            "blocks"
        ]

    begin_snapshot_import(peer["uid"], manifest, sync_generation=peer["generation"])
    assert manifest["blocks"][0]["token"] == "token-0"  # the caller's copy is intact
    assert stored_blocks() and all("token" not in b for b in stored_blocks())
    apply_snapshot_block(
        node_uid=peer["uid"],
        generation_uid=manifest["generation_uid"],
        block_index=0,
        items=blocks[0],
        sync_generation=peer["generation"],
    )

    fresh = {
        **manifest,
        "blocks": [{**b, "token": f"fresh-{b['index']}"} for b in manifest["blocks"]],
    }
    row = begin_snapshot_import(peer["uid"], fresh, sync_generation=peer["generation"])
    assert row["next_block"] == 1
    assert all("token" not in b for b in stored_blocks())
    apply_snapshot_block(
        node_uid=peer["uid"],
        generation_uid=manifest["generation_uid"],
        block_index=1,
        items=blocks[1],
        sync_generation=peer["generation"],
    )
    published = publish_snapshot_import(
        node_uid=peer["uid"],
        generation_uid=manifest["generation_uid"],
        sync_generation=peer["generation"],
    )
    assert published["items"] == 2
