from alembic import op

from crate.db.schema_sections.catalog_facets_v179 import (
    create_catalog_facets_v179_schema,
    drop_catalog_facets_v179_schema,
)

revision = "179"
down_revision = "178"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_catalog_facets_v179_schema(op)


def downgrade() -> None:
    drop_catalog_facets_v179_schema(op)
