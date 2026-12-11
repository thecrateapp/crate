from alembic import op
from crate.db.schema_sections.entities_v183 import (
    create_entities_v183_schema,
    drop_entities_v183_schema,
)

revision = "183"
down_revision = "182"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_entities_v183_schema(op)


def downgrade() -> None:
    drop_entities_v183_schema(op)
