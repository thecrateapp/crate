"""Migration 192 replays its schema section and the bootstrap builds the same tables."""

from importlib import import_module

from tests.test_listening_projection_migrations import RecordingExecutor

MODULE = "crate.db.migrations.versions.192_soulseek_discography"


def test_v192_creates_batches_and_items_tables(monkeypatch):
    from crate.db.schema_sections.soulseek_discography_v192 import (
        create_soulseek_discography_v192_schema,
    )

    migration = import_module(MODULE)
    migrated, section = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", migrated)

    migration.upgrade()
    create_soulseek_discography_v192_schema(section)

    assert migrated.statements == section.statements
    sql = "\n".join(section.statements)
    assert "CREATE TABLE IF NOT EXISTS soulseek_discography_batches" in sql
    assert "CREATE TABLE IF NOT EXISTS soulseek_discography_items" in sql
    assert "UNIQUE (batch_id, release_group_mbid)" in sql
    assert (
        "ON soulseek_discography_batches (artist_mbid) "
        "WHERE status IN ('searching', 'review', 'downloading')"
    ) in sql
    assert "REFERENCES soulseek_discography_batches(id) ON DELETE CASCADE" in sql
    assert "library_artists" not in sql
    assert "library_albums" not in sql


def test_v192_downgrade_drops_both_tables(monkeypatch):
    migration = import_module(MODULE)
    recorder = RecordingExecutor()
    monkeypatch.setattr(migration, "op", recorder)

    migration.downgrade()

    assert recorder.statements == [
        "DROP TABLE IF EXISTS soulseek_discography_items",
        "DROP TABLE IF EXISTS soulseek_discography_batches",
    ]


def test_bootstrap_includes_v192_section():
    from crate.db.schema_bootstrap import create_schema
    from crate.db.schema_sections.soulseek_discography_v192 import (
        create_soulseek_discography_v192_schema,
    )

    bootstrap, section = RecordingExecutor(), RecordingExecutor()
    create_schema(bootstrap)
    create_soulseek_discography_v192_schema(section)

    assert all(statement in bootstrap.statements for statement in section.statements)


def test_revisions():
    migration = import_module(MODULE)
    assert (migration.revision, migration.down_revision) == ("192", "191")
