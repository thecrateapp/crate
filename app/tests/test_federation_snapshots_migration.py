"""FED3: migration 184 creates and drops the federation snapshot tables."""

from __future__ import annotations

from importlib import import_module

from crate.db.schema_sections.federation_snapshots_v184 import (
    create_federation_snapshots_v184_schema,
    drop_federation_snapshots_v184_schema,
)
from tests.test_agent_access_migration import RecordingExecutor

MIGRATION = "crate.db.migrations.versions.184_federation_snapshots"


def test_migration_uses_the_immutable_schema_section(monkeypatch):
    migration = import_module(MIGRATION)
    migrated, section = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", migrated)
    migration.upgrade()
    create_federation_snapshots_v184_schema(section)

    assert migration.revision == "184" and migration.down_revision == "183"
    assert migrated.statements == section.statements
    for table in ("federation_catalog_snapshots", "federation_snapshot_imports"):
        assert any(
            f"CREATE TABLE IF NOT EXISTS {table}" in s for s in migrated.statements
        )

    downgrade, expected = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", downgrade)
    migration.downgrade()
    drop_federation_snapshots_v184_schema(expected)
    assert downgrade.statements == expected.statements
    assert downgrade.statements == [
        "DROP TABLE IF EXISTS federation_snapshot_imports",
        "DROP TABLE IF EXISTS federation_catalog_snapshots",
    ]
