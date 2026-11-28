"""Repoint local catalog sources at re-created library rows.

The source upsert kept ``local_id`` on conflict, so a library row re-created
with a new id and the same entity UID left its source pointing at a deleted
row. Tracks on such albums whose artist is a guest could then never find their
canonical artist and were retried forever (Sentry CRATE-WORKERS-M).

This moves every local source onto the current id of its entity UID, skipping
an id another source already holds, and makes the stuck track sources due so
the next incremental reconcile completes them.
"""

from alembic import op

revision = "171"
down_revision = "170"
branch_labels = None
depends_on = None

_LIBRARY_TABLES = (
    ("artist", "library_artists"),
    ("album", "library_albums"),
    ("track", "library_tracks"),
)


def upgrade() -> None:
    for entity_type, table in _LIBRARY_TABLES:
        op.execute(
            f"""
            UPDATE global_catalog_sources source
            SET local_id = library.id, updated_at = NOW()
            FROM {table} library
            WHERE source.source_kind = 'local'
              AND source.entity_type = '{entity_type}'
              AND source.local_entity_uid = library.entity_uid
              AND source.local_id IS DISTINCT FROM library.id
              AND NOT EXISTS (
                  SELECT 1
                  FROM global_catalog_sources other
                  WHERE other.source_kind = 'local'
                    AND other.entity_type = '{entity_type}'
                    AND other.local_id = library.id
              )
            """
        )
    op.execute(
        """
        UPDATE global_catalog_dirty_sources
        SET next_attempt_at = NOW()
        WHERE completed_at IS NULL
          AND last_error LIKE '%waiting for its canonical artist%'
        """
    )


def downgrade() -> None:
    # Data repair only: the previous ids pointed at deleted rows.
    pass
