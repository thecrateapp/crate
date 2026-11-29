"""Federation FED3 catalog snapshots and snapshot imports."""

from alembic import op

from crate.db.schema_sections.federation_snapshots_v173 import (
    create_federation_snapshots_v173_schema,
    drop_federation_snapshots_v173_schema,
)

revision = "173"
down_revision = "172"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_federation_snapshots_v173_schema(op)


def downgrade() -> None:
    # Snapshots are derived data; workers rebuild them and peers re-import.
    drop_federation_snapshots_v173_schema(op)
