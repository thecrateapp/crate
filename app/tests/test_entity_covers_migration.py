from importlib import import_module

import pytest
from crate.db.tx import read_scope
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE
from tests.test_catalog_suppressions_migration import RecordingExecutor

MODULE = "crate.db.migrations.versions.189_entity_covers"


def test_covers_migration_matches_bootstrap(monkeypatch):
    from crate.db.schema_bootstrap import create_schema
    from crate.db.schema_sections.entity_covers_v189 import (
        create_entity_covers_v189_schema,
    )

    migration = import_module(MODULE)
    migrated, section, bootstrap = (
        RecordingExecutor(),
        RecordingExecutor(),
        RecordingExecutor(),
    )
    monkeypatch.setattr(migration, "op", migrated)

    migration.upgrade()
    create_entity_covers_v189_schema(section)
    create_schema(bootstrap)

    assert migrated.statements == section.statements
    assert all(statement in bootstrap.statements for statement in section.statements)
    sql = "\n".join(migrated.statements)
    assert "ALTER TABLE scenes ADD COLUMN IF NOT EXISTS cover_path TEXT" in sql
    assert "ALTER TABLE labels ADD COLUMN IF NOT EXISTS cover_path TEXT" in sql


def test_covers_migration_downgrade_drops_both_columns(monkeypatch):
    migration = import_module(MODULE)
    recorder = RecordingExecutor()
    monkeypatch.setattr(migration, "op", recorder)

    migration.downgrade()

    sql = "\n".join(recorder.statements)
    assert "ALTER TABLE scenes DROP COLUMN IF EXISTS cover_path" in sql
    assert "ALTER TABLE labels DROP COLUMN IF EXISTS cover_path" in sql


def test_revisions():
    migration = import_module(MODULE)
    assert (migration.revision, migration.down_revision) == ("189", "188")


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")
def test_both_tables_have_a_nullable_cover_path(pg_db):
    with read_scope() as session:
        rows = session.execute(
            text("""
                SELECT table_name, is_nullable FROM information_schema.columns
                WHERE column_name = 'cover_path' AND table_name IN ('scenes', 'labels')
                ORDER BY table_name
            """)
        ).all()
    assert [(row[0], row[1]) for row in rows] == [("labels", "YES"), ("scenes", "YES")]
