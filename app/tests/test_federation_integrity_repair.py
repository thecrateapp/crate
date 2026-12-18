"""FED7 Task 4: receiver bucket digests and fenced bucket repair.

The owner library and the receiver's replica share one PostgreSQL database:
the owner is the local library (``library_*``), the replica is the
``federation_catalog_items`` rows of a peer node fed with the owner's real
manifest items, delta payloads and bucket responses.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from crate.db.jobs.federation_catalog_changes import (
    _payload_revision,
    catalog_high_water_mark,
    load_local_catalog_payload,
    publish_pending_catalog_changes,
)
from crate.db.jobs.federation_catalog_snapshots import snapshot_read_session
from crate.db.jobs.global_catalog_reconciliation import apply_federation_delta_page
from crate.db.repositories.federation_catalog_fence import (
    CatalogSyncFenced,
    begin_catalog_sync_session,
    fence_catalog_sync_write,
)
from crate.db.repositories.federation_manifest_import import (
    apply_federation_manifest_page,
)
from crate.db.tx import read_scope, transaction_scope
from crate.federation.catalog_scope import catalog_scope_digest
from crate.federation.integrity_builder import build_catalog_digest_set
from crate.federation.snapshot_builder import iter_scope_manifest_items
from tests.conftest import approve_federation_node

OPEN: dict = {}
DIGEST = catalog_scope_digest(OPEN)
CURSOR_COLUMNS = (
    "cursor",
    "last_applied_cursor",
    "snapshot_cursor",
    "sync_session_uid",
    "full_sync_completed_at",
    "sync_generation",
)


# ── Shared helpers (also imported by test_federation_integrity_check) ─────


def seed_owner(pg_db, *, artists: int = 3, albums: int = 5, tracks: int = 40) -> None:
    for a in range(artists):
        pg_db.upsert_artist({"name": f"Artist {a}"})
    album_rows = []
    for i in range(albums):
        artist = f"Artist {i % artists}"
        album_rows.append(
            (
                artist,
                f"Album {i}",
                pg_db.upsert_album(
                    {
                        "artist": artist,
                        "name": f"Album {i}",
                        "path": f"/music/{artist}/Album {i}",
                        "track_count": 0,
                        "entity_uid": str(uuid.uuid4()),
                    }
                ),
            )
        )
    for t in range(tracks):
        artist, album, album_id = album_rows[t % albums]
        pg_db.upsert_track(
            {
                "album_id": album_id,
                "artist": artist,
                "album": album,
                "filename": f"t{t}.flac",
                "title": f"Song {t}",
                "path": f"/music/{artist}/{album}/t{t}.flac",
                "duration": 100.0,
                "format": "flac",
                "track_number": t,
                "entity_uid": str(uuid.uuid4()),
            }
        )
    publish_pending_catalog_changes()


def new_peer() -> tuple[str, int]:
    node_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, node_uid)
        generation = begin_catalog_sync_session(node_uid, session=session)
    return node_uid, generation


def wire(value):
    """What a JSON round trip over HTTP leaves of a value."""
    return json.loads(json.dumps(value, default=str))


def owner_items() -> list[dict]:
    with snapshot_read_session() as session:
        return wire(list(iter_scope_manifest_items(OPEN, True, session=session)))


def replicate(node_uid: str, generation: int, items: list[dict]) -> None:
    """Write the owner's state as a manifest or snapshot import does."""
    session_uid = str(uuid.uuid4())
    for start in range(0, len(items), 500):
        apply_federation_manifest_page(
            node_uid=node_uid,
            items=items[start : start + 500],
            revision="2026-11-29T00:00:00+00:00",
            sync_session_uid=session_uid,
            sync_generation=generation,
        )


def set_applied_cursor(node_uid: str, generation: int, sequence: int) -> None:
    """Record a delta heartbeat at ``sequence`` (raises it, never lowers it)."""
    apply_federation_delta_page(
        node_uid=node_uid,
        items=[],
        next_cursor=f"delta-cursor-{sequence}-" + "x" * 48,
        last_sequence=sequence,
        sync_generation=generation,
    )


def force_applied_cursor(node_uid: str, generation: int, sequence: int) -> None:
    with transaction_scope() as session:
        fence_catalog_sync_write(session, node_uid, generation)
        session.execute(
            text(
                "UPDATE federation_catalog_cursors SET last_applied_cursor = :s "
                "WHERE node_uid = CAST(:n AS uuid)"
            ),
            {"s": sequence, "n": node_uid},
        )


def write_rows(node_uid: str, generation: int, sql: str, params: dict) -> None:
    """Corrupt the replica under the fence, as no production writer would."""
    with transaction_scope() as session:
        fence_catalog_sync_write(session, node_uid, generation)
        session.execute(text(sql), {"n": node_uid, **params})


def item_rows(node_uid: str) -> list[dict]:
    with read_scope() as session:
        return [
            dict(row)
            for row in session.execute(
                text(
                    "SELECT entity_type, remote_entity_uid, title, artist, album, "
                    "year, track_number, disc_number, deleted_at, remote_revision "
                    "FROM federation_catalog_items "
                    "WHERE node_uid = CAST(:n AS uuid) "
                    "ORDER BY entity_type, remote_entity_uid"
                ),
                {"n": node_uid},
            ).mappings()
        ]


def cursor_row(node_uid: str) -> dict:
    with read_scope() as session:
        return dict(
            session.execute(
                text(
                    "SELECT * FROM federation_catalog_cursors "
                    "WHERE node_uid = CAST(:n AS uuid)"
                ),
                {"n": node_uid},
            )
            .mappings()
            .one()
        )


def dirty_sources(node_uid: str) -> dict[str, str]:
    with read_scope() as session:
        return {
            str(row["remote_entity_uid"]): str(row["operation"])
            for row in session.execute(
                text(
                    "SELECT remote_entity_uid, operation "
                    "FROM global_catalog_dirty_sources "
                    "WHERE node_uid = CAST(:n AS uuid)"
                ),
                {"n": node_uid},
            ).mappings()
        }


def clear_dirty_sources(node_uid: str) -> None:
    with transaction_scope() as session:
        session.execute(
            text(
                "DELETE FROM global_catalog_dirty_sources "
                "WHERE node_uid = CAST(:n AS uuid)"
            ),
            {"n": node_uid},
        )


def patch_owner_api(monkeypatch, peer_uid: str = "owner-view") -> None:
    """Let the real integrity routes answer as the owner, for any peer."""
    from crate.api import federation

    async def signed(_request):
        return {"node_uid": peer_uid}

    monkeypatch.setattr(federation, "_require_signed_node_request", signed)
    monkeypatch.setattr(federation, "peer_sync_policy", lambda _peer: (OPEN, True))
    monkeypatch.setattr(federation, "create_task_dedup", lambda *a, **k: None)


def owner_bucket_response(ids: list[str], scope_digest: str = DIGEST):
    """(status_code, body) of the owner's real bucket route."""
    from crate.api import federation

    response = asyncio.run(
        federation.catalog_integrity_buckets(
            SimpleNamespace(headers={}), scope_digest=scope_digest, ids=",".join(ids)
        )
    )
    return response.status_code, json.loads(bytes(response.body))


# ── Fixtures ──────────────────────────────────────────────────────────────


@pytest.fixture
def owner_api(pg_db, monkeypatch):
    del pg_db
    patch_owner_api(monkeypatch)


@pytest.fixture
def replica(pg_db, owner_api):
    """A peer replica equal to the owner, caught up to the owner's watermark."""
    seed_owner(pg_db)
    node_uid, generation = new_peer()
    replicate(node_uid, generation, owner_items())
    watermark = catalog_high_water_mark()
    set_applied_cursor(node_uid, generation, watermark)
    owner_set = build_catalog_digest_set(OPEN, True)
    return SimpleNamespace(
        uid=node_uid,
        generation=generation,
        watermark=watermark,
        owner_set=owner_set,
    )


# ── local_bucket_digests ─────────────────────────────────────────────────


def test_replica_digests_equal_owner_set(replica):
    from crate.db.repositories.federation_integrity import local_bucket_digests

    local = local_bucket_digests(replica.uid, replica.owner_set["prefix_json"])
    assert local == replica.owner_set["buckets_json"]
    assert len(local) > 3


def test_local_bucket_digests_pages_and_restricts(replica, monkeypatch):
    from crate.db.repositories import federation_integrity
    from crate.db.repositories.federation_integrity import local_bucket_digests

    lens = replica.owner_set["prefix_json"]
    wide = local_bucket_digests(replica.uid, lens)
    monkeypatch.setattr(federation_integrity, "_PAGE_SIZE", 3)
    assert local_bucket_digests(replica.uid, lens) == wide

    some = sorted(wide)[:3] + ["track:ffff"]
    only = local_bucket_digests(replica.uid, lens, only=some)
    assert only == {bucket: wide[bucket] for bucket in some if bucket in wide}
    assert local_bucket_digests(replica.uid, lens, only=[]) == {}

    # Tombstoned rows are not live: their bucket changes or disappears.
    victim = next(r for r in item_rows(replica.uid) if r["entity_type"] == "track")
    write_rows(
        replica.uid,
        replica.generation,
        "UPDATE federation_catalog_items SET deleted_at = NOW() "
        "WHERE node_uid = CAST(:n AS uuid) AND remote_entity_uid = :u",
        {"u": victim["remote_entity_uid"]},
    )
    bucket = f"track:{victim['remote_entity_uid'][: lens['track']]}"
    after = local_bucket_digests(replica.uid, lens)
    assert after.get(bucket) != wide[bucket]
    assert {k: v for k, v in after.items() if k != bucket} == {
        k: v for k, v in wide.items() if k != bucket
    }


# ── Review Focus 1: delta and snapshot rows fingerprint identically ──────


def test_fingerprint_same_via_delta_and_snapshot(pg_db, owner_api):
    from crate.db.repositories.federation_integrity import local_bucket_digests

    pg_db.upsert_artist({"name": "Björk Ñandú"})
    album_id = pg_db.upsert_album(
        {
            "artist": "Björk Ñandú",
            "name": "Canción del Año",
            "path": "/music/Björk Ñandú/Canción del Año",
            "track_count": 1,
            "year": "2001",
            "entity_uid": str(uuid.uuid4()),
        }
    )
    pg_db.upsert_track(
        {
            "album_id": album_id,
            "artist": "Björk Ñandú",
            "album": "Canción del Año",
            "filename": "01.flac",
            "title": "Café à la Crème — Ñu",
            "path": "/music/Björk Ñandú/Canción del Año/01.flac",
            "duration": 187.6,
            "format": "flac",
            "track_number": 7,
            "disc_number": 2,
            "year": "2001",
            "entity_uid": str(uuid.uuid4()),
        }
    )
    publish_pending_catalog_changes()

    items = owner_items()
    by_type = {item["entity_type"]: item for item in items}
    assert set(by_type) == {"artist", "album", "track"}
    track = by_type["track"]
    assert track["year"] == "2001"
    assert (track["track_number"], track["disc_number"]) == (7, 2)
    # NULL artist on purpose. ``library_tracks.artist`` is NOT NULL, so the
    # owner cannot store one; emulate what each owner path emits for it: the
    # manifest item carries ``artist: null`` and the delta payload, built
    # with ``jsonb_strip_nulls``, has no ``artist`` key at all.
    track["artist"] = None

    delta_items = []
    with read_scope() as session:
        for sequence, item in enumerate(items, start=1):
            payload = load_local_catalog_payload(
                session, item["entity_type"], item["remote_entity_uid"]
            )
            assert payload is not None
            if item["entity_type"] == "track":
                payload.pop("artist")
            delta_items.append(
                wire(
                    {
                        "sequence": sequence,
                        "entity_type": item["entity_type"],
                        "remote_entity_uid": item["remote_entity_uid"],
                        "operation": "upsert",
                        "payload_revision": _payload_revision(payload),
                        "payload": payload,
                    }
                )
            )
    assert "artist" not in delta_items[-1]["payload"]

    peer_a, gen_a = new_peer()
    peer_b, gen_b = new_peer()
    result = apply_federation_delta_page(
        node_uid=peer_a,
        items=delta_items,
        next_cursor="delta-cursor",
        last_sequence=len(delta_items),
        sync_generation=gen_a,
    )
    assert result["applied"] == 3
    replicate(peer_b, gen_b, items)

    lens = {"artist": 1, "album": 1, "track": 1}
    via_delta = local_bucket_digests(peer_a, lens)
    via_snapshot = local_bucket_digests(peer_b, lens)
    assert len(via_delta) == 3
    assert via_delta == via_snapshot
    stored = {r["entity_type"]: r for r in item_rows(peer_a)}
    assert stored["track"]["artist"] is None
    assert stored["track"]["title"] == "Café à la Crème — Ñu"
    # Same fingerprint columns on both replicas, not just the same digest.
    strip = ("deleted_at", "remote_revision")
    assert [
        {k: v for k, v in row.items() if k not in strip} for row in item_rows(peer_a)
    ] == [{k: v for k, v in row.items() if k not in strip} for row in item_rows(peer_b)]


# ── apply_integrity_bucket_repair ────────────────────────────────────────


def _diverge(replica) -> dict:
    """Delete one row, add a ghost live row and change one title."""
    rows = [r for r in item_rows(replica.uid) if r["entity_type"] == "track"]
    deleted, renamed = rows[0], rows[1]
    ghost_uid = (
        deleted["remote_entity_uid"][:1] + "f" * 7 + "-0000-4000-8000-0000000000ff"
    )
    write_rows(
        replica.uid,
        replica.generation,
        "DELETE FROM federation_catalog_items "
        "WHERE node_uid = CAST(:n AS uuid) AND remote_entity_uid = :u",
        {"u": deleted["remote_entity_uid"]},
    )
    write_rows(
        replica.uid,
        replica.generation,
        "UPDATE federation_catalog_items SET title = 'Wrong title' "
        "WHERE node_uid = CAST(:n AS uuid) AND remote_entity_uid = :u",
        {"u": renamed["remote_entity_uid"]},
    )
    write_rows(
        replica.uid,
        replica.generation,
        "INSERT INTO federation_catalog_items "
        "(node_uid, remote_entity_uid, entity_type, title) "
        "VALUES (CAST(:n AS uuid), :u, 'track', 'Ghost')",
        {"u": ghost_uid},
    )
    lens = replica.owner_set["prefix_json"]
    ids = sorted(
        {
            f"track:{uid[: lens['track']]}"
            for uid in (
                deleted["remote_entity_uid"],
                renamed["remote_entity_uid"],
                ghost_uid,
            )
        }
    )
    return {
        "deleted": deleted["remote_entity_uid"],
        "renamed": renamed["remote_entity_uid"],
        "ghost": ghost_uid,
        "ids": ids,
    }


def test_repair_inserts_missing_tombstones_ghost_fixes_title(replica):
    from crate.db.repositories.federation_integrity import (
        apply_integrity_bucket_repair,
        local_bucket_digests,
    )

    lens = replica.owner_set["prefix_json"]
    owner = replica.owner_set["buckets_json"]
    changed = _diverge(replica)
    local = local_bucket_digests(replica.uid, lens)
    assert (
        sorted(b for b in set(owner) | set(local) if owner.get(b) != local.get(b))
        == (changed["ids"])
    )
    before_cursor = cursor_row(replica.uid)
    clear_dirty_sources(replica.uid)

    status, body = owner_bucket_response(changed["ids"])
    assert status == 200
    result = apply_integrity_bucket_repair(
        node_uid=replica.uid,
        buckets=body["buckets"],
        owner_watermark=body["watermark"],
        sync_generation=replica.generation,
    )
    assert result["upserted"] >= 1
    assert result["tombstoned"] == 1
    assert result["unrepaired"] == []
    assert local_bucket_digests(replica.uid, lens) == owner

    rows = {r["remote_entity_uid"]: r for r in item_rows(replica.uid)}
    assert rows[changed["deleted"]]["deleted_at"] is None
    assert rows[changed["renamed"]]["title"] != "Wrong title"
    assert rows[changed["ghost"]]["deleted_at"] is not None
    with read_scope() as session:
        tombstone = session.execute(
            text(
                "SELECT tombstone_json FROM federation_catalog_items "
                "WHERE node_uid = CAST(:n AS uuid) AND remote_entity_uid = :u"
            ),
            {"n": replica.uid, "u": changed["ghost"]},
        ).scalar_one()
    assert tombstone == {"reason": "integrity"}

    after_cursor = cursor_row(replica.uid)
    for column in CURSOR_COLUMNS:
        assert after_cursor[column] == before_cursor[column], column

    dirty = dirty_sources(replica.uid)
    assert dirty[changed["deleted"]] == "upsert"
    assert dirty[changed["renamed"]] == "upsert"
    assert dirty[changed["ghost"]] == "delete"


def test_repair_purges_global_content_cache_of_tombstoned_rows(replica):
    from crate.db.repositories.federation_integrity import (
        apply_integrity_bucket_repair,
    )

    changed = _diverge(replica)
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO global_content_cache (cache_key, entity_type, "
                "global_entity_uid, facet, source_node_uid, remote_entity_uid) "
                "VALUES ('k-ghost', 'track', CAST(:g AS uuid), 'metadata', "
                "CAST(:n AS uuid), :u)"
            ),
            {"g": str(uuid.uuid4()), "n": replica.uid, "u": changed["ghost"]},
        )
    _, body = owner_bucket_response(changed["ids"])
    apply_integrity_bucket_repair(
        node_uid=replica.uid,
        buckets=body["buckets"],
        owner_watermark=body["watermark"],
        sync_generation=replica.generation,
    )
    with read_scope() as session:
        left = session.execute(
            text(
                "SELECT COUNT(*) FROM global_content_cache WHERE cache_key = 'k-ghost'"
            )
        ).scalar_one()
    assert left == 0


def test_repair_refuses_when_cursor_passed_owner_watermark(replica):
    from crate.db.repositories.federation_integrity import (
        IntegrityRepairStale,
        apply_integrity_bucket_repair,
    )

    changed = _diverge(replica)
    _, body = owner_bucket_response(changed["ids"])
    force_applied_cursor(replica.uid, replica.generation, body["watermark"] + 1)
    before = item_rows(replica.uid)
    clear_dirty_sources(replica.uid)
    with pytest.raises(IntegrityRepairStale):
        apply_integrity_bucket_repair(
            node_uid=replica.uid,
            buckets=body["buckets"],
            owner_watermark=body["watermark"],
            sync_generation=replica.generation,
        )
    assert item_rows(replica.uid) == before
    assert dirty_sources(replica.uid) == {}


def test_repair_refuses_mid_session_partial_checkpoint(replica):
    """Ruling P10: a partial checkpoint means a manifest or snapshot session
    is running; the repair refuses after the fence and writes nothing."""
    from crate.db.repositories.federation_integrity import (
        IntegrityRepairStale,
        apply_integrity_bucket_repair,
    )

    changed = _diverge(replica)
    _, body = owner_bucket_response(changed["ids"])
    partial = json.dumps(
        {
            "status": "partial",
            "page_size": 500,
            "next_page": 2,
            "sync_session_uid": str(uuid.uuid4()),
        }
    )
    write_rows(
        replica.uid,
        replica.generation,
        "UPDATE federation_catalog_cursors SET cursor = :c "
        "WHERE node_uid = CAST(:n AS uuid)",
        {"c": partial},
    )
    before_rows = item_rows(replica.uid)
    before_cursor = cursor_row(replica.uid)
    clear_dirty_sources(replica.uid)
    with pytest.raises(IntegrityRepairStale, match="mid-session"):
        apply_integrity_bucket_repair(
            node_uid=replica.uid,
            buckets=body["buckets"],
            owner_watermark=body["watermark"],
            sync_generation=replica.generation,
        )
    assert item_rows(replica.uid) == before_rows
    assert cursor_row(replica.uid) == before_cursor
    assert dirty_sources(replica.uid) == {}


def test_looks_like_opaque_cursor():
    from crate.db.repositories.federation_catalog_fence import (
        looks_like_opaque_cursor,
    )

    assert looks_like_opaque_cursor("c" * 48)
    assert not looks_like_opaque_cursor(None)
    assert not looks_like_opaque_cursor("short")
    assert not looks_like_opaque_cursor(
        json.dumps({"status": "partial", "x": "y" * 40})
    )


def test_repair_is_fenced(replica):
    from crate.db.repositories.federation_integrity import (
        apply_integrity_bucket_repair,
    )

    changed = _diverge(replica)
    _, body = owner_bucket_response(changed["ids"])
    begin_catalog_sync_session(replica.uid)  # a newer session supersedes ours
    before = item_rows(replica.uid)
    clear_dirty_sources(replica.uid)
    with pytest.raises(CatalogSyncFenced):
        apply_integrity_bucket_repair(
            node_uid=replica.uid,
            buckets=body["buckets"],
            owner_watermark=body["watermark"],
            sync_generation=replica.generation,
        )
    assert item_rows(replica.uid) == before
    assert dirty_sources(replica.uid) == {}


def test_repair_reports_buckets_still_differing(replica):
    from crate.db.repositories.federation_integrity import (
        apply_integrity_bucket_repair,
    )

    changed = _diverge(replica)
    _, body = owner_bucket_response(changed["ids"])
    wrong = changed["ids"][0]
    body["buckets"][wrong]["digest"] = "0" * 32
    result = apply_integrity_bucket_repair(
        node_uid=replica.uid,
        buckets=body["buckets"],
        owner_watermark=body["watermark"],
        sync_generation=replica.generation,
    )
    assert result["unrepaired"] == [wrong]


def test_repair_rejects_items_outside_their_bucket(replica):
    from crate.db.repositories.federation_integrity import (
        apply_integrity_bucket_repair,
    )

    changed = _diverge(replica)
    _, body = owner_bucket_response(changed["ids"])
    bucket = body["buckets"][changed["ids"][0]]
    stray = dict(bucket["items"][0])
    stray["remote_entity_uid"] = "zz" + stray["remote_entity_uid"][2:]
    bucket["items"].append(stray)
    before = item_rows(replica.uid)
    with pytest.raises(ValueError):
        apply_integrity_bucket_repair(
            node_uid=replica.uid,
            buckets=body["buckets"],
            owner_watermark=body["watermark"],
            sync_generation=replica.generation,
        )
    assert item_rows(replica.uid) == before


# ── record_integrity_result ──────────────────────────────────────────────


def test_record_integrity_result_writes_only_integrity_columns(replica):
    from datetime import UTC, datetime, timedelta

    from crate.db.repositories.federation_integrity import record_integrity_result

    before = cursor_row(replica.uid)
    next_at = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    record_integrity_result(
        replica.uid,
        result={"status": "completed", "mismatched": 0},
        next_at=next_at,
        sync_generation=replica.generation,
    )
    after = cursor_row(replica.uid)
    assert after["integrity_json"] == {"status": "completed", "mismatched": 0}
    assert after["integrity_next_at"] == next_at
    changed = {k for k in after if after[k] != before[k]} - {
        "integrity_json",
        "integrity_next_at",
    }
    assert changed == set()

    begin_catalog_sync_session(replica.uid)
    with pytest.raises(CatalogSyncFenced):
        record_integrity_result(
            replica.uid,
            result={"status": "failed"},
            next_at=next_at + timedelta(hours=1),
            sync_generation=replica.generation,
        )
    assert cursor_row(replica.uid)["integrity_json"] == {
        "status": "completed",
        "mismatched": 0,
    }
