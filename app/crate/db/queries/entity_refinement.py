"""Bounded reads behind a scene or label refinement (scenes.refine, labels.refine).

The refinement task reads everything here once, in one scope; the model only
ever sees what these functions return. Nothing in this module writes.
"""

from __future__ import annotations

from collections.abc import Collection

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.queries.entities import EntityKind, _entity_table, _read, get_entity
from crate.entities import slugify_entity

MEMBER_LIMIT = 150
CANDIDATE_LIMIT = 200
TAG_LIMIT = 8
VOCABULARY_LIMIT = 200

# Tags and canonical genres of each listed artist, at most TAG_LIMIT of each.
_ARTIST_TAGS = """
    ARRAY(
        SELECT tag.value FROM jsonb_array_elements_text(
            CASE WHEN jsonb_typeof(artist.tags_json) = 'array'
                 THEN artist.tags_json ELSE '[]'::jsonb END
        ) WITH ORDINALITY AS tag(value, position)
        ORDER BY tag.position LIMIT :tag_limit
    ) AS tags,
    ARRAY(
        SELECT genre.name FROM artist_genres assignment
        JOIN genres genre ON genre.id = assignment.genre_id
        WHERE assignment.artist_name = artist.name
        ORDER BY assignment.weight DESC NULLS LAST, genre.name
        LIMIT :tag_limit
    ) AS genres
"""


def _members(current: Session, kind: EntityKind, entity_id: int, limit: int):
    """Every member once, with its stored row (if any) and its derived sources."""
    return (
        current.execute(
            text(f"""
            WITH assignment AS MATERIALIZED (
                SELECT artist_id, source FROM artist_{kind}_assignments
                WHERE {kind}_id = :entity
            ), grouped AS (
                SELECT artist_id,
                       array_agg(DISTINCT source ORDER BY source)
                           FILTER (WHERE source IN ('tag', 'catalog')) AS derived
                FROM assignment GROUP BY artist_id
            ), page AS (
                SELECT grouped.artist_id, grouped.derived,
                       stored.source AS stored_source, stored.evidence, stored.model,
                       artist.name, artist.album_count, count(*) OVER () AS total
                FROM grouped
                JOIN library_artists artist ON artist.id = grouped.artist_id
                LEFT JOIN artist_{kind}s stored
                  ON stored.artist_id = grouped.artist_id AND stored.{kind}_id = :entity
                ORDER BY artist.album_count DESC NULLS LAST, artist.name, artist.id
                LIMIT :limit
            )
            SELECT page.artist_id, page.name, page.album_count, page.stored_source,
                   page.evidence, page.model, page.total,
                   COALESCE(page.derived, ARRAY[]::text[]) AS derived,
                   {_ARTIST_TAGS}
            FROM page AS page
            JOIN library_artists artist ON artist.id = page.artist_id
            ORDER BY page.album_count DESC NULLS LAST, page.name, page.artist_id
        """),
            {"entity": entity_id, "limit": limit, "tag_limit": TAG_LIMIT},
        )
        .mappings()
        .all()
    )


def _candidates(
    current: Session,
    kind: EntityKind,
    entity_id: int,
    genre_slug: str | None,
    limit: int,
):
    """Library artists outside the entity that share raw tags or genres with it.

    The profile is every genre the members carry (tags and canonical genres),
    weighted by how many members carry it, plus the entity's linked raw tags.
    A shared genre counts less the more artists carry it, so `rock` does not
    outrank `trip hop`. Members of any kind (stored or derived) are excluded.
    """
    return (
        current.execute(
            text(f"""
            WITH member AS MATERIALIZED (
                SELECT DISTINCT artist_id FROM artist_{kind}_assignments
                WHERE {kind}_id = :entity
            ), tagged AS MATERIALIZED (
                SELECT artist_id, genre_id FROM artist_raw_tag_assignments_v183
            ), profile AS (
                SELECT genre_id, sum(weight) AS weight FROM (
                    SELECT tagged.genre_id, 1.0 AS weight
                    FROM tagged JOIN member ON member.artist_id = tagged.artist_id
                    UNION ALL
                    SELECT link.genre_id, 3.0 FROM genre_raw_tag_entities link
                    WHERE link.{kind}_id = :entity
                    UNION ALL
                    SELECT genre.id, 3.0 FROM genres genre
                    WHERE genre.slug = CAST(:genre_slug AS text)
                ) weighted GROUP BY genre_id
            ), spread AS (
                SELECT tagged.genre_id, count(*) AS artists
                FROM tagged JOIN profile ON profile.genre_id = tagged.genre_id
                GROUP BY tagged.genre_id
            ), scored AS (
                SELECT tagged.artist_id,
                       sum(profile.weight / ln(2 + spread.artists)) AS score,
                       (array_agg(genre.name ORDER BY profile.weight DESC, genre.name))[1:6]
                           AS shared
                FROM tagged
                JOIN profile ON profile.genre_id = tagged.genre_id
                JOIN spread ON spread.genre_id = tagged.genre_id
                JOIN genres genre ON genre.id = tagged.genre_id
                WHERE NOT EXISTS (
                    SELECT 1 FROM member WHERE member.artist_id = tagged.artist_id
                )
                GROUP BY tagged.artist_id
                ORDER BY score DESC, tagged.artist_id
                LIMIT :limit
            )
            SELECT artist.id AS artist_id, artist.name, artist.album_count,
                   round(CAST(scored.score AS numeric), 3)::float AS score,
                   scored.shared, {_ARTIST_TAGS}
            FROM scored JOIN library_artists artist ON artist.id = scored.artist_id
            ORDER BY scored.score DESC, artist.id
        """),
            {
                "entity": entity_id,
                "genre_slug": genre_slug,
                "limit": limit,
                "tag_limit": TAG_LIMIT,
            },
        )
        .mappings()
        .all()
    )


def _vocabulary(current: Session, kind: EntityKind, entity_id: int, members: list[int]):
    """Scenes (broader candidates) and labels (anchor candidates) for a scene.

    Ranked by how many of the scene's members they share, then by name, so the
    plausible picks survive the cap. The scene itself and its descendants are
    left out: neither can be its broader scene.
    """
    if kind != "scene":
        return {}
    ids = list(members)
    scenes = (
        current.execute(
            text("""
            WITH RECURSIVE below AS (
                SELECT id FROM scenes WHERE id = :entity
                UNION
                SELECT scene.id FROM scenes scene JOIN below ON scene.broader_id = below.id
            ), overlap AS (
                SELECT scene_id, count(DISTINCT artist_id) AS shared
                FROM artist_scene_assignments WHERE artist_id = ANY(:ids)
                GROUP BY scene_id
            )
            SELECT scene.slug, scene.name, scene.kind, scene.place, scene.country
            FROM scenes scene LEFT JOIN overlap ON overlap.scene_id = scene.id
            WHERE scene.id NOT IN (SELECT id FROM below)
            ORDER BY COALESCE(overlap.shared, 0) DESC, lower(scene.name), scene.slug
            LIMIT :limit
        """),
            {"entity": entity_id, "ids": ids, "limit": VOCABULARY_LIMIT},
        )
        .mappings()
        .all()
    )
    labels = (
        current.execute(
            text("""
            SELECT label.slug, label.name, count(DISTINCT assignment.artist_id) AS shared
            FROM artist_label_assignments assignment
            JOIN labels label ON label.id = assignment.label_id
            WHERE assignment.artist_id = ANY(:ids)
            GROUP BY label.id, label.slug, label.name
            ORDER BY shared DESC, lower(label.name), label.slug
            LIMIT :limit
        """),
            {"ids": ids, "limit": VOCABULARY_LIMIT},
        )
        .mappings()
        .all()
    )
    return {
        "scenes": [dict(row) for row in scenes],
        "labels": [dict(row) for row in labels],
    }


def get_entity_refinement_context(
    kind: EntityKind,
    slug: str,
    *,
    member_limit: int = MEMBER_LIMIT,
    candidate_limit: int = CANDIDATE_LIMIT,
    session: Session | None = None,
) -> dict | None:
    """The entity, its members and candidate artists, or None for an unknown slug.

    ``members`` lists each member once (most albums first, at most
    ``member_limit``): ``stored_source`` is its stored row's source (``manual``,
    ``seed``, ``ai``) or None, and ``derived`` names the derived memberships
    (``tag``, ``catalog``) it also has. ``candidates`` are non-members that share
    raw tags or genres with the entity, best first, at most ``candidate_limit``.
    """
    _entity_table(kind)
    with _read(session) as current:
        entity = get_entity(kind, slug, session=current)
        if entity is None:
            return None
        member_rows = _members(current, kind, entity["id"], member_limit)
        members = [
            {key: row[key] for key in row.keys() if key != "total"}
            for row in member_rows
        ]
        candidates = _candidates(
            current,
            kind,
            entity["id"],
            entity.get("genre_slug") if kind == "scene" else None,
            candidate_limit,
        )
        vocabulary = _vocabulary(
            current, kind, entity["id"], [member["artist_id"] for member in members]
        )
    return {
        "entity": entity,
        "members": members,
        "member_total": member_rows[0]["total"] if member_rows else 0,
        "candidates": [dict(row) for row in candidates],
        "vocabulary": vocabulary,
    }


def get_entity_refinement_references(
    kind: EntityKind,
    entity_id: int,
    *,
    genre_slugs: Collection[str] = (),
    scene_slugs: Collection[str] = (),
    label_slugs: Collection[str] = (),
    session: Session | None = None,
) -> dict:
    """What validating a proposal against the current database needs.

    ``genres``, ``scenes`` and ``labels`` are the given slugs that exist (genre
    slugs are taxonomy node slugs, the target of ``scenes.genre_slug``).
    ``below`` holds the scene and every scene under it (a broader scene from
    there would be a cycle); ``taken`` every name and alias slug another entity
    of the kind owns; ``own_aliases`` the entity's own alias slugs.
    """
    table = _entity_table(kind)
    with _read(session) as current:
        genres = set(
            current.execute(
                text("SELECT slug FROM genre_taxonomy_nodes WHERE slug = ANY(:slugs)"),
                {"slugs": sorted(set(genre_slugs))},
            ).scalars()
        )
        scenes = {
            row["slug"]: dict(row)
            for row in current.execute(
                text("SELECT slug, name FROM scenes WHERE slug = ANY(:slugs)"),
                {"slugs": sorted(set(scene_slugs))},
            ).mappings()
        }
        labels = {
            row["slug"]: dict(row)
            for row in current.execute(
                text("SELECT slug, name FROM labels WHERE slug = ANY(:slugs)"),
                {"slugs": sorted(set(label_slugs))},
            ).mappings()
        }
        below: set[str] = set()
        if kind == "scene":
            below = set(
                current.execute(
                    text("""
                    WITH RECURSIVE below AS (
                        SELECT id, slug FROM scenes WHERE id = :entity
                        UNION
                        SELECT scene.id, scene.slug FROM scenes scene
                        JOIN below ON scene.broader_id = below.id
                    )
                    SELECT slug FROM below
                """),
                    {"entity": entity_id},
                ).scalars()
            )
        names = current.execute(
            text(f"""
            SELECT id, slug, name FROM {table}
            UNION ALL
            SELECT {kind}_id, alias_slug, alias_name FROM {kind}_aliases
        """)
        ).all()
        own_aliases = set(
            current.execute(
                text(f"SELECT alias_slug FROM {kind}_aliases WHERE {kind}_id = :id"),
                {"id": entity_id},
            ).scalars()
        )
    taken: set[str] = set()
    for owner, owned_slug, name in names:
        if owner != entity_id:
            taken.update((owned_slug, slugify_entity(name)))
    return {
        "genres": genres,
        "scenes": scenes,
        "labels": labels,
        "below": below,
        "taken": taken,
        "own_aliases": own_aliases,
    }


def latest_entity_refinement_task_id(
    kind: EntityKind, entity_uid: str, *, session: Session | None = None
) -> str | None:
    """The newest completed refinement task for the entity, if any.

    Newest means last requested (`created_at`), not last touched: a later write
    to an older task row must not make its proposal current again.
    """
    with _read(session) as current:
        return current.execute(
            text("""
            SELECT id FROM tasks
            WHERE type = 'refine_entity' AND dedup_key = :key AND status = 'completed'
            ORDER BY created_at DESC, id DESC LIMIT 1
        """),
            {"key": entity_refinement_dedup_key(kind, entity_uid)},
        ).scalar_one_or_none()


def entity_refinement_dedup_key(kind: EntityKind, entity_uid: str) -> str:
    return f"entity-refine:{kind}:{entity_uid}"


__all__ = [
    "CANDIDATE_LIMIT",
    "MEMBER_LIMIT",
    "TAG_LIMIT",
    "VOCABULARY_LIMIT",
    "entity_refinement_dedup_key",
    "get_entity_refinement_context",
    "get_entity_refinement_references",
    "latest_entity_refinement_task_id",
]
