"""Federation FED7 catalogue integrity: digest sets and check state."""

from alembic import op

from crate.db.schema_sections.federation_catalog_integrity_v176 import (
    create_federation_catalog_integrity_v176_schema,
    drop_federation_catalog_integrity_v176_schema,
)

revision = "176"
down_revision = "175"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_federation_catalog_integrity_v176_schema(op)


def downgrade() -> None:
    # Digest sets are rebuilt on demand and the check state is advisory.
    drop_federation_catalog_integrity_v176_schema(op)
