from alembic import op

from crate.db.schema_sections.entity_covers_v189 import (
    create_entity_covers_v189_schema,
    drop_entity_covers_v189_schema,
)

revision = "189"
down_revision = "188"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_entity_covers_v189_schema(op)


def downgrade() -> None:
    drop_entity_covers_v189_schema(op)
