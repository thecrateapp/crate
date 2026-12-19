from alembic import op

from crate.db.schema_sections.ai_action_entity_refine_v191 import (
    create_ai_action_entity_refine_v191_schema,
    drop_ai_action_entity_refine_v191_schema,
)

revision = "191"
down_revision = "190"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_ai_action_entity_refine_v191_schema(op)


def downgrade() -> None:
    drop_ai_action_entity_refine_v191_schema(op)
