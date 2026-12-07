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


def _assignment_rows(session, artist):
    return session.execute(
        text("""
            SELECT dimension, slug, name FROM artist_facet_assignments
            WHERE artist_id = :artist ORDER BY dimension, slug
        """),
        {"artist": artist},
    ).all()


def test_view_lists_scene_membership_as_scene_dimension(pg_db):
    with transaction_scope() as session:
        scene = insert_scene(session)
        artist = insert_artist(session)
        session.execute(
            text(
                "INSERT INTO artist_scenes (artist_id, scene_id, source) VALUES (:artist, :scene, 'manual')"
            ),
            {"artist": artist, "scene": scene},
        )
        assert _assignment_rows(session, artist) == [
            ("scene", "test-scene", "test-scene")
        ]


def _catalog_insert(session, artist, dimension, *, mbid=None, active=True):
    session.execute(
        text("""
            INSERT INTO library_artist_catalog_facets
                (artist_id, dimension, slug, name, confidence, active, catalog_version, label_mbid)
            VALUES (:artist, :dimension, 'old-name', 'Old name', 'high', :active, 'fixture', :mbid)
        """),
        {"artist": artist, "dimension": dimension, "mbid": mbid, "active": active},
    )


def test_view_prefers_entity_name_for_catalog_label_with_matching_mbid(pg_db):
    with transaction_scope() as session:
        artist = insert_artist(session)
        mbid = "52482ccf-775e-4454-b110-a064d945aa90"
        session.execute(
            text("""
                INSERT INTO labels (slug, name, musicbrainz_mbid, source)
                VALUES ('new-name', 'New name', :mbid, 'manual')
            """),
            {"mbid": mbid},
        )
        _catalog_insert(session, artist, "label", mbid=mbid)
        assert _assignment_rows(session, artist) == [("label", "new-name", "New name")]


def _insert_tag(session, artist):
    genre = session.execute(
        text(
            "INSERT INTO genres (name, slug) VALUES ('Raw tag', 'raw-tag') RETURNING id"
        )
    ).scalar_one()
    session.execute(
        text("""
            INSERT INTO genre_taxonomy_raw_tag_classifications (genre_id, classification)
            VALUES (:genre, 'hybrid')
        """),
        {"genre": genre},
    )
    session.execute(
        text(
            "UPDATE library_artists SET tags_json = '[\"Raw tag\"]' WHERE id = :artist"
        ),
        {"artist": artist},
    )
    return genre


def test_view_includes_tag_derived_scene_through_raw_tag_entity(pg_db):
    with transaction_scope() as session:
        artist = insert_artist(session)
        scene = insert_scene(session)
        genre = _insert_tag(session, artist)
        session.execute(
            text(
                "INSERT INTO genre_raw_tag_entities (genre_id, scene_id) VALUES (:genre, :scene)"
            ),
            {"genre": genre, "scene": scene},
        )
        assert _assignment_rows(session, artist) == [
            ("scene", "test-scene", "test-scene")
        ]


def _insert_facet(session, artist, dimension, slug="untracked"):
    session.execute(
        text("""
            INSERT INTO library_artist_facets (artist_id, dimension, slug, name, confidence)
            VALUES (:artist, :dimension, :slug, :slug, 'high')
        """),
        {"artist": artist, "dimension": dimension, "slug": slug},
    )


def test_library_artist_facets_rejects_scene_after_183(pg_db):
    with transaction_scope() as session:
        artist = insert_artist(session)
        _insert_facet(session, artist, "origin")
        with (
            pytest.raises(
                IntegrityError, match="library_artist_facets_dimension_check"
            ),
            session.begin_nested(),
        ):
            _insert_facet(session, artist, "scene")


def test_catalog_tables_reject_scene_and_accept_label(pg_db):
    with transaction_scope() as session:
        artist = insert_artist(session)
        batch = session.execute(
            text("""
            INSERT INTO catalog_facet_batches (kind, mode, status, catalog_version)
            VALUES ('sweep', 'auto', 'previewed', 'fixture') RETURNING id
        """)
        ).scalar_one()
        statements = {
            "library_artist_catalog_facets": """
                INSERT INTO library_artist_catalog_facets
                    (artist_id, dimension, slug, name, confidence, active, catalog_version)
                VALUES (:artist, :dimension, 'x', 'X', 'high', true, 'fixture')
            """,
            "library_artist_catalog_rejections": """
                INSERT INTO library_artist_catalog_rejections (artist_id, dimension, slug)
                VALUES (:artist, :dimension, 'x')
            """,
            "catalog_facet_batch_changes": """
                INSERT INTO catalog_facet_batch_changes (batch_id, artist_id, dimension, slug, action)
                VALUES (:batch, :artist, :dimension, 'x', 'add')
            """,
            "catalog_facet_suppressions": """
                INSERT INTO catalog_facet_suppressions (dimension, slug, mode, reason)
                VALUES (:dimension, 'x', 'hidden', 'fixture')
            """,
        }
        for table, statement in statements.items():
            args = {"artist": artist, "batch": batch}
            session.execute(text(statement), {**args, "dimension": "label"})
            with (
                pytest.raises(IntegrityError, match=f"{table}_dimension_check"),
                session.begin_nested(),
            ):
                session.execute(text(statement), {**args, "dimension": "scene"})


def test_downgrade_restores_v180_view(pg_db, monkeypatch):
    from tests.test_catalog_suppressions_migration import SessionExecutor

    with transaction_scope() as session:
        artist = insert_artist(session)
        scene = insert_scene(session)
        session.execute(
            text(
                "INSERT INTO artist_scenes (artist_id, scene_id, source) VALUES (:artist, :scene, 'manual')"
            ),
            {"artist": artist, "scene": scene},
        )
        migration = import_module(MODULE)
        monkeypatch.setattr(migration, "op", SessionExecutor(session))
        migration.downgrade()
        view = session.execute(
            text("SELECT pg_get_viewdef('artist_facet_assignments'::regclass)")
        ).scalar_one()
        assert "artist_scenes" not in view
        assert "library_artist_catalog_facets" in view
        _insert_facet(session, artist, "scene", "previous")
        assert ("scene", "previous", "previous") in _assignment_rows(session, artist)
