"""FED3: the owner's snapshot writer."""

from __future__ import annotations

import uuid

from crate.db.jobs.federation_catalog_changes import publish_pending_catalog_changes
from crate.db.queries.federation_catalog_snapshots import get_catalog_snapshot
from crate.db.queries.federation_manifest import list_federation_manifest_rows
from crate.db.tx import read_scope, transaction_scope
from sqlalchemy import text

from crate.federation.catalog_items import shape_manifest_item
from crate.federation.catalog_scope import catalog_policy_params, catalog_scope_digest
from crate.federation import snapshot_builder
from crate.federation.snapshot_builder import build_catalog_snapshot, snapshot_root
from crate.federation.snapshot_format import (
    SNAPSHOT_CONTRACT,
    block_digest,
    decode_block,
)


def _seed_album(
    pg_db, i: int, artist: str = "Snap Artist", uid: str | None = None
) -> str:
    uid = uid or str(uuid.uuid4())
    pg_db.upsert_artist({"name": artist})
    pg_db.upsert_album(
        {
            "artist": artist,
            "name": f"Album {i:02d}",
            "path": f"/music/{artist}/Album {i:02d}",
            "track_count": 0,
            "entity_uid": uid,
        }
    )
    return uid


def _read_blocks(root, row) -> list[dict]:
    items: list[dict] = []
    for meta in row["blocks"]:
        data = (root / row["storage_dir"] / meta["file"]).read_bytes()
        assert block_digest(data) == meta["sha256"]
        items.extend(decode_block(data))
    return items


def _manifest(policy: dict, include_genres: bool) -> list[dict]:
    params = catalog_policy_params(policy)
    out, after_type, after_uid = [], "", ""
    while True:
        rows = list_federation_manifest_rows(
            after_entity_type=after_type,
            after_entity_uid=after_uid,
            limit=50,
            policy_params=params,
        )
        for row in rows:
            item = shape_manifest_item(
                row, policy=policy, include_genres=include_genres
            )
            if item is not None:
                out.append(item)
        if len(rows) < 50:
            return out
        after_type, after_uid = rows[-1]["entity_type"], rows[-1]["remote_entity_uid"]


def test_blocks_equal_catalogue_at_watermark_despite_concurrent_writes(
    pg_db, tmp_path, monkeypatch
):
    # Small pages so later pages are queried after the concurrent commit.
    monkeypatch.setattr(snapshot_builder, "_PAGE_SIZE", 4)
    # Fixed uids keep keyset order known: the late album and the renamed one
    # both sort after the first blocks, so a non-pinned reader would see them.
    for i in range(12):
        _seed_album(pg_db, i, uid=f"00000000-0000-4000-8000-{i:012d}")
    publish_pending_catalog_changes()
    expected = _manifest({}, True)
    assert sum(1 for i in expected if i["entity_type"] == "album") == 12

    late: dict = {}

    def on_block(index: int) -> None:
        if index != 0:
            return
        late["uid"] = _seed_album(pg_db, 99, uid="00000000-0000-4000-8000-000000000999")
        with transaction_scope() as session:
            session.execute(
                text(
                    "UPDATE library_albums SET name = 'Renamed' WHERE name = 'Album 11'"
                )
            )
        publish_pending_catalog_changes()

    row = build_catalog_snapshot(
        {}, True, root=tmp_path, block_items=5, on_block=on_block
    )
    items = _read_blocks(tmp_path, row)
    assert items == expected
    assert late["uid"] not in {i["remote_entity_uid"] for i in items}
    assert any(i.get("title") == "Album 11" for i in items)
    assert not any(i.get("title") == "Renamed" for i in items)
    assert len(row["blocks"]) == -(-len(expected) // 5)
    assert row["total_items"] == len(expected)
    assert row["contract"] == SNAPSHOT_CONTRACT
    assert row["storage_dir"] == str(row["generation_uid"])
    assert not list(tmp_path.glob(".tmp-*"))

    with read_scope() as session:
        late_seqs = (
            session.execute(
                text(
                    "SELECT sequence FROM federation_catalog_changes "
                    "WHERE entity_uid = :uid"
                ),
                {"uid": late["uid"]},
            )
            .scalars()
            .all()
        )
    assert late_seqs and min(late_seqs) > row["watermark"]
    assert get_catalog_snapshot(str(row["generation_uid"]))["blocks"] == row["blocks"]


def test_scope_isolation(pg_db, tmp_path):
    kept = _seed_album(pg_db, 1)
    denied = _seed_album(pg_db, 2)
    publish_pending_catalog_changes()
    narrow = {"catalog_filter": {"deny_entity_uids": [denied]}}
    wide = build_catalog_snapshot({}, True, root=tmp_path)
    small = build_catalog_snapshot(narrow, True, root=tmp_path)
    assert wide["scope_digest"] != small["scope_digest"]
    assert small["scope_digest"] == catalog_scope_digest(narrow)
    uids = {i["remote_entity_uid"] for i in _read_blocks(tmp_path, small)}
    assert kept in uids and denied not in uids
    assert denied in {i["remote_entity_uid"] for i in _read_blocks(tmp_path, wide)}


def test_empty_scope_yields_one_empty_block(pg_db, tmp_path):
    row = build_catalog_snapshot({}, False, root=tmp_path)
    assert row["total_items"] == 0
    assert len(row["blocks"]) == 1
    assert _read_blocks(tmp_path, row) == []


def test_failure_removes_tmp_dir_and_records_nothing(pg_db, tmp_path):
    _seed_album(pg_db, 1)

    def boom(_index: int) -> None:
        raise RuntimeError("boom")

    try:
        build_catalog_snapshot({}, True, root=tmp_path, on_block=boom)
    except RuntimeError:
        pass
    else:
        raise AssertionError("expected failure")
    assert list(tmp_path.iterdir()) == []


def test_snapshot_root_is_under_cache_root(monkeypatch, tmp_path):
    monkeypatch.setenv("CACHE_DIR", str(tmp_path))
    assert snapshot_root() == tmp_path.resolve() / "federation-snapshots"


def test_oversized_block_fails_build_and_cleans_up(pg_db, tmp_path, monkeypatch):
    _seed_album(pg_db, 1)
    monkeypatch.setattr(snapshot_builder, "SNAPSHOT_MAX_BLOCK_BYTES", 10)
    try:
        build_catalog_snapshot({}, True, root=tmp_path)
    except ValueError:
        pass
    else:
        raise AssertionError("expected failure")
    assert list(tmp_path.iterdir()) == []
    with read_scope() as session:
        assert (
            session.execute(
                text("SELECT count(*) FROM federation_catalog_snapshots")
            ).scalar_one()
            == 0
        )
