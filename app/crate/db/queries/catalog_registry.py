"""Read the mirror of the catalog's featured labels and scenes, and how Crate
uses each value. Never writes."""

from __future__ import annotations

import json
from collections.abc import Sequence

from sqlalchemy import text

from crate.db.queries.entities import EntityKind, get_entity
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
    - `curated`: direct entity members, by provenance;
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
    label_catalog = (
        """
        UNION ALL
        SELECT target.slug,
               CASE catalog.active WHEN true THEN 'catalog_active' ELSE 'catalog_inactive' END,
               COUNT(DISTINCT catalog.artist_id)
        FROM library_artist_catalog_facets catalog
        LEFT JOIN entity_label_mbids identity
          ON identity.musicbrainz_mbid = lower(btrim(catalog.label_mbid))
        LEFT JOIN label_aliases fallback_alias ON fallback_alias.alias_slug = catalog.slug
        JOIN targets target ON
            identity.label_id = target.entity_id OR (
                identity.label_id IS NULL AND (
                    catalog.slug IN (target.slug, target.canonical_slug)
                    OR fallback_alias.label_id = target.entity_id
                )
            )
        WHERE catalog.dimension = 'label'
        GROUP BY 1, 2
    """
        if dimension == "label"
        else ""
    )
    rows = session.execute(
        text(f"""
            WITH targets AS (
                SELECT wanted.slug, entity.slug AS canonical_slug, entity.id AS entity_id
                FROM unnest(CAST(:slugs AS text[])) AS wanted(slug)
                LEFT JOIN {dimension}_aliases alias ON alias.alias_slug = wanted.slug
                LEFT JOIN {dimension}s entity
                  ON entity.slug = wanted.slug OR entity.id = alias.{dimension}_id
            )
            SELECT target.slug,
                   CASE assignment.source WHEN 'ai' THEN 'ai_inference' ELSE assignment.source END,
                   COUNT(DISTINCT assignment.artist_id)
            FROM targets target
            JOIN artist_{dimension}_assignments assignment
              ON assignment.{dimension}_id = target.entity_id
            WHERE assignment.source <> 'catalog'
            GROUP BY 1, 2
            {label_catalog}
        """),
        {"slugs": list(usage)},
    )
    for slug, source, artists in rows:
        if source in ("catalog_active", "catalog_inactive"):
            usage[slug][source] = int(artists)
        elif source == "tag":
            usage[slug]["hybrid_tag"] = int(artists)
        else:
            usage[slug]["curated"][source] = int(artists)

    return usage


def hybrid_tags_for(
    dimension: EntityKind, slug: str, *, limit: int = 20, session=None
) -> list[dict]:
    """The hybrid raw tags linked to the local entity."""
    if session is None:
        with read_scope() as current:
            return hybrid_tags_for(dimension, slug, limit=limit, session=current)
    entity = get_entity(dimension, slug, session=session)
    if entity is None:
        return []
    rows = session.execute(
        text(f"""
            SELECT raw.slug, raw.name
            FROM genre_raw_tag_entities link
            JOIN genres raw ON raw.id = link.genre_id
            JOIN genre_taxonomy_raw_tag_classifications classification
              ON classification.genre_id = raw.id
            WHERE classification.classification = 'hybrid'
              AND link.{dimension}_id = :id
            ORDER BY raw.slug
            LIMIT :limit
        """),
        {"id": entity["id"], "limit": limit},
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
