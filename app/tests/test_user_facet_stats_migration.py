"""Migration 190 replays its schema section and the bootstrap builds the same tables."""

from importlib import import_module

import pytest
from sqlalchemy import text

from crate.db.tx import read_scope
from tests.conftest import PG_AVAILABLE
from tests.test_listening_projection_migrations import RecordingExecutor

MODULE = "crate.db.migrations.versions.190_user_facet_stats"


def test_migration_replays_the_schema_section(monkeypatch):
    from crate.db.schema_sections.activity_v190 import (
        create_user_facet_stats_v190_schema,
    )

    migration = import_module(MODULE)
    migrated, section = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", migrated)

    migration.upgrade()
    create_user_facet_stats_v190_schema(section)

    assert migrated.statements == section.statements
    sql = "\n".join(section.statements)
    for kind in ("scene", "label"):
        assert f"CREATE TABLE IF NOT EXISTS user_{kind}_stats" in sql
        assert (
            f"{kind}_id INTEGER NOT NULL REFERENCES {kind}s(id) ON DELETE CASCADE"
        ) in sql
        assert f"PRIMARY KEY (user_id, stat_window, {kind}_id)" in sql
        assert (
            f"CREATE INDEX IF NOT EXISTS idx_user_{kind}_stats_lookup "
            f"ON user_{kind}_stats(user_id, stat_window, play_count DESC)"
        ) in section.statements
    assert "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE" in sql
    assert "artist_count INTEGER NOT NULL DEFAULT 0" in sql
    marker = section.statements[-1]
    assert "to_regclass('user_listening_projection_state') IS NOT NULL" in marker
    assert (
        "ADD COLUMN IF NOT EXISTS facet_stats_version INTEGER NOT NULL DEFAULT 0"
    ) in marker


def test_bootstrap_runs_the_section_after_the_entity_tables():
    from crate.db.schema_bootstrap import create_schema
    from crate.db.schema_sections.activity_v190 import (
        create_user_facet_stats_v190_schema,
    )

    bootstrap, section = RecordingExecutor(), RecordingExecutor()
    create_schema(bootstrap)
    create_user_facet_stats_v190_schema(section)

    assert all(statement in bootstrap.statements for statement in section.statements)
    scenes = next(
        index
        for index, statement in enumerate(bootstrap.statements)
        if statement.startswith("CREATE TABLE IF NOT EXISTS scenes")
    )
    first = bootstrap.statements.index(section.statements[0])
    assert first > scenes


def test_downgrade_drops_both_rollups(monkeypatch):
    migration = import_module(MODULE)
    recorder = RecordingExecutor()
    monkeypatch.setattr(migration, "op", recorder)

    migration.downgrade()

    assert recorder.statements == [
        "DROP TABLE IF EXISTS user_label_stats",
        "DROP TABLE IF EXISTS user_scene_stats",
        "ALTER TABLE IF EXISTS user_listening_projection_state "
        "DROP COLUMN IF EXISTS facet_stats_version",
    ]


def test_revisions():
    migration = import_module(MODULE)
    assert (migration.revision, migration.down_revision) == ("190", "189")


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")
def test_migrated_head_has_both_rollups_keyed_by_entity(pg_db):
    with read_scope() as session:
        rows = session.execute(
            text("""
                SELECT table_name, column_name FROM information_schema.columns
                WHERE table_name IN ('user_scene_stats', 'user_label_stats')
                ORDER BY table_name, ordinal_position
            """)
        ).all()
    columns: dict[str, list[str]] = {}
    for table, column in rows:
        columns.setdefault(table, []).append(column)
    metrics = [
        "play_count",
        "complete_play_count",
        "minutes_listened",
        "first_played_at",
        "last_played_at",
        "artist_count",
    ]
    assert columns == {
        "user_label_stats": ["user_id", "stat_window", "label_id", *metrics],
        "user_scene_stats": ["user_id", "stat_window", "scene_id", *metrics],
    }


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")
def test_migrated_head_has_the_facet_marker_on_the_projection_state(pg_db):
    with read_scope() as session:
        row = session.execute(
            text("""
                SELECT data_type, is_nullable, column_default
                FROM information_schema.columns
                WHERE table_name = 'user_listening_projection_state'
                  AND column_name = 'facet_stats_version'
            """)
        ).one()
    assert tuple(row) == ("integer", "NO", "0")
