from alembic import op

from crate.db.schema_sections.soulseek_discography_v192 import (
    create_soulseek_discography_v192_schema,
    drop_soulseek_discography_v192_schema,
)

revision = "192"
down_revision = "191"
branch_labels = None
depends_on = None


def upgrade() -> None:
    create_soulseek_discography_v192_schema(op)


def downgrade() -> None:
    drop_soulseek_discography_v192_schema(op)
