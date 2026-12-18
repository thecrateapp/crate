from alembic import op

from crate.db.schema_sections.activity_v190 import (
    create_user_facet_stats_v190_schema,
    drop_user_facet_stats_v190_schema,
)

revision = "190"
down_revision = "189"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_user_facet_stats_v190_schema(op)


def downgrade() -> None:
    drop_user_facet_stats_v190_schema(op)
