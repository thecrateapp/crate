"""Migration 191 admits the scene and label refinement actions."""

from importlib import import_module

import pytest
from crate.ai.actions import ACTIONS
from crate.db.schema_bootstrap import create_schema
from crate.db.schema_sections.ai_action_entity_refine_v191 import (
    V191_ACTIONS_SQL,
    V191_NEW_ACTIONS,
    create_ai_action_entity_refine_v191_schema,
    drop_ai_action_entity_refine_v191_schema,
)
from crate.db.schema_sections.entities_v183 import create_entities_v183_schema
from crate.db.tx import transaction_scope
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_agent_access_migration import RecordingExecutor, SessionExecutor
from tests.test_ai_action_migration import (
    TABLES,
    _action_checks,
    _check_count,
    _count,
    _profile,
    _use,
)

MIGRATION = "crate.db.migrations.versions.191_ai_action_entity_refine"


def test_migration_and_bootstrap_use_the_same_schema(monkeypatch):
    migration = import_module(MIGRATION)
    migrated, section, bootstrap, previous = (
        RecordingExecutor(),
        RecordingExecutor(),
        RecordingExecutor(),
        RecordingExecutor(),
    )
    monkeypatch.setattr(migration, "op", migrated)
    migration.upgrade()
    create_ai_action_entity_refine_v191_schema(section)
    create_schema(bootstrap)
    create_entities_v183_schema(previous)

    assert V191_NEW_ACTIONS == ("scenes.refine", "labels.refine")
    assert (migration.revision, migration.down_revision) == ("191", "190")
    assert migrated.statements == section.statements
    joined = "\n".join(bootstrap.statements)
    assert all(statement in joined for statement in section.statements)
    # Bootstrap widens the CHECKs after revision 183 wrote them.
    assert joined.rindex(previous.statements[-1]) < joined.rindex(
        section.statements[-1]
    )
    added = [s for s in section.statements if "ADD CONSTRAINT" in s]
    assert len(added) == len(TABLES)
    for statement in added:
        for action_id in ACTIONS:
            assert f"'{action_id}'" in statement
        assert "NOT VALID" not in statement
    assert V191_ACTIONS_SQL.endswith(",'scenes.refine','labels.refine'")

    downgrade = RecordingExecutor()
    monkeypatch.setattr(migration, "op", downgrade)
    migration.downgrade()
    expected = RecordingExecutor()
    drop_ai_action_entity_refine_v191_schema(expected)
    assert downgrade.statements == expected.statements
    assert downgrade.statements[0] == (
        "DELETE FROM ai_action_bindings "
        "WHERE action_id IN ('scenes.refine','labels.refine')"
    )
    for statement in (s for s in downgrade.statements if "ADD CONSTRAINT" in s):
        assert "'scenes.refine'" not in statement
        assert "'labels.refine'" not in statement
        assert "'scenes.description.generate'" in statement


@pytest.mark.parametrize("action_id", V191_NEW_ACTIONS)
def test_migrated_database_admits_the_refine_actions(pg_db, action_id):
    with transaction_scope() as session:
        assert all(valid for _, valid in _action_checks(session).values())
        connection, profile = _profile(session)
        _use(session, action_id, connection, profile, f"{action_id}-key")
        for table in TABLES:
            assert _count(session, table, action_id) == 1

    with pytest.raises(IntegrityError), transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO ai_action_bindings(action_id, profile_id, profile_version) "
                "SELECT 'scenes.rewrite', id, 1 FROM ai_profiles LIMIT 1"
            )
        )


def test_downgrade_then_upgrade_on_an_existing_database(pg_db, monkeypatch):
    migration = import_module(MIGRATION)
    refine = "labels.refine"
    with transaction_scope() as session:
        before = {table: _check_count(session, table) for table in TABLES}
        connection, profile = _profile(session)
        _use(session, refine, connection, profile, "refine-key")
        _use(session, "scenes.description.generate", connection, profile, "desc-key")

        monkeypatch.setattr(migration, "op", SessionExecutor(session))
        migration.downgrade()

        assert {table: _check_count(session, table) for table in TABLES} == before
        checks = _action_checks(session)
        assert checks["ai_action_bindings"][1] is True
        assert not any(
            checks[table][1] for table in TABLES if table != "ai_action_bindings"
        )
        assert _count(session, "ai_action_bindings", refine) == 0
        assert _count(session, "ai_action_bindings", "scenes.description.generate") == 1
        # History of the dropped action is kept.
        for table in TABLES[1:]:
            assert _count(session, table, refine) == 1

        # Upgrading the downgraded database (twice: idempotent) admits it again.
        migration.upgrade()
        migration.upgrade()

        assert {table: _check_count(session, table) for table in TABLES} == before
        assert all(valid for _, valid in _action_checks(session).values())
        _use(session, refine, *_profile(session), "again-key")
