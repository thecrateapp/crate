from alembic import op

from crate.db.schema_sections.artist_facet_provenance_v177 import (
    create_artist_facet_provenance_v177_schema,
    drop_artist_facet_provenance_v177_schema,
)

revision = "177"
down_revision = "176"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_artist_facet_provenance_v177_schema(op)


def downgrade() -> None:
    drop_artist_facet_provenance_v177_schema(op)
