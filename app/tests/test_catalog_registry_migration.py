from importlib import import_module

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.conftest import PG_AVAILABLE


class RecordingExecutor:
    def __init__(self):
        self.statements = []

    def execute(self, statement):
        self.statements.append(" ".join(str(statement).split()))


def test_catalog_registry_migration_matches_bootstrap(monkeypatch):
    from crate.db.schema_bootstrap import create_schema
    from crate.db.schema_sections.catalog_registry_v181 import (
        create_catalog_registry_v181_schema,
    )

    migration = import_module("crate.db.migrations.versions.181_catalog_registry")
    migrated, section, bootstrap = (
        RecordingExecutor(),
        RecordingExecutor(),
        RecordingExecutor(),
    )
    monkeypatch.setattr(migration, "op", migrated)

    migration.upgrade()
    create_catalog_registry_v181_schema(section)
    create_schema(bootstrap)

    assert migrated.statements
    assert migrated.statements == section.statements
    assert all(statement in bootstrap.statements for statement in section.statements)
    sql = "\n".join(migrated.statements)
    assert "CREATE TABLE IF NOT EXISTS catalog_registry_entries" in sql
    assert "PRIMARY KEY (kind, entry_key, catalog_version)" in sql


def test_revisions():
    migration = import_module("crate.db.migrations.versions.181_catalog_registry")
    assert (migration.revision, migration.down_revision) == ("181", "180")


def test_downgrade_drops_the_table(monkeypatch):
    migration = import_module("crate.db.migrations.versions.181_catalog_registry")
    executor = RecordingExecutor()
    monkeypatch.setattr(migration, "op", executor)

    migration.downgrade()

    assert executor.statements == ["DROP TABLE IF EXISTS catalog_registry_entries"]


pg_only = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")


@pg_only
def test_slug_and_state_checks(pg_db):
    from crate.db.tx import transaction_scope

    insert = (
        "INSERT INTO catalog_registry_entries "
        "(kind, entry_key, catalog_version, state, slug, name, mark, record) "
        "VALUES (:kind, :key, 'v1', :state, :slug, 'n', :mark, '{}'::jsonb)"
    )
    good = {
        "kind": "scene",
        "key": "madchester",
        "state": "published",
        "slug": "madchester",
        "mark": "fixed",
    }
    with transaction_scope() as session:
        session.execute(text(insert), good)

    def rejected(**override):
        with pytest.raises(IntegrityError), transaction_scope() as session:
            session.execute(text(insert), {**good, "key": "other", **override})

    rejected(state="other")
    rejected(slug="Bad Slug")
    rejected(kind="artist")
    rejected(mark="invented")
    with pytest.raises(IntegrityError), transaction_scope() as session:
        session.execute(text(insert), good)

    with transaction_scope() as session:
        session.execute(
            text("DELETE FROM catalog_registry_entries WHERE catalog_version = 'v1'")
        )
