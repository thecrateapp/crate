"""Add fixed NVIDIA NIM and Kimi Code OpenAI-compatible connections."""

from alembic import op

from crate.db.schema_sections.ai_provider_templates_v173 import (
    create_ai_provider_templates_v173_schema,
    drop_ai_provider_templates_v173_schema,
)

revision = "173"
down_revision = "172"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_ai_provider_templates_v173_schema(op)


def downgrade() -> None:
    drop_ai_provider_templates_v173_schema(op)
