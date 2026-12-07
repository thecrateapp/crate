from alembic import op

from crate.db.schema_sections.catalog_suppressions_v182 import (
    create_catalog_suppressions_v182_schema,
    drop_catalog_suppressions_v182_schema,
)

revision = "182"
down_revision = "181"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_catalog_suppressions_v182_schema(op)


def downgrade() -> None:
    drop_catalog_suppressions_v182_schema(op)
