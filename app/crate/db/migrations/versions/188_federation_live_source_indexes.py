"""Index live federated sources for FED4b's hidden-peer checks.

``idx_global_sources_live_node`` answers "does this peer still have a live
source?" (the hidden-peer guard) with an empty-range probe, even for a peer
whose sources are all tombstoned. ``idx_global_sources_live_entity`` serves
the keep predicate's per-entity probe as an index-only scan. Both are partial
on exactly the keep predicate's notion of a live federated source, so they
hold no local rows.
"""

from alembic import op
from sqlalchemy import text

revision = "188"
down_revision = "187"
branch_labels = None
depends_on = None

_LIVE_FEDERATED = (
    "source_kind = 'federated' AND source_deleted_at IS NULL AND NOT source_stale"
)

INDEXES = {
    "idx_global_sources_live_node": (
        f"ON global_catalog_sources (node_uid) WHERE {_LIVE_FEDERATED}"
    ),
    "idx_global_sources_live_entity": (
        "ON global_catalog_sources (entity_type, global_entity_uid) "
        f"INCLUDE (node_uid) WHERE {_LIVE_FEDERATED}"
    ),
}

_HEALTHY = """
    SELECT indisvalid AND indisready
    FROM pg_index
    WHERE indexrelid = to_regclass(:name)
"""


def upgrade() -> None:
    with op.get_context().autocommit_block():
        connection = op.get_bind()
        for name, definition in INDEXES.items():
            # An interrupted CONCURRENTLY build leaves an INVALID index that
            # IF NOT EXISTS would skip; drop it and build again.
            if connection.execute(text(_HEALTHY), {"name": name}).scalar() is False:
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} {definition}")
            if not connection.execute(text(_HEALTHY), {"name": name}).scalar():
                raise RuntimeError(f"{name} is not valid and ready")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
