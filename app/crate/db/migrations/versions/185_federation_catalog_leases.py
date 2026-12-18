"""Federation FED4 per-peer metadata leases."""

from alembic import op

from crate.db.schema_sections.federation_catalog_leases_v185 import (
    create_federation_catalog_leases_v185_schema,
    drop_federation_catalog_leases_v185_schema,
)

revision = "185"
down_revision = "184"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_federation_catalog_leases_v185_schema(op)


def downgrade() -> None:
    # Leases are receiver-side freshness state; the next sync renews them.
    drop_federation_catalog_leases_v185_schema(op)
