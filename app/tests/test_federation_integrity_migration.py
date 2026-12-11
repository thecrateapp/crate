"""FED7: migration 187 creates and drops the digest set table and check columns."""

from __future__ import annotations

from importlib import import_module

from sqlalchemy import text

from crate.db.schema_sections.federation_catalog_integrity_v187 import (
    create_federation_catalog_integrity_v187_schema,
    drop_federation_catalog_integrity_v187_schema,
)
from crate.db.tx import transaction_scope
from tests.test_agent_access_migration import RecordingExecutor, SessionExecutor

MIGRATION = "crate.db.migrations.versions.187_federation_catalog_integrity"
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
    assert migration.revision == "187" and migration.down_revision == "186"
    migrated, section = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", migrated)
    migration.upgrade()
    create_federation_catalog_integrity_v187_schema(section)
    assert migrated.statements == section.statements

    down, expected = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", down)
    migration.downgrade()
    drop_federation_catalog_integrity_v187_schema(expected)
    assert down.statements == expected.statements
    assert len(down.statements) == 3


def test_migration_187_roundtrip(pg_db):
    with transaction_scope() as session:
        executor = SessionExecutor(session)
        assert session.execute(text(_TABLE)).scalar() == 1
        assert session.execute(text(_COLUMNS)).scalar() == 2
        drop_federation_catalog_integrity_v187_schema(executor)
        assert session.execute(text(_TABLE)).scalar() == 0
        assert session.execute(text(_COLUMNS)).scalar() == 0
        create_federation_catalog_integrity_v187_schema(executor)
        create_federation_catalog_integrity_v187_schema(executor)
        assert session.execute(text(_TABLE)).scalar() == 1
        assert session.execute(text(_COLUMNS)).scalar() == 2
