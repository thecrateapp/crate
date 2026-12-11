"""Federation FED3 catalog snapshots and snapshot imports."""

from alembic import op

from crate.db.schema_sections.federation_snapshots_v184 import (
    create_federation_snapshots_v184_schema,
    drop_federation_snapshots_v184_schema,
)

revision = "184"
down_revision = "183"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_federation_snapshots_v184_schema(op)


def downgrade() -> None:
    # Snapshots are derived data; workers rebuild them and peers re-import.
    drop_federation_snapshots_v184_schema(op)
