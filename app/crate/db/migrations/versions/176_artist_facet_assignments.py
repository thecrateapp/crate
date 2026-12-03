from alembic import op

from crate.db.schema_sections.artist_facet_assignments_v176 import (
    create_artist_facet_assignments_v176_schema,
    drop_artist_facet_assignments_v176_schema,
)

revision = "176"
down_revision = "175"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_artist_facet_assignments_v176_schema(op)


def downgrade() -> None:
    drop_artist_facet_assignments_v176_schema(op)
