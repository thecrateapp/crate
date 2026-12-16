from importlib import import_module
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.conftest import PG_AVAILABLE


class RecordingExecutor:
    def __init__(self):
        self.statements = []

    def execute(self, statement):
        self.statements.append(" ".join(str(statement).split()))


def _check_migration(monkeypatch, module_name, section_module, create_name, revisions):
    from crate.db.schema_bootstrap import create_schema

    migration = import_module(f"crate.db.migrations.versions.{module_name}")
    create = getattr(
        import_module(f"crate.db.schema_sections.{section_module}"), create_name
    )
    migrated, section, bootstrap = (
        RecordingExecutor(),
        RecordingExecutor(),
        RecordingExecutor(),
    )
    monkeypatch.setattr(migration, "op", migrated)

    migration.upgrade()
    create(section)
    create_schema(bootstrap)

    assert migrated.statements
    assert migrated.statements == section.statements
    assert all(statement in bootstrap.statements for statement in section.statements)
    assert (migration.revision, migration.down_revision) == revisions
    return "\n".join(migrated.statements)


def test_catalog_facets_migration_matches_bootstrap(monkeypatch):
    sql = _check_migration(
        monkeypatch,
        "179_catalog_facets",
        "catalog_facets_v179",
        "create_catalog_facets_v179_schema",
        ("179", "178"),
    )
    for table in (
        "library_artist_catalog_facets",
        "library_artist_catalog_rejections",
        "library_artist_catalog_state",
        "catalog_facet_batches",
        "catalog_facet_batch_changes",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql
    assert "REFERENCES library_artists(id) ON DELETE CASCADE" in sql
    assert "WHERE active" in sql


def test_artist_facet_assignments_catalog_migration_matches_bootstrap(monkeypatch):
    sql = _check_migration(
        monkeypatch,
        "180_artist_facet_assignments_catalog",
        "artist_facet_assignments_v180",
        "create_artist_facet_assignments_v180_schema",
        ("180", "179"),
    )
    assert "FROM library_artist_catalog_facets" in sql
    assert "WHERE active" in sql


def test_v176_view_section_is_left_untouched():
    from crate.db.schema_sections.artist_facet_assignments_v176 import (
        create_artist_facet_assignments_v176_schema,
    )

    recorder = RecordingExecutor()
    create_artist_facet_assignments_v176_schema(recorder)
    assert "library_artist_catalog_facets" not in recorder.statements[0]


def test_downgrades_restore_the_previous_state(monkeypatch):
    view_migration = import_module(
        "crate.db.migrations.versions.180_artist_facet_assignments_catalog"
    )
    table_migration = import_module("crate.db.migrations.versions.179_catalog_facets")
    view_executor, table_executor = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(view_migration, "op", view_executor)
    monkeypatch.setattr(table_migration, "op", table_executor)

    view_migration.downgrade()
    table_migration.downgrade()

    # Back to the v176 view, which does not read the catalog tables.
    assert (
        "CREATE OR REPLACE VIEW artist_facet_assignments" in view_executor.statements[0]
    )
    assert "library_artist_catalog_facets" not in view_executor.statements[0]
    dropped = [
        statement.removeprefix("DROP TABLE IF EXISTS ")
        for statement in table_executor.statements
    ]
    assert dropped.index("catalog_facet_batch_changes") < dropped.index(
        "catalog_facet_batches"
    )
    assert len(dropped) == 5


pg_only = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")


def _insert_artist(session, name: str) -> int:
    return session.execute(
        text(
            "INSERT INTO library_artists (name, slug) VALUES (:name, :slug) RETURNING id"
        ),
        {"name": name, "slug": f"{name.lower().replace(' ', '-')}-{uuid4().hex[:8]}"},
    ).scalar_one()


def _insert_catalog_facet(session, artist_id, slug, name, active, dimension="origin"):
    session.execute(
        text(
            "INSERT INTO library_artist_catalog_facets "
            "(artist_id, dimension, slug, name, confidence, sources, active, "
            "catalog_version) "
            "VALUES (:artist_id, :dimension, :slug, :name, 'high', "
            "CAST(:sources AS jsonb), :active, '2026-12-05')"
        ),
        {
            "artist_id": artist_id,
            "dimension": dimension,
            "slug": slug,
            "name": name,
            "sources": '["discogs", "mb"]',
            "active": active,
        },
    )


def _view_rows(session, artist_id):
    rows = session.execute(
        text(
            "SELECT dimension, slug, name FROM artist_facet_assignments "
            "WHERE artist_id = :artist_id ORDER BY dimension, slug"
        ),
        {"artist_id": artist_id},
    ).all()
    return [tuple(row) for row in rows]


@pg_only
def test_view_includes_only_active_catalog_rows(pg_db):
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        artist_id = _insert_artist(session, "Catalog View Artist")
        other_id = _insert_artist(session, "Catalog Other Artist")
        session.execute(
            text(
                "INSERT INTO library_artist_facets "
                "(artist_id, dimension, slug, name, confidence) "
                "VALUES (:a, 'era', '1990s', '1990s', 'high')"
            ),
            {"a": artist_id},
        )
        _insert_catalog_facet(session, artist_id, "irun", "irun", True)
        _insert_catalog_facet(session, artist_id, "motown", "motown", False, "label")
        _insert_catalog_facet(session, other_id, "bilbao", "bilbao", True)

        assert _view_rows(session, artist_id) == [
            ("era", "1990s", "1990s"),
            ("origin", "irun", "irun"),
        ]
        assert _view_rows(session, other_id) == [("origin", "bilbao", "bilbao")]


@pg_only
def test_view_keeps_facets_derived_from_hybrid_tags(pg_db):
    from crate.db.tx import transaction_scope

    from tests.test_artist_facets import _insert_artist as insert_named_artist
    from tests.test_artist_facets import _seed_hybrid_tag

    genre_id = _seed_hybrid_tag(
        "catalog-view-hybrid-tag", [{"dimension": "era", "name": "1980s"}]
    )
    with transaction_scope() as session:
        artist_id = insert_named_artist(
            session, "Catalog Hybrid Artist", "catalog-hybrid-artist"
        )
        session.execute(
            text("INSERT INTO artist_genres (artist_name, genre_id) VALUES (:n, :g)"),
            {"n": "Catalog Hybrid Artist", "g": genre_id},
        )
        _insert_catalog_facet(session, artist_id, "irun", "irun", True)
        _insert_catalog_facet(session, artist_id, "madrid", "madrid", False)

        assert _view_rows(session, artist_id) == [
            ("era", "1980s", "1980s"),
            ("origin", "irun", "irun"),
        ]


@pg_only
def test_catalog_tables_enforce_their_constraints(pg_db):
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        artist_id = _insert_artist(session, "Catalog Constraint Artist")
        _insert_catalog_facet(session, artist_id, "irun", "irun", True)

    base = {"a": artist_id}

    def rejected(sql):
        with pytest.raises(IntegrityError), transaction_scope() as session:
            session.execute(text(sql), base)

    facet_insert = (
        "INSERT INTO library_artist_catalog_facets (artist_id, dimension, slug, "
        "name, confidence, sources, active, catalog_version) VALUES "
    )
    rejected(facet_insert + "(:a, 'mood', 'x', 'x', 'high', '[]', true, 'v')")
    rejected(facet_insert + "(:a, 'origin', 'Bad Slug', 'x', 'high', '[]', true, 'v')")
    rejected(facet_insert + "(:a, 'origin', 'x', 'x', 'certain', '[]', true, 'v')")
    rejected(facet_insert + "(:a, 'origin', 'irun', 'irun', 'high', '[]', true, 'v')")
    rejected(
        "INSERT INTO library_artist_catalog_state (artist_id, status) "
        "VALUES (:a, 'weird')"
    )
    batch_insert = (
        "INSERT INTO catalog_facet_batches (kind, mode, status, catalog_version) "
        "VALUES "
    )
    rejected(batch_insert + "('other', 'auto', 'applied', 'v')")
    rejected(batch_insert + "('sweep', 'manual', 'applied', 'v')")
    rejected(batch_insert + "('sweep', 'auto', 'done', 'v')")

    with transaction_scope() as session:
        for status in ("found", "not_found", "mismatch", "pending", "error"):
            session.execute(
                text(
                    "INSERT INTO library_artist_catalog_state (artist_id, status) "
                    "VALUES (:a, :s) ON CONFLICT (artist_id) DO UPDATE SET status = :s"
                ),
                {"a": artist_id, "s": status},
            )
        batch_id = session.execute(
            text(batch_insert + "('sweep', 'review', 'previewed', 'v') RETURNING id")
        ).scalar_one()
        for action in ("add", "update", "remove"):
            session.execute(
                text(
                    "INSERT INTO catalog_facet_batch_changes "
                    "(batch_id, artist_id, dimension, slug, action) "
                    "VALUES (:b, :a, 'origin', :s, :action)"
                ),
                {
                    "b": batch_id,
                    "a": artist_id,
                    "s": f"slug-{action}",
                    "action": action,
                },
            )
        session.execute(
            text(
                "INSERT INTO library_artist_catalog_rejections "
                "(artist_id, dimension, slug) VALUES (:a, 'origin', 'irun')"
            ),
            base,
        )

    with transaction_scope() as session:
        session.execute(
            text("DELETE FROM catalog_facet_batches WHERE id = :b"), {"b": batch_id}
        )
        remaining = session.execute(
            text(
                "SELECT count(*) FROM catalog_facet_batch_changes WHERE batch_id = :b"
            ),
            {"b": batch_id},
        ).scalar_one()
        assert remaining == 0
        session.execute(text("DELETE FROM library_artists WHERE id = :a"), base)
        for table in (
            "library_artist_catalog_facets",
            "library_artist_catalog_rejections",
            "library_artist_catalog_state",
        ):
            count = session.execute(
                text(f"SELECT count(*) FROM {table} WHERE artist_id = :a"), base
            ).scalar_one()
            assert count == 0


@pg_only
def test_real_downgrade_and_idempotent_upgrade(pg_db, monkeypatch):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from crate.db.engine import get_engine

    entities_migration = import_module(
        "crate.db.migrations.versions.183_scene_label_entities"
    )
    view_migration = import_module(
        "crate.db.migrations.versions.180_artist_facet_assignments_catalog"
    )
    table_migration = import_module("crate.db.migrations.versions.179_catalog_facets")
    # Its table points at the batches, so it goes down first and comes up last.
    suppression_migration = import_module(
        "crate.db.migrations.versions.182_catalog_suppressions"
    )

    def exists(connection, name):
        return (
            connection.execute(text("SELECT to_regclass(:n)"), {"n": name}).scalar_one()
            is not None
        )

    def view_reads_catalog(connection):
        definition = connection.execute(
            text("SELECT pg_get_viewdef('artist_facet_assignments'::regclass)")
        ).scalar_one()
        return "library_artist_catalog_facets" in definition

    with get_engine().connect() as connection:
        transaction = connection.begin()
        try:
            operations = Operations(MigrationContext.configure(connection))
            facet_stats_migration = import_module(
                "crate.db.migrations.versions.185_user_facet_stats"
            )
            monkeypatch.setattr(facet_stats_migration, "op", operations)
            facet_stats_migration.downgrade()
            monkeypatch.setattr(entities_migration, "op", operations)
            entities_migration.downgrade()
            monkeypatch.setattr(view_migration, "op", operations)
            monkeypatch.setattr(table_migration, "op", operations)
            monkeypatch.setattr(suppression_migration, "op", operations)

            assert exists(connection, "library_artist_catalog_facets")
            assert exists(connection, "catalog_facet_suppressions")
            assert view_reads_catalog(connection)

            suppression_migration.downgrade()
            assert not exists(connection, "catalog_facet_suppressions")
            view_migration.downgrade()
            assert not view_reads_catalog(connection)
            table_migration.downgrade()
            assert not exists(connection, "library_artist_catalog_facets")
            assert not exists(connection, "catalog_facet_batch_changes")

            for _ in range(2):
                table_migration.upgrade()
                view_migration.upgrade()
                suppression_migration.upgrade()
            assert exists(connection, "catalog_facet_suppressions")
            assert exists(connection, "library_artist_catalog_state")
            assert view_reads_catalog(connection)
        finally:
            transaction.rollback()
