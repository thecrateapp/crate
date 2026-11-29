from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "app/crate/db/migrations/versions/172_ops_problem_silences.py"


def test_migration_source_defines_table_and_failed_task_index():
    src = MIGRATION.read_text()
    assert 'revision = "172"' in src
    assert 'down_revision = "171"' in src
    assert "CREATE TABLE IF NOT EXISTS ops_problem_silences" in src
    assert "CHECK (silenced_severity IN ('warning','critical'))" in src
    assert "REFERENCES users(id) ON DELETE SET NULL" in src
    assert "autocommit_block()" in src
    assert (
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_tasks_failed_updated "
        "ON tasks (updated_at) WHERE status = 'failed'"
    ) in src
    down = src.split("def downgrade")[1]
    assert "DROP TABLE IF EXISTS ops_problem_silences" in down
    assert "DROP INDEX IF EXISTS idx_tasks_failed_updated" in down
    assert src.index("autocommit_block()") < src.index("CREATE INDEX CONCURRENTLY")


def test_upsert_then_list_returns_row(pg_db):
    from crate.db.repositories.ops_problem_silences import (
        list_problem_silences,
        upsert_problem_silence,
    )

    until = datetime.now(timezone.utc) + timedelta(hours=24)
    upsert_problem_silence(
        "a", silenced_severity="warning", until=until, created_by=None
    )
    rows = list_problem_silences()
    assert len(rows) == 1
    row = rows[0]
    assert row["problem_key"] == "a"
    assert row["silenced_severity"] == "warning"
    assert row["until"] == until
    assert row["created_by"] is None
    assert row["created_at"] is not None


def test_second_upsert_replaces_until_and_severity(pg_db):
    from crate.db.repositories.ops_problem_silences import (
        list_problem_silences,
        upsert_problem_silence,
    )

    until = datetime.now(timezone.utc) + timedelta(hours=1)
    upsert_problem_silence(
        "a", silenced_severity="warning", until=until, created_by=None
    )
    upsert_problem_silence(
        "a", silenced_severity="critical", until=None, created_by=None
    )
    rows = list_problem_silences()
    assert len(rows) == 1
    assert rows[0]["silenced_severity"] == "critical"
    assert rows[0]["until"] is None


def test_delete_returns_deleted_count(pg_db):
    from crate.db.repositories.ops_problem_silences import (
        delete_problem_silences,
        list_problem_silences,
        upsert_problem_silence,
    )

    for key in ("a", "b", "c"):
        upsert_problem_silence(
            key, silenced_severity="warning", until=None, created_by=None
        )
    assert delete_problem_silences(["a", "b", "zzz"]) == 2
    assert [r["problem_key"] for r in list_problem_silences()] == ["c"]
    assert delete_problem_silences([]) == 0
