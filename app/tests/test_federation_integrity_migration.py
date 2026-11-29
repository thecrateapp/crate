"""FED7: migration 173 creates and drops the digest set table and check columns."""

from __future__ import annotations

from importlib import import_module

from sqlalchemy import text

from crate.db.schema_sections.federation_catalog_integrity_v173 import (
    create_federation_catalog_integrity_v173_schema,
    drop_federation_catalog_integrity_v173_schema,
)
from crate.db.tx import transaction_scope
from tests.test_agent_access_migration import RecordingExecutor, SessionExecutor

MIGRATION = "crate.db.migrations.versions.173_federation_catalog_integrity"
_TABLE = (
    "SELECT count(*) FROM information_schema.tables "
    "WHERE table_name = 'federation_catalog_digest_sets'"
)
_COLUMNS = (
    "SELECT count(*) FROM information_schema.columns WHERE "
    "table_name = 'federation_catalog_cursors' "
    "AND column_name IN ('integrity_next_at', 'integrity_json')"
)


def test_migration_uses_the_immutable_schema_section(monkeypatch):
    migration = import_module(MIGRATION)
    assert migration.revision == "173" and migration.down_revision == "172"
    migrated, section = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", migrated)
    migration.upgrade()
    create_federation_catalog_integrity_v173_schema(section)
    assert migrated.statements == section.statements

    down, expected = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", down)
    migration.downgrade()
    drop_federation_catalog_integrity_v173_schema(expected)
    assert down.statements == expected.statements
    assert len(down.statements) == 3


def test_migration_173_roundtrip(pg_db):
    with transaction_scope() as session:
        executor = SessionExecutor(session)
        assert session.execute(text(_TABLE)).scalar() == 1
        assert session.execute(text(_COLUMNS)).scalar() == 2
        drop_federation_catalog_integrity_v173_schema(executor)
        assert session.execute(text(_TABLE)).scalar() == 0
        assert session.execute(text(_COLUMNS)).scalar() == 0
        create_federation_catalog_integrity_v173_schema(executor)
        create_federation_catalog_integrity_v173_schema(executor)
        assert session.execute(text(_TABLE)).scalar() == 1
        assert session.execute(text(_COLUMNS)).scalar() == 2
