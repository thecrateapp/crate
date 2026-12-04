from alembic import op

from crate.db.schema_sections.ai_action_artist_facets_v174 import (
    create_ai_action_artist_facets_v174_schema,
    drop_ai_action_artist_facets_v174_schema,
)

revision = "174"
down_revision = "173"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_ai_action_artist_facets_v174_schema(op)


def downgrade() -> None:
    drop_ai_action_artist_facets_v174_schema(op)
