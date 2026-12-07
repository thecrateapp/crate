"""Read the catalog facet suppressions and the batches that recorded them."""

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import read_scope

_COLUMNS = """
    suppression.dimension, suppression.slug, suppression.mode,
    suppression.min_confidence, suppression.reason, suppression.created_by,
    suppression.created_at, suppression.batch_id,
    (
        SELECT COUNT(*) FROM library_artist_catalog_facets facet
        WHERE facet.dimension = suppression.dimension
          AND facet.slug = suppression.slug
    ) AS affected_artists
"""


def suppressions(*, session: Session | None = None) -> list[dict]:
    """Every suppression, newest first, with how many artists carry the value."""

    def _impl(current: Session) -> list[dict]:
        rows = current.execute(
            text(f"""
                SELECT {_COLUMNS}
                FROM catalog_facet_suppressions suppression
                ORDER BY suppression.created_at DESC, suppression.dimension,
                         suppression.slug
            """)
        ).mappings()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def suppression_for(
    dimension: str, slug: str, *, session: Session | None = None
) -> dict | None:
    """The suppression of one value, or ``None``."""

    def _impl(current: Session) -> dict | None:
        row = (
            current.execute(
                text(f"""
                    SELECT {_COLUMNS}
                    FROM catalog_facet_suppressions suppression
                    WHERE suppression.dimension = :dimension
                      AND suppression.slug = :slug
                """),
                {"dimension": dimension, "slug": slug},
            )
            .mappings()
            .first()
        )
        return dict(row) if row is not None else None

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def suppression_history(
    dimension: str,
    slug: str,
    *,
    limit: int = 20,
    session: Session | None = None,
) -> list[dict]:
    """The policy batches that changed this value's suppression, newest first."""

    def _impl(current: Session) -> list[dict]:
        rows = current.execute(
            text("""
                SELECT id, created_at, applied_at, summary
                FROM catalog_facet_batches
                WHERE kind = 'policy'
                  AND summary -> 'suppression' ->> 'dimension' = :dimension
                  AND summary -> 'suppression' ->> 'slug' = :slug
                ORDER BY id DESC
                LIMIT :limit
            """),
            {"dimension": dimension, "slug": slug, "limit": limit},
        ).mappings()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


__all__ = ["suppression_for", "suppression_history", "suppressions"]
