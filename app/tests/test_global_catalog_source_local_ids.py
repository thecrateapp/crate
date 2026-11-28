"""Local catalog sources follow library rows re-created with a new id.

The library re-creates album and track rows with a new id and the same entity
UID. Sources that kept the old id made guest tracks on those albums wait
forever for a canonical artist (Sentry CRATE-WORKERS-M).
"""

import importlib
import uuid

import pytest
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

_STALE_ID = 987_654_321


def _seed_compilation(pg_db):
    """An album by a library artist with a track by an unknown guest."""
    album_uid = str(uuid.uuid4())
    track_uid = str(uuid.uuid4())
    pg_db.upsert_artist({"name": "Scuba", "entity_uid": str(uuid.uuid4())})
    album_id = pg_db.upsert_album(
        {
            "artist": "Scuba",
            "name": "Hotflush Origins - Hotflush 20",
            "path": "/music/Scuba/Hotflush Origins",
            "entity_uid": album_uid,
            "track_count": 1,
        }
    )
    pg_db.upsert_track(
        {
            "album_id": album_id,
            "artist": "Toasty",
            "album": "Hotflush Origins - Hotflush 20",
            "filename": "01 - Angel.flac",
            "title": "Angel",
            "path": "/music/Scuba/Hotflush Origins/01 - Angel.flac",
            "entity_uid": track_uid,
            "duration": 300.0,
            "disc_number": 1,
            "track_number": 1,
            "format": "flac",
            "size": 1024,
        }
    )
    return album_id, album_uid, track_uid


def _album_source_local_id(album_uid: str):
    from crate.db.tx import read_scope

    with read_scope() as session:
        return session.execute(
            text(
                """
                SELECT local_id FROM global_catalog_sources
                WHERE source_kind = 'local' AND entity_type = 'album'
                  AND local_entity_uid = CAST(:uid AS uuid)
                """
            ),
            {"uid": album_uid},
        ).scalar_one()


def _make_album_source_stale(album_uid: str) -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                """
                UPDATE global_catalog_sources SET local_id = :stale
                WHERE source_kind = 'local' AND entity_type = 'album'
                  AND local_entity_uid = CAST(:uid AS uuid)
                """
            ),
            {"stale": _STALE_ID, "uid": album_uid},
        )


def _redirty(entity_uid: str) -> None:
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                """
                UPDATE global_catalog_dirty_sources
                SET completed_at = NULL, claimed_at = NULL,
                    next_attempt_at = NULL, requested_at = NOW()
                WHERE local_entity_uid = CAST(:uid AS uuid)
                """
            ),
            {"uid": entity_uid},
        )


def test_the_source_upsert_moves_a_source_onto_the_current_library_id(pg_db):
    from crate.db.jobs.global_catalog_reconciliation import (
        reconcile_dirty_catalog_sources,
    )

    album_id, album_uid, _ = _seed_compilation(pg_db)
    assert reconcile_dirty_catalog_sources(limit=50)["failed"] == 0
    _make_album_source_stale(album_uid)

    _redirty(album_uid)
    assert reconcile_dirty_catalog_sources(limit=50)["failed"] == 0

    assert _album_source_local_id(album_uid) == album_id


def test_the_upsert_frees_a_library_id_an_orphaned_source_still_holds(pg_db):
    from crate.db.jobs.global_catalog_reconciliation import (
        reconcile_dirty_catalog_sources,
    )
    from crate.db.tx import read_scope, transaction_scope

    album_id, album_uid, _ = _seed_compilation(pg_db)
    assert reconcile_dirty_catalog_sources(limit=50)["failed"] == 0
    _make_album_source_stale(album_uid)
    orphan_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        # A source for a deleted row that holds the id the album now has.
        session.execute(
            text(
                """
                INSERT INTO global_catalog_sources
                    (entity_type, global_entity_uid, source_kind, local_id,
                     local_entity_uid, source_revision, source_payload_json,
                     match_key, updated_at)
                SELECT entity_type, global_entity_uid, source_kind, :album_id,
                       CAST(:orphan AS uuid), source_revision,
                       source_payload_json, match_key, NOW()
                FROM global_catalog_sources
                WHERE source_kind = 'local' AND entity_type = 'album'
                  AND local_entity_uid = CAST(:uid AS uuid)
                """
            ),
            {"album_id": album_id, "orphan": orphan_uid, "uid": album_uid},
        )

    _redirty(album_uid)
    assert reconcile_dirty_catalog_sources(limit=50)["failed"] == 0

    assert _album_source_local_id(album_uid) == album_id
    with read_scope() as session:
        orphan_local_id = session.execute(
            text(
                "SELECT local_id FROM global_catalog_sources "
                "WHERE local_entity_uid = CAST(:uid AS uuid)"
            ),
            {"uid": orphan_uid},
        ).scalar_one()
    assert orphan_local_id is None


def test_a_guest_track_finds_its_album_through_a_stale_album_source(pg_db):
    from crate.db.jobs.global_catalog_reconciliation import (
        reconcile_dirty_catalog_sources,
    )

    _, album_uid, track_uid = _seed_compilation(pg_db)
    assert reconcile_dirty_catalog_sources(limit=50)["failed"] == 0
    _make_album_source_stale(album_uid)

    _redirty(track_uid)
    result = reconcile_dirty_catalog_sources(limit=50)

    assert result["failed"] == 0
    assert result["completed"] == 1


def test_a_guest_track_matches_its_album_by_the_album_artist_name(pg_db):
    from crate.db.jobs import global_catalog_reconciliation as reconciliation
    from crate.db.tx import read_scope

    album_id, album_uid, _ = _seed_compilation(pg_db)
    assert reconciliation.reconcile_dirty_catalog_sources(limit=50)["failed"] == 0
    _make_album_source_stale(album_uid)
    with read_scope() as session:
        expected = session.execute(
            text(
                "SELECT global_entity_uid::text FROM global_catalog_sources "
                "WHERE local_entity_uid = CAST(:uid AS uuid)"
            ),
            {"uid": album_uid},
        ).scalar_one()
        # Neither the id nor the entity UID resolves this album: only the
        # album artist's name can, the guest's name cannot.
        found = reconciliation._find_album_uid(
            session,
            artist_name="Toasty",
            album_name="Hotflush Origins - Hotflush 20",
            local_album_id=album_id,
        )
        by_guest_only = reconciliation._find_album_uid(
            session,
            artist_name="Toasty",
            album_name="Hotflush Origins - Hotflush 20",
        )

    assert found == expected
    assert by_guest_only is None


def test_migration_171_repairs_stale_local_ids_and_requeues_waiting_tracks(
    pg_db, monkeypatch
):
    from crate.db.tx import read_scope, transaction_scope

    migration = importlib.import_module(
        "crate.db.migrations.versions.171_global_catalog_source_local_ids"
    )
    from crate.db.jobs.global_catalog_reconciliation import (
        reconcile_dirty_catalog_sources,
    )

    album_id, album_uid, track_uid = _seed_compilation(pg_db)
    assert reconcile_dirty_catalog_sources(limit=50)["failed"] == 0
    _make_album_source_stale(album_uid)
    with transaction_scope() as session:
        session.execute(
            text(
                """
                UPDATE global_catalog_dirty_sources
                SET completed_at = NULL, claimed_at = NULL,
                    next_attempt_at = NOW() + INTERVAL '1 day',
                    last_error = 'Track source is waiting for its canonical artist'
                WHERE local_entity_uid = CAST(:uid AS uuid)
                """
            ),
            {"uid": track_uid},
        )

    class _Op:
        @staticmethod
        def execute(sql: str) -> None:
            with transaction_scope() as session:
                session.execute(text(sql))

    monkeypatch.setattr(migration, "op", _Op)
    migration.upgrade()

    assert _album_source_local_id(album_uid) == album_id
    with read_scope() as session:
        due = session.execute(
            text(
                "SELECT next_attempt_at <= NOW() FROM global_catalog_dirty_sources "
                "WHERE local_entity_uid = CAST(:uid AS uuid)"
            ),
            {"uid": track_uid},
        ).scalar_one()
    assert due is True
