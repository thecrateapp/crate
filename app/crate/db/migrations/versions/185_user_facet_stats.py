from alembic import op

from crate.db.schema_sections.activity_v185 import (
    create_user_facet_stats_v185_schema,
    drop_user_facet_stats_v185_schema,
)

revision = "185"
down_revision = "184"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_user_facet_stats_v185_schema(op)


def downgrade() -> None:
    drop_user_facet_stats_v185_schema(op)
