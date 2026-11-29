"""Ops problem silences and failed-task index."""

from alembic import op


revision = "172"
down_revision = "171"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ops_problem_silences (
            problem_key TEXT PRIMARY KEY,
            silenced_severity TEXT NOT NULL CHECK (silenced_severity IN ('warning','critical')),
            until TIMESTAMPTZ NULL,
            created_by INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_tasks_failed_updated ON tasks (updated_at) WHERE status = 'failed'"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX IF EXISTS idx_tasks_failed_updated")
    op.execute("DROP TABLE IF EXISTS ops_problem_silences")
