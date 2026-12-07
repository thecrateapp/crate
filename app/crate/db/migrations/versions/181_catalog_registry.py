from alembic import op

from crate.db.schema_sections.catalog_registry_v181 import (
    create_catalog_registry_v181_schema,
    drop_catalog_registry_v181_schema,
)

revision = "181"
down_revision = "180"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_catalog_registry_v181_schema(op)


def downgrade() -> None:
    drop_catalog_registry_v181_schema(op)
