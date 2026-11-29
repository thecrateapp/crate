"""Federation FED4b lease expiry announcement marker."""

from alembic import op

from crate.db.schema_sections.federation_catalog_lease_expiry_v175 import (
    create_federation_catalog_lease_expiry_v175_schema,
    drop_federation_catalog_lease_expiry_v175_schema,
)

revision = "175"
down_revision = "174"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_federation_catalog_lease_expiry_v175_schema(op)


def downgrade() -> None:
    # The marker only dedupes an event; losing it re-announces once.
    drop_federation_catalog_lease_expiry_v175_schema(op)
