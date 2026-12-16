from importlib import import_module

import pytest
from crate.db.schema_sections.activity_v185 import drop_user_facet_stats_v185_schema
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
    assert all(statement in bootstrap.statements for statement in section.statements)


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
        executor = SessionExecutor(session)
        # Alembic downgrades the later revisions first; 185 references labels.
        drop_user_facet_stats_v185_schema(executor)
        monkeypatch.setattr(migration, "op", executor)
        migration.downgrade()
        view = session.execute(
            text("SELECT pg_get_viewdef('artist_facet_assignments'::regclass)")
        ).scalar_one()
        assert "artist_scenes" not in view
        assert "library_artist_catalog_facets" in view
        _insert_facet(session, artist, "scene", "previous")
        assert ("scene", "previous", "previous") in _assignment_rows(session, artist)


@pytest.fixture
def legacy_entities(pg_db):
    from crate.db.schema_sections.entities_v183 import (
        create_entity_tables_v183,
        drop_entities_v183_schema,
    )

    from tests.test_catalog_suppressions_migration import SessionExecutor

    with transaction_scope() as session:
        executor = SessionExecutor(session)
        drop_user_facet_stats_v185_schema(executor)
        drop_entities_v183_schema(executor)
        create_entity_tables_v183(executor)
        yield session, executor


def _upgrade(executor):
    from crate.db.schema_sections.entities_v183 import create_entities_v183_schema

    create_entities_v183_schema(executor)


def _legacy_taxonomy_value(session, slug):
    return session.execute(
        text("""
            INSERT INTO genre_taxonomy_facet_values (dimension, slug, name)
            VALUES ('scene', :slug, :slug) RETURNING id
        """),
        {"slug": slug},
    ).scalar_one()


def test_slug_match_links_artist_to_seeded_scene(legacy_entities):
    session, executor = legacy_entities
    artist = insert_artist(session)
    scene = insert_scene(session, "seed-scene")
    _insert_facet(session, artist, "scene", "seed-scene")
    _upgrade(executor)
    assert session.execute(
        text("SELECT artist_id, scene_id, source FROM artist_scenes")
    ).all() == [
        (artist, scene, "manual"),
    ]


def test_alias_match_links_artist_to_seeded_scene(legacy_entities):
    session, executor = legacy_entities
    artist = insert_artist(session)
    scene = insert_scene(session, "canonical")
    session.execute(
        text("INSERT INTO scene_aliases VALUES ('old-spelling', 'Old spelling', :id)"),
        {"id": scene},
    )
    _insert_facet(session, artist, "scene", "old-spelling")
    _upgrade(executor)
    assert _assignment_rows(session, artist) == [("scene", "canonical", "canonical")]
    assert session.execute(text("SELECT count(*) FROM scenes")).scalar_one() == 1


def test_unmatched_facet_becomes_stub_entity(legacy_entities):
    session, executor = legacy_entities
    artist = insert_artist(session)
    _insert_facet(session, artist, "scene", "unknown-scene")
    _insert_facet(session, artist, "label", "unknown-label")
    _upgrade(executor)
    assert _assignment_rows(session, artist) == [
        ("label", "unknown-label", "unknown-label"),
        ("scene", "unknown-scene", "unknown-scene"),
    ]
    assert session.execute(text("SELECT kind, source, reviewed FROM scenes")).one() == (
        "translocal",
        "migrated",
        False,
    )
    assert session.execute(
        text("SELECT kind, detail->>'slug' FROM entity_migration_report ORDER BY 2")
    ).all() == [
        ("stub", "unknown-label"),
        ("stub", "unknown-scene"),
    ]


def test_hybrid_tag_value_becomes_raw_tag_entity(legacy_entities):
    session, executor = legacy_entities
    artist = insert_artist(session)
    tag = _insert_tag(session, artist)
    scene = insert_scene(session, "seed-scene")
    session.execute(
        text("INSERT INTO scene_aliases VALUES ('old-name', 'Old name', :id)"),
        {"id": scene},
    )
    matched = _legacy_taxonomy_value(session, "old-name")
    unmatched = _legacy_taxonomy_value(session, "no-entity")
    session.execute(
        text("INSERT INTO genre_taxonomy_raw_tag_facets VALUES (:tag, :facet)"),
        [{"tag": tag, "facet": matched}, {"tag": tag, "facet": unmatched}],
    )
    _upgrade(executor)
    assert session.execute(
        text("SELECT genre_id, scene_id FROM genre_raw_tag_entities")
    ).all() == [(tag, scene)]
    assert _assignment_rows(session, artist) == [("scene", "seed-scene", "seed-scene")]
    assert session.execute(text("SELECT count(*) FROM artist_scenes")).scalar_one() == 0


def test_taxonomy_only_values_are_reported_before_they_are_dropped(legacy_entities):
    session, executor = legacy_entities
    artist = insert_artist(session)
    tag = _insert_tag(session, artist)
    scene = insert_scene(session, "seed-scene")
    session.execute(
        text("INSERT INTO scene_aliases VALUES ('old-name', 'Old name', :id)"),
        {"id": scene},
    )
    matched = _legacy_taxonomy_value(session, "old-name")
    orphan = _legacy_taxonomy_value(session, "no-entity")
    for alias in ("no-entity-a", "no-entity-b"):
        session.execute(
            text("""
                INSERT INTO genre_taxonomy_facet_aliases (dimension, alias_slug, alias_name, facet_id)
                VALUES ('scene', :alias, :alias, :id)
            """),
            {"alias": alias, "id": orphan},
        )
    session.execute(
        text("INSERT INTO genre_taxonomy_raw_tag_facets VALUES (:tag, :facet)"),
        [{"tag": tag, "facet": matched}, {"tag": tag, "facet": orphan}],
    )
    _upgrade(executor)
    rows = session.execute(
        text("""
            SELECT detail->>'dimension', detail->>'slug', detail->>'name',
                   (detail->>'alias_count')::int, (detail->>'tag_count')::int
            FROM entity_migration_report WHERE kind = 'unmigrated_taxonomy_value'
        """)
    ).all()
    assert rows == [("scene", "no-entity", "no-entity", 2, 1)]


def test_facet_alias_clash_is_reported_not_lost(legacy_entities):
    session, executor = legacy_entities
    artist = insert_artist(session)
    insert_scene(session, "already-taken")
    _insert_facet(session, artist, "scene", "other")
    value = _legacy_taxonomy_value(session, "other")
    session.execute(
        text("""
            INSERT INTO genre_taxonomy_facet_aliases (dimension, alias_slug, alias_name, facet_id)
            VALUES ('scene', 'already-taken', 'Already taken', :id),
                   ('scene', 'new-alias', 'New alias', :id)
        """),
        {"id": value},
    )
    _upgrade(executor)
    assert session.execute(
        text("SELECT alias_slug FROM scene_aliases")
    ).scalars().all() == ["new-alias"]
    assert session.execute(
        text("""
        SELECT detail->>'slug', detail->>'alias_slug' FROM entity_migration_report
        WHERE kind = 'alias_conflict'
    """)
    ).one() == ("other", "already-taken")


def test_catalog_label_with_mbid_creates_one_label(legacy_entities):
    session, executor = legacy_entities
    artist = insert_artist(session)
    mbid = "52482ccf-775e-4454-b110-a064d945aa90"
    _catalog_insert(session, artist, "label", mbid=mbid)
    _upgrade(executor)
    assert session.execute(
        text("SELECT musicbrainz_mbid, source, reviewed FROM labels")
    ).one() == (
        mbid,
        "migrated",
        False,
    )


def test_two_catalog_labels_with_same_mbid_create_one_label(legacy_entities):
    session, executor = legacy_entities
    mbid = "52482ccf-775e-4454-b110-a064d945aa90"
    first = insert_artist(session)
    second = insert_artist(session, "second")
    _catalog_insert(session, first, "label", mbid=mbid)
    _catalog_insert(session, second, "label", mbid=mbid)
    session.execute(
        text(
            "UPDATE library_artist_catalog_facets SET slug = 'other-name' WHERE artist_id = :id"
        ),
        {"id": second},
    )
    _upgrade(executor)
    assert session.execute(text("SELECT count(*) FROM labels")).scalar_one() == 1
    assert _assignment_rows(session, first) == _assignment_rows(session, second)
    assert len(_assignment_rows(session, first)) == 1


def test_catalog_scene_rows_deleted_and_label_rows_kept(legacy_entities):
    session, executor = legacy_entities
    artist = insert_artist(session)
    _catalog_insert(session, artist, "label")
    _catalog_insert(session, artist, "scene")
    session.execute(
        text("""
        INSERT INTO catalog_facet_suppressions (dimension, slug, mode, reason)
        VALUES ('scene', 'old-name', 'hidden', 'fixture')
    """)
    )
    _upgrade(executor)
    assert session.execute(
        text("SELECT dimension FROM library_artist_catalog_facets")
    ).scalars().all() == ["label"]
    assert (
        session.execute(text("SELECT dimension FROM catalog_facet_suppressions")).all()
        == []
    )
    assert session.execute(text("SELECT * FROM labels")).all() == []


def test_running_the_data_step_twice_changes_nothing(legacy_entities):
    session, executor = legacy_entities
    artist = insert_artist(session)
    _insert_facet(session, artist, "scene", "stub")
    _upgrade(executor)
    before = (
        session.execute(text("SELECT * FROM scenes")).all(),
        session.execute(text("SELECT * FROM artist_scenes")).all(),
        session.execute(text("SELECT * FROM entity_migration_report")).all(),
    )
    assert all(before)
    _upgrade(executor)
    after = (
        session.execute(text("SELECT * FROM scenes")).all(),
        session.execute(text("SELECT * FROM artist_scenes")).all(),
        session.execute(text("SELECT * FROM entity_migration_report")).all(),
    )
    assert before == after


def test_no_seed_database_creates_stubs_only(legacy_entities):
    session, executor = legacy_entities
    artist = insert_artist(session)
    _insert_facet(session, artist, "scene", "another-scene")
    _insert_facet(session, artist, "scene", "second-scene")
    _upgrade(executor)
    assert session.execute(
        text("SELECT slug, source FROM scenes ORDER BY slug")
    ).all() == [("another-scene", "migrated"), ("second-scene", "migrated")]
    assert (
        session.execute(text("SELECT dimension FROM library_artist_facets")).all() == []
    )


def test_catalog_mbid_is_canonicalized_before_migration_grouping(legacy_entities):
    session, executor = legacy_entities
    mbid = "52482ccf-775e-4454-b110-a064d945aa90"
    first = insert_artist(session)
    second = insert_artist(session, "second")
    _catalog_insert(session, first, "label", mbid=mbid)
    _catalog_insert(session, second, "label", mbid=f"  {mbid.upper()}  ")
    _upgrade(executor)

    assert session.execute(
        text("SELECT musicbrainz_mbid FROM labels")
    ).scalars().all() == [mbid]
    assert _assignment_rows(session, first) == _assignment_rows(session, second)


def test_losing_approved_scene_evidence_is_reported(legacy_entities):
    session, executor = legacy_entities
    artist = insert_artist(session)
    scene = insert_scene(session, "canonical-scene")
    session.execute(
        text("""
            INSERT INTO scene_aliases (alias_slug, alias_name, scene_id)
            VALUES ('older-scene', 'Older Scene', :scene)
        """),
        {"scene": scene},
    )
    _insert_facet(session, artist, "scene", "canonical-scene")
    _insert_facet(session, artist, "scene", "older-scene")
    session.execute(
        text("""
            UPDATE library_artist_facets SET rationale = 'Historical source note'
            WHERE artist_id = :artist AND slug = 'older-scene'
        """),
        {"artist": artist},
    )
    _upgrade(executor)

    assert _assignment_rows(session, artist) == [
        ("scene", "canonical-scene", "canonical-scene"),
    ]
    assert (
        session.execute(
            text("""
        SELECT detail->>'rationale' FROM entity_migration_report
        WHERE kind = 'assignment_collision' AND detail->>'slug' = 'older-scene'
    """)
        ).scalar_one()
        == "Historical source note"
    )
