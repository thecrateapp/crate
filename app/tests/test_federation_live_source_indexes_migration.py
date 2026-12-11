"""Migration 188: partial indexes on live federated sources (FED4b guard, B2)."""

from __future__ import annotations

from importlib import import_module

import pytest
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

pg = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

MIGRATION = "crate.db.migrations.versions.188_federation_live_source_indexes"
_LIVE = "source_kind = 'federated' AND source_deleted_at IS NULL AND NOT source_stale"


class _Context:
    def __init__(self, log):
        self.log = log

    def autocommit_block(self):
        log = self.log

        class _Block:
            def __enter__(self_):
                log.append("BEGIN AUTOCOMMIT")

            def __exit__(self_, *_exc):
                log.append("END AUTOCOMMIT")

        return _Block()


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar(self):
        return self.value


class _Op:
    """Records DDL; the index health probe answers from ``health``."""

    def __init__(self, health):
        self.statements: list[str] = []
        self.health = list(health)

    def get_context(self):
        return _Context(self.statements)

    def get_bind(self):
        op = self

        class _Bind:
            def execute(self_, _statement, _params=None):
                return _Result(op.health.pop(0))

        return _Bind()

    def execute(self, statement):
        self.statements.append(" ".join(statement.split()))


def test_revision_follows_187():
    migration = import_module(MIGRATION)
    assert (migration.revision, migration.down_revision) == ("188", "187")


def test_upgrade_builds_both_indexes_concurrently_in_autocommit(monkeypatch):
    migration = import_module(MIGRATION)
    # Neither index exists yet (NULL), then each is healthy after its build.
    op = _Op([None, True, None, True])
    monkeypatch.setattr(migration, "op", op)
    migration.upgrade()
    assert op.statements == [
        "BEGIN AUTOCOMMIT",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_global_sources_live_node "
        f"ON global_catalog_sources (node_uid) WHERE {_LIVE}",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_global_sources_live_entity "
        "ON global_catalog_sources (entity_type, global_entity_uid) "
        f"INCLUDE (node_uid) WHERE {_LIVE}",
        "END AUTOCOMMIT",
    ]


def test_upgrade_rebuilds_an_invalid_index_and_fails_if_still_invalid(monkeypatch):
    migration = import_module(MIGRATION)
    op = _Op([False, True, True, True])
    monkeypatch.setattr(migration, "op", op)
    migration.upgrade()
    assert op.statements[1] == (
        "DROP INDEX CONCURRENTLY IF EXISTS idx_global_sources_live_node"
    )

    op = _Op([None, False])
    monkeypatch.setattr(migration, "op", op)
    with pytest.raises(RuntimeError, match="idx_global_sources_live_node"):
        migration.upgrade()


def test_downgrade_drops_both_indexes(monkeypatch):
    migration = import_module(MIGRATION)
    op = _Op([])
    monkeypatch.setattr(migration, "op", op)
    migration.downgrade()
    assert op.statements == [
        "BEGIN AUTOCOMMIT",
        "DROP INDEX CONCURRENTLY IF EXISTS idx_global_sources_live_node",
        "DROP INDEX CONCURRENTLY IF EXISTS idx_global_sources_live_entity",
        "END AUTOCOMMIT",
    ]


@pg
def test_migrated_database_has_valid_partial_indexes(pg_db):
    from crate.db.tx import read_scope

    with read_scope() as session:
        rows = dict(
            session.execute(
                text(
                    "SELECT c.relname, pg_get_indexdef(i.indexrelid) "
                    "FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                    "WHERE c.relname IN ('idx_global_sources_live_node', "
                    "'idx_global_sources_live_entity') AND i.indisvalid"
                )
            ).all()
        )
    assert set(rows) == {
        "idx_global_sources_live_node",
        "idx_global_sources_live_entity",
    }
    assert "INCLUDE (node_uid)" in rows["idx_global_sources_live_entity"]
    for definition in rows.values():
        assert "source_kind = 'federated'::text" in definition
        assert "source_deleted_at IS NULL" in definition
        assert "NOT source_stale" in definition


@pg
def test_guard_probe_uses_the_live_node_index(pg_db):
    """The hidden-peer guard is an index probe, not a walk over a peer's rows."""
    from crate.db.queries.federation_visibility import HIDDEN_PEERS_SQL
    from crate.db.tx import read_scope, transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO federation_catalog_cursors (node_uid, lease_revoked_at) "
                "SELECT md5('node-' || n)::uuid, NOW() FROM generate_series(1, 20) n"
            )
        )
        session.execute(
            text(
                "INSERT INTO global_catalog_sources (entity_type, global_entity_uid, "
                "source_kind, node_uid, remote_entity_uid, match_key, "
                "source_deleted_at, source_stale) "
                "SELECT 'track', md5('t-' || i)::uuid, 'federated', "
                "md5('node-' || (i % 20))::uuid, 'r-' || i, 'mk-' || i, "
                "CASE WHEN i % 20 = 0 THEN NOW() END, i % 20 = 0 "
                "FROM generate_series(1, 4000) i"
            )
        )
        session.execute(text("ANALYZE global_catalog_sources"))
    with read_scope() as session:
        plan = "\n".join(session.execute(text("EXPLAIN " + HIDDEN_PEERS_SQL)).scalars())
    assert "idx_global_sources_live_node" in plan
