from alembic import op

from crate.db.schema_sections.artist_facet_value_alias_dimensions_v178 import (
    create_artist_facet_value_alias_dimensions_v178_schema,
    drop_artist_facet_value_alias_dimensions_v178_schema,
)

revision = "178"
down_revision = "177"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_artist_facet_value_alias_dimensions_v178_schema(op)


def downgrade() -> None:
    drop_artist_facet_value_alias_dimensions_v178_schema(op)
