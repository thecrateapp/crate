"""Read the mirror of the catalog's featured labels and scenes, and how Crate
uses each value. Never writes."""

from __future__ import annotations

import json
from collections.abc import Sequence

from sqlalchemy import text

from crate.db.queries.genre_facet_inventory import _ARTIST_RAW_TAGS, _SOURCES
from crate.db.repositories.catalog_registry import LAST_SYNC_KEY
from crate.db.tx import read_scope

_KINDS = frozenset({"label", "scene"})
_STATES = frozenset({"published", "candidate"})
_MARKS = frozenset({"reviewed", "draft", "fixed", "fixed_unreviewed", "tag_only"})
_COLUMNS = (
    "kind, entry_key, catalog_version, state, slug, name, mark, record, evidence, "
    "synced_at"
)


def last_sync(*, session=None) -> dict | None:
    """The state `record_sync` stored, or None when no sync ever ran."""
    if session is None:
        with read_scope() as current:
            return last_sync(session=current)
    raw = session.execute(
        text("SELECT value FROM settings WHERE key = :key"), {"key": LAST_SYNC_KEY}
    ).scalar()
    try:
        value = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def current_version(*, session=None) -> str | None:
    """The catalog version of the last `ok` sync: what the tabs show."""
    state = last_sync(session=session)
    version = state.get("catalog_version") if state else None
    return version if isinstance(version, str) and version else None


def _check(kind: str) -> None:
    if kind not in _KINDS:
        raise ValueError(f"Unknown registry kind: {kind}")


def entries(
    kind: str,
    *,
    catalog_version: str,
    q: str = "",
    state: str | None = None,
    mark: str | None = None,
    limit: int,
    offset: int,
    session=None,
) -> dict:
    """A page of the mirror: `{"items": [...], "total": n}`."""
    _check(kind)
    if state is not None and state not in _STATES:
        raise ValueError(f"Unknown registry state: {state}")
    if mark is not None and mark not in _MARKS:
        raise ValueError(f"Unknown registry mark: {mark}")
    if session is None:
        with read_scope() as current:
            return entries(
                kind,
                catalog_version=catalog_version,
                q=q,
                state=state,
                mark=mark,
                limit=limit,
                offset=offset,
                session=current,
            )
    rows = session.execute(
        text(f"""
            SELECT {_COLUMNS}, COUNT(*) OVER()::INTEGER AS total_count
            FROM catalog_registry_entries
            WHERE kind = :kind AND catalog_version = :version
              AND (CAST(:state AS text) IS NULL OR state = :state)
              AND (CAST(:mark AS text) IS NULL OR mark = :mark)
              AND (:query = '' OR strpos(lower(name), :query) > 0
                   OR strpos(entry_key, :query) > 0
                   OR strpos(lower(record::text), :query) > 0)
            ORDER BY lower(name), entry_key
            LIMIT :limit OFFSET :offset
        """),
        {
            "kind": kind,
            "version": catalog_version,
            "state": state,
            "mark": mark,
            "query": q.casefold().strip(),
            "limit": limit,
            "offset": offset,
        },
    ).mappings()
    items = [dict(row) for row in rows]
    total = (
        items[0]["total_count"]
        if items
        else _count(session, kind, catalog_version, q, state, mark)
    )
    for item in items:
        item.pop("total_count", None)
    return {"items": items, "total": total}


def _count(session, kind, version, q, state, mark) -> int:
    """The total when the requested page is past the end (no row to read it from)."""
    return int(
        session.execute(
            text("""
                SELECT COUNT(*) FROM catalog_registry_entries
                WHERE kind = :kind AND catalog_version = :version
                  AND (CAST(:state AS text) IS NULL OR state = :state)
                  AND (CAST(:mark AS text) IS NULL OR mark = :mark)
                  AND (:query = '' OR strpos(lower(name), :query) > 0
                       OR strpos(entry_key, :query) > 0
                       OR strpos(lower(record::text), :query) > 0)
            """),
            {
                "kind": kind,
                "version": version,
                "state": state,
                "mark": mark,
                "query": q.casefold().strip(),
            },
        ).scalar()
        or 0
    )


def entry(
    kind: str, entry_key: str, *, catalog_version: str, session=None
) -> dict | None:
    _check(kind)
    if session is None:
        with read_scope() as current:
            return entry(
                kind, entry_key, catalog_version=catalog_version, session=current
            )
    row = (
        session.execute(
            text(f"""
                SELECT {_COLUMNS} FROM catalog_registry_entries
                WHERE kind = :kind AND entry_key = :key AND catalog_version = :version
            """),
            {"kind": kind, "key": entry_key, "version": catalog_version},
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def crate_usage(
    dimension: str, slugs: Sequence[str], *, session=None
) -> dict[str, dict]:
    """How Crate uses each slug of `dimension`, one path at a time:

    - `catalog_active` / `catalog_inactive`: artists with a catalog row, counted
      under the canonical spelling (a merged alias resolves to its value);
    - `curated`: artists with an approved facet, by provenance;
    - `hybrid_tag`: artists reaching the value through a Hybrid Tag.
    """
    if dimension not in {"scene", "label"}:
        raise ValueError(f"Not a registry dimension: {dimension}")
    if session is None:
        with read_scope() as current:
            return crate_usage(dimension, slugs, session=current)
    usage = {
        slug: {
            "catalog_active": 0,
            "catalog_inactive": 0,
            "curated": {},
            "hybrid_tag": 0,
        }
        for slug in slugs
    }
    if not usage:
        return usage
    wanted = list(usage)
    catalog = session.execute(
        text("""
            SELECT COALESCE(canonical.slug, catalog.slug) AS slug, catalog.active,
                   COUNT(DISTINCT catalog.artist_id) AS artists
            FROM library_artist_catalog_facets catalog
            LEFT JOIN genre_taxonomy_facet_aliases alias
              ON alias.dimension = catalog.dimension AND alias.alias_slug = catalog.slug
            LEFT JOIN genre_taxonomy_facet_values canonical
              ON canonical.id = alias.facet_id
            WHERE catalog.dimension = :dimension
              AND COALESCE(canonical.slug, catalog.slug) = ANY(:slugs)
            GROUP BY 1, 2
        """),
        {"dimension": dimension, "slugs": wanted},
    ).all()
    for slug, active, artists in catalog:
        usage[slug]["catalog_active" if active else "catalog_inactive"] = int(artists)
    curated = session.execute(
        text("""
            SELECT COALESCE(canonical.slug, facet.slug) AS slug, facet.provenance,
                   COUNT(DISTINCT facet.artist_id) AS artists
            FROM library_artist_facets facet
            LEFT JOIN genre_taxonomy_facet_aliases alias
              ON alias.dimension = facet.dimension AND alias.alias_slug = facet.slug
            LEFT JOIN genre_taxonomy_facet_values canonical
              ON canonical.id = alias.facet_id
            WHERE facet.dimension = :dimension
              AND COALESCE(canonical.slug, facet.slug) = ANY(:slugs)
            GROUP BY 1, 2
        """),
        {"dimension": dimension, "slugs": wanted},
    ).all()
    for slug, provenance, artists in curated:
        usage[slug]["curated"][provenance] = int(artists)
    hybrid = session.execute(
        text(f"""
            WITH artist_raw_tags AS ({_ARTIST_RAW_TAGS}), sources AS ({_SOURCES})
            SELECT source.facet_slug, COUNT(DISTINCT source.id)
            FROM sources source
            WHERE source.kind = 'artist' AND source.dimension = :dimension
              AND source.provenance = 'hybrid_tag'
              AND source.facet_slug = ANY(:slugs)
            GROUP BY source.facet_slug
        """),
        {"dimension": dimension, "slugs": wanted},
    ).all()
    for slug, artists in hybrid:
        usage[slug]["hybrid_tag"] = int(artists)
    return usage


def hybrid_tags_for(
    dimension: str, slug: str, *, limit: int = 20, session=None
) -> list[dict]:
    """The raw tags classified `hybrid` that carry this facet value, so the UI
    can link to their rows in Tags."""
    if session is None:
        with read_scope() as current:
            return hybrid_tags_for(dimension, slug, limit=limit, session=current)
    rows = session.execute(
        text("""
            SELECT DISTINCT raw.slug, raw.name
            FROM genre_taxonomy_raw_tag_classifications classification
            JOIN genres raw ON raw.id = classification.genre_id
            JOIN genre_taxonomy_raw_tag_facets assignment
              ON assignment.genre_id = raw.id
            JOIN genre_taxonomy_facet_values facet ON facet.id = assignment.facet_id
            WHERE classification.classification = 'hybrid'
              AND facet.dimension = :dimension AND facet.slug = :slug
            ORDER BY raw.slug
            LIMIT :limit
        """),
        {"dimension": dimension, "slug": slug, "limit": limit},
    ).mappings()
    return [dict(row) for row in rows]


__all__ = [
    "crate_usage",
    "current_version",
    "entries",
    "entry",
    "hybrid_tags_for",
    "last_sync",
]
