from alembic import op

from crate.db.schema_sections.entity_covers_v184 import (
    create_entity_covers_v184_schema,
    drop_entity_covers_v184_schema,
)

revision = "184"
down_revision = "183"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_entity_covers_v184_schema(op)


def downgrade() -> None:
    drop_entity_covers_v184_schema(op)
