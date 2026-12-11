from alembic import op

from crate.db.schema_sections.artist_facet_assignments_v180 import (
    create_artist_facet_assignments_v180_schema,
    drop_artist_facet_assignments_v180_schema,
)

revision = "180"
down_revision = "179"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_artist_facet_assignments_v180_schema(op)


def downgrade() -> None:
    drop_artist_facet_assignments_v180_schema(op)
