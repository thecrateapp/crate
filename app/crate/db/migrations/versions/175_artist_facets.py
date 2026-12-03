from alembic import op

from crate.db.schema_sections.artist_facets_v175 import (
    create_artist_facets_v175_schema,
    drop_artist_facets_v175_schema,
)

revision = "175"
down_revision = "174"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_artist_facets_v175_schema(op)


def downgrade() -> None:
    drop_artist_facets_v175_schema(op)
