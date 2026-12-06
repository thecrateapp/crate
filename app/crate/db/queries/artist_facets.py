"""Read effective artist facets from direct approvals and active hybrid tags."""

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import read_scope


def get_artist_facets_by_names(
    artist_names: list[str], *, session: Session | None = None
) -> dict[str, list[dict]]:
    """Return effective facet profiles for many local artists in one query.

    Keys are ``str.lower()`` artist names, matching PostgreSQL ``LOWER()`` (not
    ``casefold()``, which maps e.g. ``ß`` to ``ss``), and one query serves every
    candidate during generation.
    """
    names = list(dict.fromkeys(str(name).strip() for name in artist_names if name))
    if not names:
        return {}

    def _impl(current) -> dict[str, list[dict]]:
        rows = current.execute(
            text("""
                SELECT DISTINCT LOWER(a.name) AS artist_key,
                       f.dimension, f.slug, f.name
                FROM artist_facet_assignments f
                JOIN library_artists a ON a.id = f.artist_id
                WHERE LOWER(a.name) = ANY(:artist_names)
                ORDER BY LOWER(a.name), f.dimension, f.name
            """),
            {"artist_names": [name.lower() for name in names]},
        ).mappings()
        profiles: dict[str, list[dict]] = {}
        for row in rows:
            profiles.setdefault(str(row["artist_key"]), []).append(
                {
                    "dimension": row["dimension"],
                    "slug": row["slug"],
                    "name": row["name"],
                }
            )
        return profiles

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def get_artists_for_facet(
    dimension: str, slug: str, *, session: Session | None = None
) -> list[dict]:
    """Return artists carrying a direct or hybrid assignment for a facet."""

    def _impl(current) -> list[dict]:
        rows = current.execute(
            text("""
                SELECT DISTINCT a.id AS artist_id, a.name AS artist_name
                FROM artist_facet_assignments f
                JOIN library_artists a ON a.id = f.artist_id
                WHERE f.dimension = :dimension
                  AND f.slug = COALESCE((
                      SELECT canonical.slug
                      FROM genre_taxonomy_facet_aliases alias
                      JOIN genre_taxonomy_facet_values canonical
                        ON canonical.id = alias.facet_id
                      WHERE alias.dimension = :dimension
                        AND alias.alias_slug = :slug
                      LIMIT 1
                  ), :slug)
                ORDER BY a.name
            """),
            {"dimension": dimension, "slug": slug},
        ).mappings()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def resolve_artist_facet_slug(
    dimension: str, slug: str, *, session: Session | None = None
) -> str:
    """Resolve an old spelling to its canonical artist facet slug."""

    def _impl(current) -> str:
        value = current.execute(
            text("""
                SELECT canonical.slug
                FROM genre_taxonomy_facet_aliases alias
                JOIN genre_taxonomy_facet_values canonical
                  ON canonical.id = alias.facet_id
                WHERE alias.dimension = :dimension AND alias.alias_slug = :slug
                LIMIT 1
            """),
            {"dimension": dimension, "slug": slug},
        ).scalar_one_or_none()
        return str(value or slug)

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def list_artist_facet_values(*, session: Session | None = None) -> list[dict]:
    """List artist facet values with at least one direct or hybrid assignment."""

    def _impl(current) -> list[dict]:
        rows = current.execute(
            text("""
                SELECT dimension, slug, MIN(name) AS name,
                       COUNT(DISTINCT artist_id) AS artist_count
                FROM artist_facet_assignments
                GROUP BY dimension, slug
                ORDER BY dimension, name
            """)
        ).mappings()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def get_artist_facets(artist_id: int, *, session: Session | None = None) -> list[dict]:
    def _impl(current) -> list[dict]:
        rows = current.execute(
            text("""
                SELECT dimension, slug, name
                FROM artist_facet_assignments
                WHERE artist_id = :artist_id
                ORDER BY dimension, name
            """),
            {"artist_id": artist_id},
        ).mappings()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def get_curated_artist_facets(
    artist_id: int, *, session: Session | None = None
) -> list[dict]:
    """The facets a person approved for an artist (``library_artist_facets``),
    with how each was approved, by dimension then name."""

    def _impl(current) -> list[dict]:
        rows = current.execute(
            text("""
                SELECT dimension, slug, name, confidence, rationale,
                       provenance, provenance_model
                FROM library_artist_facets
                WHERE artist_id = :artist_id
                ORDER BY dimension, name, slug
            """),
            {"artist_id": artist_id},
        ).mappings()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


__all__ = [
    "get_artist_facets",
    "get_artist_facets_by_names",
    "get_artists_for_facet",
    "get_curated_artist_facets",
    "list_artist_facet_values",
    "resolve_artist_facet_slug",
]
