"""FED7: the owner's per-scope digest sets."""

from __future__ import annotations

import uuid


from crate import actors, scheduler, task_registry
from crate.db.jobs import federation_catalog_digests as digests
from crate.db.jobs.federation_catalog_changes import (
    catalog_changes_unpublished,
    catalog_high_water_mark,
    publish_pending_catalog_changes,
)
from crate.federation import integrity_builder, snapshot_builder
from crate.federation.catalog_scope import catalog_scope_digest
from crate.federation.integrity import DigestCollector
from crate.federation.integrity_builder import (
    build_catalog_digest_set,
    refresh_catalog_digest_sets,
)
from crate.federation.snapshot_builder import iter_scope_manifest_items
from crate.db.jobs.federation_catalog_snapshots import snapshot_read_session
from crate.worker_handlers.federation import FEDERATION_TASK_HANDLERS


def _seed(pg_db, artists=3, albums=5, tracks=40) -> None:
    for a in range(artists):
        pg_db.upsert_artist({"name": f"Artist {a}"})
    album_ids = []
    for i in range(albums):
        artist = f"Artist {i % artists}"
        album_ids.append(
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
        artist, album, album_id = album_ids[t % albums]
        _track(pg_db, artist, album, album_id, t)
    publish_pending_catalog_changes()


def _track(pg_db, artist, album, album_id, t) -> None:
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


def _collector_digests(policy: dict, include_genres: bool = True):
    collector = DigestCollector()
    with snapshot_read_session() as session:
        for item in iter_scope_manifest_items(policy, include_genres, session=session):
            collector.add(
                item["entity_type"],
                item["remote_entity_uid"],
                title=item.get("title"),
                artist=item.get("artist"),
                album=item.get("album"),
                year=item.get("year"),
                track_number=item.get("track_number"),
                disc_number=item.get("disc_number"),
            )
    return collector


def test_digest_set_matches_collector_over_manifest_items(pg_db):
    _seed(pg_db)
    row = build_catalog_digest_set({}, True)
    collector = _collector_digests({})
    lens, buckets = collector.finish()
    assert row["buckets_json"] == buckets
    assert row["prefix_json"] == lens
    assert row["total_items"] == 48
    stored = digests.get_digest_set(catalog_scope_digest({}))
    assert stored["buckets_json"] == buckets
    assert stored["total_items"] == 48
    assert stored["watermark"] == row["watermark"] == catalog_high_water_mark()
    assert stored["built_at"] is not None


def test_digest_set_reads_one_snapshot(pg_db, monkeypatch):
    monkeypatch.setattr(snapshot_builder, "_PAGE_SIZE", 10)
    _seed(pg_db)
    expected_hwm = catalog_high_water_mark()
    expected = _collector_digests({}).finish()[1]
    late: dict = {}

    def on_page() -> None:
        if late:
            return
        late["done"] = True
        album_id = pg_db.upsert_album(
            {
                "artist": "Artist 0",
                "name": "Late",
                "path": "/music/late",
                "track_count": 0,
                "entity_uid": str(uuid.uuid4()),
            }
        )
        _track(pg_db, "Artist 0", "Late", album_id, 999)
        publish_pending_catalog_changes()

    row = build_catalog_digest_set({}, True, on_page=on_page)
    assert late
    assert row["total_items"] == 48
    assert row["watermark"] == expected_hwm
    assert row["buckets_json"] == expected
    assert catalog_high_water_mark() > expected_hwm


def test_digest_set_records_unpublished_outbox(pg_db):
    """Ruling P9: a stalled publisher leaves digested changes beyond W."""
    _seed(pg_db)
    assert catalog_changes_unpublished() is False
    published = build_catalog_digest_set({}, True)
    assert published["outbox_pending"] is False
    assert digests.get_digest_set(catalog_scope_digest({}))["outbox_pending"] is False

    album_id = pg_db.upsert_album(
        {
            "artist": "Artist 0",
            "name": "Unpublished",
            "path": "/music/unpublished",
            "track_count": 0,
            "entity_uid": str(uuid.uuid4()),
        }
    )
    _track(pg_db, "Artist 0", "Unpublished", album_id, 500)
    assert catalog_changes_unpublished() is True
    stalled = build_catalog_digest_set({}, True)
    assert stalled["outbox_pending"] is True
    assert stalled["watermark"] == published["watermark"]
    assert stalled["total_items"] == published["total_items"] + 2
    assert digests.get_digest_set(catalog_scope_digest({}))["outbox_pending"] is True

    publish_pending_catalog_changes()
    assert build_catalog_digest_set({}, True)["outbox_pending"] is False


def test_digest_set_reads_outbox_in_its_snapshot(pg_db):
    """An intent staged after the build's snapshot began is not reported."""
    _seed(pg_db)
    staged: dict = {}

    def on_page() -> None:
        if staged:
            return
        staged["done"] = True
        album_id = pg_db.upsert_album(
            {
                "artist": "Artist 0",
                "name": "Late",
                "path": "/music/late",
                "track_count": 0,
                "entity_uid": str(uuid.uuid4()),
            }
        )
        _track(pg_db, "Artist 0", "Late", album_id, 998)

    row = build_catalog_digest_set({}, True, on_page=on_page)
    assert staged
    assert catalog_changes_unpublished() is True
    assert row["outbox_pending"] is False


def test_scope_isolation(pg_db):
    _seed(pg_db)
    full = build_catalog_digest_set({}, True)
    with snapshot_read_session() as session:
        items = list(iter_scope_manifest_items({}, True, session=session))
    victim = next(i for i in items if i["entity_type"] == "track")
    policy = {"catalog_filter": {"deny_entity_uids": [victim["remote_entity_uid"]]}}
    denied = build_catalog_digest_set(policy, True)
    assert denied["scope_digest"] != full["scope_digest"]
    assert denied["total_items"] == full["total_items"] - 1
    prefix = full["prefix_json"]["track"]
    hit = f"track:{victim['remote_entity_uid'][:prefix]}"
    differing = {
        k
        for k in set(full["buckets_json"]) | set(denied["buckets_json"])
        if full["buckets_json"].get(k) != denied["buckets_json"].get(k)
    }
    assert differing == {hit}


class _World:
    def __init__(self, monkeypatch):
        self.scopes: dict[str, tuple[dict, bool]] = {}
        self.builds: list[str] = []
        monkeypatch.setattr(integrity_builder, "_live_scopes", lambda: self.scopes)
        real = integrity_builder.build_catalog_digest_set

        def counting(policy, include_genres, **kw):
            self.builds.append(catalog_scope_digest(policy))
            return real(policy, include_genres, **kw)

        monkeypatch.setattr(integrity_builder, "build_catalog_digest_set", counting)


def test_refresh_builds_only_requested_live_scopes(pg_db, monkeypatch):
    _seed(pg_db, tracks=5)
    world = _World(monkeypatch)
    digest = catalog_scope_digest({})
    world.scopes[digest] = ({}, True)

    assert refresh_catalog_digest_sets() == {"built": [], "removed": 0}
    assert world.builds == []

    digests.request_digest_set(digest)
    assert digests.scopes_needing_digest_build() == [digest]
    assert refresh_catalog_digest_sets() == {"built": [digest], "removed": 0}
    assert digests.get_digest_set(digest)["total_items"] == 13

    assert refresh_catalog_digest_sets() == {"built": [], "removed": 0}
    assert world.builds == [digest]

    digests.request_digest_set(digest)
    assert refresh_catalog_digest_sets()["built"] == [digest]

    digests.request_digest_set("dead-scope")
    world.scopes.clear()
    result = refresh_catalog_digest_sets()
    assert result == {"built": [], "removed": 2}
    assert digests.get_digest_set(digest) is None
    assert digests.get_digest_set("dead-scope") is None


def test_refresh_lists_failed_scope_and_keeps_it_requested(pg_db, monkeypatch):
    _seed(pg_db, tracks=2)
    world = _World(monkeypatch)
    digest = catalog_scope_digest({})
    world.scopes[digest] = ({}, True)
    digests.request_digest_set(digest)

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(integrity_builder, "build_catalog_digest_set", boom)
    result = refresh_catalog_digest_sets()
    assert result["failed"] == [digest] and result["built"] == []
    assert digests.scopes_needing_digest_build() == [digest]


def test_refresh_stops_when_asked(pg_db, monkeypatch):
    world = _World(monkeypatch)
    digest = catalog_scope_digest({})
    world.scopes[digest] = ({}, True)
    digests.request_digest_set(digest)
    result = refresh_catalog_digest_sets(should_stop=lambda: True)
    assert result == {"built": [], "removed": 0, "stopped": True}
    assert world.builds == []


def test_refresh_skips_when_locked(pg_db, monkeypatch):
    world = _World(monkeypatch)
    digest = catalog_scope_digest({})
    world.scopes[digest] = ({}, True)
    digests.request_digest_set(digest)
    with digests.digest_refresh_lock() as acquired:
        assert acquired
        assert refresh_catalog_digest_sets() == {"skipped": "locked"}
    assert world.builds == []
    assert digests.get_digest_set(digest)["built_at"] is None


def test_request_during_build_stays_pending(pg_db):
    digest = "scope-x"
    digests.request_digest_set(digest)
    first = digests.get_digest_set(digest)
    assert first["built_at"] is None and first["requested_at"] is not None
    digests.record_digest_set(
        {
            "scope_digest": digest,
            "watermark": 4,
            "built_at": first["requested_at"],
            "total_items": 1,
            "prefix_json": {"track": 1},
            "buckets_json": {"track:a": "0" * 32},
        }
    )
    assert digests.scopes_needing_digest_build() == []
    digests.request_digest_set(digest)
    assert digests.scopes_needing_digest_build() == [digest]
    stored = digests.get_digest_set(digest)
    assert stored["prefix_json"] == {"track": 1}
    assert stored["buckets_json"] == {"track:a": "0" * 32}


def test_delete_digest_sets_except_counts(pg_db):
    for name in ("a", "b", "c"):
        digests.request_digest_set(name)
    assert digests.delete_digest_sets_except(["b"]) == 2
    assert digests.get_digest_set("b") is not None


def test_task_is_registered_but_not_scheduled():
    name = "federation_build_catalog_digests"
    assert actors.TASK_POOL_CONFIG[name] == actors.TaskPoolConfig(
        "maintenance", 3, 1800, 1
    )
    assert name in FEDERATION_TASK_HANDLERS
    assert name in task_registry.TASK_TYPES
    assert name not in scheduler.DEFAULT_SCHEDULES
    assert name not in scheduler.FEDERATION_SCHEDULED_TASKS


def test_handler_runs_the_refresh(monkeypatch):
    from crate.worker_handlers import federation as handlers

    monkeypatch.setattr(
        integrity_builder,
        "refresh_catalog_digest_sets",
        lambda should_stop: {"built": [], "removed": 0},
    )
    assert handlers._handle_federation_build_catalog_digests("t", {}, {}) == {
        "built": [],
        "removed": 0,
    }
