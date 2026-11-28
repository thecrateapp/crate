"""Federation FED4 per-peer metadata leases."""

from alembic import op

from crate.db.schema_sections.federation_catalog_leases_v171 import (
    create_federation_catalog_leases_v171_schema,
    drop_federation_catalog_leases_v171_schema,
)

revision = "171"
down_revision = "170"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_federation_catalog_leases_v171_schema(op)


def downgrade() -> None:
    # Leases are receiver-side freshness state; the next sync renews them.
    drop_federation_catalog_leases_v171_schema(op)
