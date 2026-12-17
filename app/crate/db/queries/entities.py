"""Read scenes and labels from the local library."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import nullcontext
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import read_scope
from crate.entities import slugify_entity
from crate.entity_covers import entity_cover_public_url

EntityKind = Literal["scene", "label"]
_KINDS: tuple[EntityKind, ...] = ("scene", "label")
_PRIORITY = "CASE assignment.source WHEN 'manual' THEN 0 WHEN 'seed' THEN 1 WHEN 'ai' THEN 2 WHEN 'tag' THEN 3 ELSE 4 END"
# Member ordering shared by the members page and the related-entity top artists.
_MEMBER_ORDER = "artist.album_count DESC NULLS LAST, artist.name, artist.id"
_TOP_RELATED_ARTISTS = 4
# Explore tiles: reviewed entities with at least this many artists, at most this many per kind.
EXPLORE_ENTITY_MIN_ARTISTS = 3
EXPLORE_ENTITY_LIMIT = 8
# Relation fields on a detail row and the kind of entity each one points at.
RELATED_ENTITY_FIELDS: dict[EntityKind, dict[str, EntityKind]] = {
    "scene": {"broader": "scene", "narrower": "scene", "anchors": "label"},
    "label": {"anchored_scenes": "scene"},
}


def _entity_table(kind: EntityKind) -> str:
    if kind not in _KINDS:
        raise ValueError(f"Unknown entity kind: {kind}")
    return f"{kind}s"


def _read(session: Session | None):
    return nullcontext(session) if session is not None else read_scope()


def _find(kind: EntityKind) -> str:
    table = _entity_table(kind)
    return f"""
        SELECT entity.* FROM {table} entity
        LEFT JOIN {kind}_aliases alias
          ON alias.{kind}_id = entity.id AND alias.alias_slug = :slug
        WHERE entity.slug = :slug OR lower(entity.name) = lower(:name)
           OR alias.alias_slug IS NOT NULL
        ORDER BY (entity.slug = :slug) DESC, entity.id
        LIMIT 1
    """


def _alias_names(kind: EntityKind) -> str:
    return f"""ARRAY(SELECT alias.alias_name FROM {kind}_aliases alias
                     WHERE alias.{kind}_id = entity.id ORDER BY alias.alias_slug)"""


def _like(q: str | None) -> str | None:
    if q is None or not q.strip():
        return None
    return (
        "%"
        + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        + "%"
    )


def list_entities(
    kind: EntityKind,
    *,
    q: str | None = None,
    scene_kind: str | None = None,
    reviewed: bool | None = None,
    limit: int = 50,
    offset: int = 0,
    session: Session | None = None,
) -> tuple[list[dict], int]:
    table = _entity_table(kind)
    kind_filter = (
        "AND (:scene_kind IS NULL OR entity.kind = :scene_kind)"
        if kind == "scene"
        else ""
    )
    with _read(session) as current:
        row = (
            current.execute(
                text(f"""
                WITH matches AS (
                    SELECT entity.* FROM {table} entity
                    WHERE (CAST(:q AS text) IS NULL OR entity.name ILIKE :q OR EXISTS (
                          SELECT 1 FROM {kind}_aliases alias
                          WHERE alias.{kind}_id = entity.id AND alias.alias_name ILIKE :q
                    ))
                    AND (CAST(:reviewed AS boolean) IS NULL OR entity.reviewed = :reviewed)
                    {kind_filter}
                ), page AS (
                    SELECT * FROM matches
                    ORDER BY lower(name), slug LIMIT :limit OFFSET :offset
                )
                SELECT
                    (SELECT count(*) FROM matches) AS total,
                    COALESCE(jsonb_agg(to_jsonb(entity) || jsonb_build_object(
                        'aliases', {_alias_names(kind)}, 'artist_count', (
                            SELECT count(DISTINCT artist_id) FROM artist_{kind}_assignments a
                            WHERE a.{kind}_id = entity.id
                        )
                    ) ORDER BY lower(entity.name), entity.slug), '[]'::jsonb) AS items
                FROM page entity
            """),
                {
                    "q": _like(q),
                    "scene_kind": scene_kind,
                    "reviewed": reviewed,
                    "limit": limit,
                    "offset": offset,
                },
            )
            .mappings()
            .one()
        )
    return row["items"], row["total"]


def get_entity(
    kind: EntityKind, slug: str, *, session: Session | None = None
) -> dict | None:
    related = (
        """
        , (SELECT jsonb_build_object('slug', parent.slug, 'name', parent.name)
           FROM scenes parent WHERE parent.id = entity.broader_id) AS broader
        , ARRAY(SELECT jsonb_build_object('slug', narrower.slug, 'name', narrower.name)
                FROM scenes narrower WHERE narrower.broader_id = entity.id
                ORDER BY narrower.name, narrower.slug) AS narrower
        , ARRAY(SELECT jsonb_build_object('slug', label.slug, 'name', label.name)
                FROM scene_labels anchor JOIN labels label ON label.id = anchor.label_id
                WHERE anchor.scene_id = entity.id ORDER BY label.name, label.slug) AS anchors
    """
        if kind == "scene"
        else """
        , ARRAY(SELECT jsonb_build_object('slug', scene.slug, 'name', scene.name)
                FROM scene_labels anchor JOIN scenes scene ON scene.id = anchor.scene_id
                WHERE anchor.label_id = entity.id ORDER BY scene.name, scene.slug) AS anchored_scenes
    """
    )
    with _read(session) as current:
        row = (
            current.execute(
                text(f"""
                WITH entity AS ({_find(kind)})
                SELECT entity.*, {_alias_names(kind)} AS aliases,
                       (SELECT count(DISTINCT artist_id) FROM artist_{kind}_assignments assignment
                        WHERE assignment.{kind}_id = entity.id) AS artist_count
                       , ARRAY(
                           SELECT jsonb_build_object('slug', genre.slug, 'name', genre.name)
                           FROM genre_raw_tag_entities link
                           JOIN genres genre ON genre.id = link.genre_id
                           WHERE link.{kind}_id = entity.id
                           ORDER BY lower(genre.name), genre.slug
                       ) AS raw_tags
                       {related}
                FROM entity
            """),
                {"slug": slugify_entity(slug), "name": slug},
            )
            .mappings()
            .one_or_none()
        )
    return dict(row) if row is not None else None


def get_entity_cover_path(
    kind: EntityKind, entity_uid: str, *, session: Session | None = None
) -> str | None:
    table = _entity_table(kind)
    with _read(session) as current:
        return current.execute(
            text(
                f"SELECT cover_path FROM {table} WHERE entity_uid = CAST(:uid AS uuid)"
            ),
            {"uid": entity_uid},
        ).scalar_one_or_none()


def _members_sql(kind: EntityKind, *, artist_filter: str = "") -> str:
    """One page of members of the entity ``_find`` resolves, in member order.

    ``artist_filter`` is an extra SQL condition on ``artist`` (``library_artists``)
    applied before the page is cut, so a filtered page keeps the member order and
    shape. Parameters: ``slug``, ``name``, ``limit``, ``offset`` and whatever the
    filter names.
    """
    role = ", assignment.role" if kind == "label" else ", NULL::text AS role"
    role_order = ", assignment.role NULLS LAST" if kind == "label" else ""
    where = f"WHERE {artist_filter}" if artist_filter else ""
    return f"""
        WITH entity AS ({_find(kind)}), best AS (
            SELECT DISTINCT ON (assignment.artist_id)
                   assignment.artist_id, assignment.source, assignment.model,
                   assignment.evidence {role}
            FROM artist_{kind}_assignments assignment
            JOIN entity ON entity.id = assignment.{kind}_id
            ORDER BY assignment.artist_id, {_PRIORITY}{role_order}
        ), page AS (
            SELECT best.*, artist.name, artist.slug, artist.album_count
            FROM best JOIN library_artists artist ON artist.id = best.artist_id
            {where}
            ORDER BY {_MEMBER_ORDER}
            LIMIT :limit OFFSET :offset
        )
        SELECT page.*, ARRAY(
            SELECT jsonb_build_object('id', album.id, 'slug', album.slug,
                                      'name', album.name, 'year', album.year)
            FROM library_albums album WHERE album.artist = page.name
            ORDER BY album.popularity DESC NULLS LAST, album.year DESC NULLS LAST, album.id
            LIMIT 3
        ) AS top_albums
        FROM page ORDER BY album_count DESC NULLS LAST, name, artist_id
    """


def list_entity_members(
    kind: EntityKind,
    slug: str,
    *,
    limit: int = 50,
    offset: int = 0,
    session: Session | None = None,
) -> list[dict]:
    with _read(session) as current:
        rows = (
            current.execute(
                text(_members_sql(kind)),
                {
                    "slug": slugify_entity(slug),
                    "name": slug,
                    "limit": limit,
                    "offset": offset,
                },
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


def _related_summary_defaults() -> dict:
    return {"artist_count": 0, "cover_path": None, "top_artist_ids": []}


def summarize_related_entities(
    kind: EntityKind, slugs: Sequence[str], *, session: Session | None = None
) -> dict[str, dict]:
    """Artist count, stored cover path and top member ids for each slug, in one query.

    ``artist_{kind}_assignments`` is a view: stored rows UNION ALL a tag-derived branch
    that expands every library artist's ``tags_json`` (and, for labels, a catalog
    branch), so it cannot use an index on ``{kind}_id``. The query therefore reads the
    view once for all wanted entities (the MATERIALIZED ``members`` CTE) instead of once
    or twice per slug.

    ``artist_count`` counts distinct assigned artist ids, as the members page does;
    ``top_artist_ids`` keeps only artists present in ``library_artists``, in member
    order, at most ``_TOP_RELATED_ARTISTS``. Slugs without a row get
    ``{artist_count: 0, cover_path: None, top_artist_ids: []}``.
    """
    table = _entity_table(kind)
    wanted = list(dict.fromkeys(slugs))
    summaries = {slug: _related_summary_defaults() for slug in wanted}
    if not wanted:
        return summaries
    with _read(session) as current:
        rows = (
            current.execute(
                text(f"""
                WITH wanted AS (
                    SELECT entity.id, entity.slug, entity.cover_path
                    FROM {table} entity
                    WHERE entity.slug = ANY(:slugs)
                ), members AS MATERIALIZED (
                    SELECT DISTINCT assignment.{kind}_id AS entity_id, assignment.artist_id
                    FROM artist_{kind}_assignments assignment
                    WHERE assignment.{kind}_id IN (SELECT id FROM wanted)
                ), counts AS (
                    SELECT members.entity_id, count(members.artist_id) AS artist_count
                    FROM members
                    GROUP BY members.entity_id
                ), ranked AS (
                    SELECT members.entity_id, artist.id AS artist_id,
                           row_number() OVER (
                               PARTITION BY members.entity_id ORDER BY {_MEMBER_ORDER}
                           ) AS rank
                    FROM members
                    JOIN library_artists artist ON artist.id = members.artist_id
                ), top AS (
                    SELECT ranked.entity_id,
                           array_agg(ranked.artist_id ORDER BY ranked.rank) AS top_artist_ids
                    FROM ranked
                    WHERE ranked.rank <= :top
                    GROUP BY ranked.entity_id
                )
                SELECT wanted.slug, wanted.cover_path,
                       COALESCE(counts.artist_count, 0) AS artist_count,
                       top.top_artist_ids
                FROM wanted
                LEFT JOIN counts ON counts.entity_id = wanted.id
                LEFT JOIN top ON top.entity_id = wanted.id
            """),
                {"slugs": wanted, "top": _TOP_RELATED_ARTISTS},
            )
            .mappings()
            .all()
        )
    for row in rows:
        summaries[row["slug"]] = {
            "artist_count": row["artist_count"],
            "cover_path": row["cover_path"],
            "top_artist_ids": list(row["top_artist_ids"] or []),
        }
    return summaries


def entity_tiles(
    kind: EntityKind,
    slugs: Sequence[str],
    *,
    reviewed_only: bool = True,
    session: Session | None = None,
) -> dict[str, dict]:
    """Tile payloads for the existing (and, by default, reviewed) entities among ``slugs``.

    Each tile is ``{kind, slug, name, artist_count, cover_url, top_artist_ids}``. Missing
    slugs are omitted. One select for the entity rows and one
    ``summarize_related_entities`` call for every surviving slug.
    """
    table = _entity_table(kind)
    wanted = list(dict.fromkeys(slugs))
    if not wanted:
        return {}
    with _read(session) as current:
        rows = (
            current.execute(
                text(f"""
                SELECT entity.slug, entity.name
                FROM {table} entity
                WHERE entity.slug = ANY(:slugs)
                  AND (NOT :reviewed_only OR entity.reviewed)
            """),
                {"slugs": wanted, "reviewed_only": reviewed_only},
            )
            .mappings()
            .all()
        )
        names = {row["slug"]: row["name"] for row in rows}
        if not names:
            return {}
        summaries = summarize_related_entities(kind, list(names), session=current)
    return {
        slug: {
            "kind": kind,
            "slug": slug,
            "name": name,
            "artist_count": summaries[slug]["artist_count"],
            "cover_url": entity_cover_public_url(kind, slug)
            if summaries[slug]["cover_path"]
            else None,
            "top_artist_ids": list(summaries[slug]["top_artist_ids"]),
        }
        for slug, name in names.items()
    }


def explore_entity_tiles(
    kind: EntityKind,
    *,
    min_artists: int = EXPLORE_ENTITY_MIN_ARTISTS,
    limit: int = EXPLORE_ENTITY_LIMIT,
    session: Session | None = None,
) -> list[dict]:
    """Reviewed entities of ``kind`` for the Explore bundle, biggest first."""
    table = _entity_table(kind)
    with _read(session) as current:
        slugs = list(
            current.execute(
                text(f"SELECT entity.slug FROM {table} entity WHERE entity.reviewed")
            ).scalars()
        )
        tiles = entity_tiles(kind, slugs, session=current)
    ranked = [tile for tile in tiles.values() if tile["artist_count"] >= min_artists]
    ranked.sort(
        key=lambda tile: (-tile["artist_count"], tile["name"].casefold(), tile["slug"])
    )
    return ranked[:limit]


def _related_items(value: object) -> list[dict]:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


def _attach_related_summaries(kind: EntityKind, entity: dict, session: Session) -> None:
    by_kind: dict[EntityKind, list[dict]] = {}
    for field, related_kind in RELATED_ENTITY_FIELDS[kind].items():
        by_kind.setdefault(related_kind, []).extend(_related_items(entity.get(field)))
    for related_kind, items in by_kind.items():
        if not items:
            continue
        summaries = summarize_related_entities(
            related_kind, [item["slug"] for item in items], session=session
        )
        for item in items:
            summary = summaries.get(item["slug"]) or _related_summary_defaults()
            item.update(summary, top_artist_ids=list(summary["top_artist_ids"]))


def get_entity_page(
    kind: EntityKind,
    slug: str,
    *,
    limit: int = 50,
    offset: int = 0,
    with_related: bool = False,
    session: Session | None = None,
) -> dict | None:
    """Entity detail plus a page of members.

    ``with_related`` adds ``artist_count``, ``cover_path`` and ``top_artist_ids`` to every
    related scene or label (one batched lookup per related kind).
    """
    with _read(session) as current:
        entity = get_entity(kind, slug, session=current)
        if entity is not None:
            entity["members"] = list_entity_members(
                kind, entity["slug"], limit=limit, offset=offset, session=current
            )
            if with_related:
                _attach_related_summaries(kind, entity, current)
        return entity


def get_artist_entities(artist_id: int, *, session: Session | None = None) -> dict:
    result = {}
    with _read(session) as current:
        for kind in _KINDS:
            fields = (
                ", entity.kind, entity.place"
                if kind == "scene"
                else ", assignment.role"
            )
            rows = (
                current.execute(
                    text(f"""
                    SELECT DISTINCT ON (entity.slug) entity.slug, entity.name,
                           assignment.source, assignment.model, assignment.evidence {fields}
                    FROM artist_{kind}_assignments assignment
                    JOIN {kind}s entity ON entity.id = assignment.{kind}_id
                    WHERE assignment.artist_id = :artist
                    ORDER BY entity.slug, {_PRIORITY}
                """),
                    {"artist": artist_id},
                )
                .mappings()
                .all()
            )
            result[f"{kind}s"] = [dict(row) for row in rows]
    return result


def get_artist_entity_facts(artist_id: int, *, session: Session | None = None) -> dict:
    with _read(session) as current:
        facts = get_artist_entities(artist_id, session=current)
        rows = current.execute(
            text("""
            SELECT album.name, album.year
            FROM library_albums album JOIN library_artists artist ON artist.name = album.artist
            WHERE artist.id = :id
            ORDER BY album.popularity DESC NULLS LAST, album.year DESC NULLS LAST, album.id
            LIMIT 12
        """),
            {"id": artist_id},
        ).mappings()
        facts["albums"] = [dict(row) for row in rows]
        return facts


def latest_entity_suggestion(
    artist_id: int, *, session: Session | None = None
) -> str | None:
    def _impl(current: Session) -> str | None:
        return current.execute(
            text("""
            SELECT id FROM tasks
            WHERE type = 'infer_entity_artist' AND dedup_key = :key AND status = 'completed'
              AND params_json->>'trigger' IN ('new_artist', 'sweep')
              AND result_json->>'saved' = 'false'
              AND COALESCE(result_json->>'approved', 'false') = 'false'
              AND result_json->>'status' IS DISTINCT FROM 'deferred'
              AND (result_json->'scenes' <> '[]'::jsonb OR result_json->'labels' <> '[]'::jsonb)
            ORDER BY updated_at DESC, id LIMIT 1
        """),
            {"key": f"artist-entities:{artist_id}"},
        ).scalar_one_or_none()

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def search_entities(q: str, *, limit: int = 8, session: Session | None = None) -> dict:
    if not q.strip():
        return {"scenes": [], "labels": []}
    with _read(session) as current:
        return {
            f"{kind}s": list_entities(kind, q=q, limit=limit, session=current)[0]
            for kind in _KINDS
        }


def vocabulary(*, session: Session | None = None) -> dict:
    result = {}
    with _read(session) as current:
        for kind in _KINDS:
            fields = (
                ", entity.kind, entity.place, entity.genre_slug AS genre, entity.first_year, entity.last_year"
                if kind == "scene"
                else ""
            )
            rows = (
                current.execute(
                    text(f"""
                    SELECT entity.slug, entity.name, entity.country,
                           {_alias_names(kind)} AS aliases {fields}
                    FROM {kind}s entity ORDER BY entity.slug
                """)
                )
                .mappings()
                .all()
            )
            result[f"{kind}s"] = [dict(row) for row in rows]
    return result


__all__ = [
    "RELATED_ENTITY_FIELDS",
    "EntityKind",
    "get_artist_entities",
    "get_artist_entity_facts",
    "get_entity",
    "get_entity_cover_path",
    "get_entity_page",
    "latest_entity_suggestion",
    "list_entities",
    "list_entity_members",
    "search_entities",
    "summarize_related_entities",
    "vocabulary",
]
