from importlib import import_module

import pytest
from crate.db.tx import transaction_scope
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_catalog_suppressions_migration import RecordingExecutor

MODULE = "crate.db.migrations.versions.183_scene_label_entities"


def test_entities_migration_matches_bootstrap(monkeypatch):
    from crate.db.schema_bootstrap import create_schema
    from crate.db.schema_sections.entities_v183 import create_entities_v183_schema

    migration = import_module(MODULE)
    migrated = RecordingExecutor()
    section = RecordingExecutor()
    bootstrap = RecordingExecutor()
    monkeypatch.setattr(migration, "op", migrated)
    migration.upgrade()
    create_entities_v183_schema(section)
    create_schema(bootstrap)
    assert migrated.statements == section.statements
    assert section.statements == bootstrap.statements[-len(section.statements) :]


def test_revisions():
    migration = import_module(MODULE)
    assert (migration.revision, migration.down_revision) == ("183", "182")


def insert_scene(session, slug="test-scene", *, kind="collective", broader=None):
    return session.execute(
        text("""
            INSERT INTO scenes (slug, name, kind, source, broader_id)
            VALUES (:slug, :slug, :kind, 'manual', :broader)
            RETURNING id
        """),
        {"slug": slug, "kind": kind, "broader": broader},
    ).scalar_one()


def insert_artist(session, slug="test-artist"):
    return session.execute(
        text(
            "INSERT INTO library_artists (slug, name) VALUES (:slug, :slug) RETURNING id"
        ),
        {"slug": slug},
    ).scalar_one()


def test_scene_slug_unique(pg_db):
    with transaction_scope() as session:
        insert_scene(session)
        with (
            pytest.raises(IntegrityError, match="scenes_slug_key"),
            session.begin_nested(),
        ):
            session.execute(
                text("""
                INSERT INTO scenes (slug, name, kind, source)
                VALUES ('test-scene', 'Different name', 'collective', 'manual')
            """)
            )


def test_scene_kind_check_rejects_unknown(pg_db):
    with (
        transaction_scope() as session,
        pytest.raises(IntegrityError, match="scenes_kind_check"),
        session.begin_nested(),
    ):
        insert_scene(session, kind="planet")


def test_label_mbid_unique_when_present(pg_db):
    with transaction_scope() as session:
        insert = text("""
            INSERT INTO labels (slug, name, musicbrainz_mbid, source)
            VALUES (:slug, :slug, :mbid, 'manual')
        """)
        mbid = "52482ccf-775e-4454-b110-a064d945aa90"
        session.execute(insert, {"slug": "one", "mbid": mbid})
        with (
            pytest.raises(IntegrityError, match="labels_musicbrainz_mbid"),
            session.begin_nested(),
        ):
            session.execute(insert, {"slug": "two", "mbid": mbid})
        session.execute(
            insert, [{"slug": "two", "mbid": None}, {"slug": "three", "mbid": None}]
        )


def test_deleting_a_scene_nulls_narrower_broader(pg_db):
    with transaction_scope() as session:
        broader = insert_scene(session)
        narrower = insert_scene(session, "narrower", broader=broader)
        session.execute(text("DELETE FROM scenes WHERE id = :id"), {"id": broader})
        assert (
            session.execute(
                text("SELECT broader_id FROM scenes WHERE id = :id"), {"id": narrower}
            ).scalar_one()
            is None
        )


def test_deleting_an_artist_removes_its_scene_links(pg_db):
    with transaction_scope() as session:
        scene = insert_scene(session)
        artist = insert_artist(session)
        session.execute(
            text(
                "INSERT INTO artist_scenes (artist_id, scene_id, source) VALUES (:artist, :scene, 'manual')"
            ),
            {"artist": artist, "scene": scene},
        )
        session.execute(
            text("DELETE FROM library_artists WHERE id = :id"), {"id": artist}
        )
        assert session.execute(text("SELECT artist_id FROM artist_scenes")).all() == []
