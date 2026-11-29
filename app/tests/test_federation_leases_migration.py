"""FED4: migration 174 adds and backfills per-peer metadata leases."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from importlib import import_module
from uuid import uuid4

import pytest
from sqlalchemy import text

from crate.db.schema_sections.federation_catalog_leases_v174 import (
    create_federation_catalog_leases_v174_schema,
    drop_federation_catalog_leases_v174_schema,
)
from crate.federation.leases import (
    LEASE_RENEW_REMAINING,
    LEASE_VALID_SQL,
    METADATA_LEASE_TTL,
    lease_needs_renewal,
    lease_valid_sql,
)
from tests.test_agent_access_migration import RecordingExecutor, SessionExecutor

MIGRATION = "crate.db.migrations.versions.174_federation_catalog_leases"


def test_migration_uses_the_immutable_schema_section(monkeypatch):
    migration = import_module(MIGRATION)
    migrated, section = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", migrated)
    migration.upgrade()
    create_federation_catalog_leases_v174_schema(section)

    assert migration.revision == "174" and migration.down_revision == "173"
    assert migrated.statements == section.statements
    assert any(
        "ADD COLUMN IF NOT EXISTS lease_expires_at" in s for s in migrated.statements
    )
    assert any(
        "ADD COLUMN IF NOT EXISTS lease_revoked_at" in s for s in migrated.statements
    )

    downgrade, expected = RecordingExecutor(), RecordingExecutor()
    monkeypatch.setattr(migration, "op", downgrade)
    migration.downgrade()
    drop_federation_catalog_leases_v174_schema(expected)
    assert downgrade.statements == expected.statements
    assert "lease_expires_at" in downgrade.statements[0]
    assert "lease_revoked_at" in downgrade.statements[0]


def test_migration_backfills_leases_for_synced_peers(pg_db):
    from crate.db.tx import transaction_scope
    from tests.conftest import approve_federation_node

    del pg_db
    synced, unsynced = str(uuid4()), str(uuid4())
    executor_columns = (
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'federation_catalog_cursors' "
        "AND column_name IN ('lease_expires_at', 'lease_revoked_at')"
    )
    with transaction_scope() as session:
        approve_federation_node(session, synced)
        approve_federation_node(session, unsynced)
        drop_federation_catalog_leases_v174_schema(SessionExecutor(session))
        assert session.execute(text(executor_columns)).all() == []
        session.execute(
            text(
                "INSERT INTO federation_catalog_cursors "
                "(node_uid, full_sync_completed_at) "
                "VALUES (CAST(:n AS uuid), NOW())"
            ),
            {"n": synced},
        )
        session.execute(
            text(
                "INSERT INTO federation_catalog_cursors (node_uid) VALUES (CAST(:n AS uuid))"
            ),
            {"n": unsynced},
        )
        create_federation_catalog_leases_v174_schema(SessionExecutor(session))
        create_federation_catalog_leases_v174_schema(SessionExecutor(session))
        rows = {
            str(r["node_uid"]): r
            for r in session.execute(
                text(
                    "SELECT node_uid, lease_expires_at, lease_revoked_at "
                    "FROM federation_catalog_cursors"
                )
            ).mappings()
        }
    lease = rows[synced]["lease_expires_at"]
    assert abs((lease - datetime.now(UTC)) - timedelta(hours=24)) < timedelta(minutes=5)
    assert rows[synced]["lease_revoked_at"] is None
    assert rows[unsynced]["lease_expires_at"] is None


def test_lease_needs_renewal_at_half_life():
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    assert METADATA_LEASE_TTL == timedelta(hours=24)
    assert LEASE_RENEW_REMAINING == timedelta(hours=12)
    assert lease_needs_renewal(None, now=now) is True
    assert lease_needs_renewal(now + timedelta(hours=13), now=now) is False
    assert lease_needs_renewal(now + timedelta(hours=11), now=now) is True
    assert lease_needs_renewal(now - timedelta(hours=1), now=now) is True


def test_search_lease_ttl_aliases_the_metadata_lease():
    from crate.federation.results_envelope import SEARCH_LEASE_TTL

    assert SEARCH_LEASE_TTL == METADATA_LEASE_TTL


def test_lease_valid_sql_takes_an_alias_and_rejects_non_identifiers():
    assert LEASE_VALID_SQL == lease_valid_sql("c")
    assert lease_valid_sql("cur") == (
        "(cur.lease_revoked_at IS NULL AND "
        "(cur.lease_expires_at IS NULL OR cur.lease_expires_at > NOW()))"
    )
    for bad in ("c; DROP TABLE x", "a.b", "", "1c", "c "):
        with pytest.raises(ValueError):
            lease_valid_sql(bad)
