"""Home "Your map": the genres, scenes and labels a user listens to, as tiles.

Scenes and labels rank by the user's 90-day plays in the ``user_scene_stats`` /
``user_label_stats`` rollups. A user with no rollup rows for a kind (rollups can be
pending backfill) keeps the phase 2 weighting for that kind: the plays of the
entity's artists among the user's interest artists. Genres keep the Home mix-seed
order, which is already breadth-first by family. Scenes heard from the rollups are
followed by "near what you hear" scenes when they leave room.

The payload carries only catalog tiles plus ``reason`` ("heard" or "near"): no
per-user numbers leave this module.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from contextlib import nullcontext

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.home_context import plays_by_artist
from crate.db.queries.artist_facets import get_artist_facets_by_names
from crate.db.queries.entities import EntityKind, entity_tiles
from crate.db.queries.genre_tiles import genre_tiles
from crate.db.queries.near_scenes import near_scenes
from crate.db.tx import read_scope

log = logging.getLogger(__name__)

FACET_MAP_PER_KIND = 8
# Interest artists read for scene and label weights (top played first, then followed).
_INTEREST_ARTISTS = 40
_ENTITY_KINDS: tuple[EntityKind, ...] = ("scene", "label")
_ROLLUP_WINDOW = "90d"
# Reviewed rollup rows read per kind. The read skips unreviewed entities before the
# limit, so they can never crowd reviewed ones out; the trim to ``per_kind`` happens
# after ``entity_tiles`` resolves the tiles.
_ROLLUP_CANDIDATES = 200


def build_facet_map(
    context: dict,
    *,
    user_id: int,
    per_kind: int = FACET_MAP_PER_KIND,
    session: Session | None = None,
) -> list[dict]:
    """Up to ``per_kind`` genre, scene and label tiles, interleaved by rank."""
    interest = [name for name in context.get("interest_artists_lower") or [] if name]
    artists = interest[:_INTEREST_ARTISTS]
    seeds = context.get("mix_seed_genres") or []
    genre_slugs = [str(seed["slug"]) for seed in seeds if seed.get("slug")]
    if not artists and not genre_slugs:
        return []

    scope = nullcontext(session) if session is not None else read_scope()
    with scope as current:
        genres = _first_resolved(
            genre_slugs, genre_tiles(genre_slugs, session=current), per_kind
        )
        heard = {
            kind: read_heard_entities(
                kind, user_id, limit=_ROLLUP_CANDIDATES, session=current
            )
            for kind in _ENTITY_KINDS
        }
        ranked = {kind: [row["slug"] for row in heard[kind]] for kind in _ENTITY_KINDS}
        if not all(ranked.values()):
            fallback = _rank_entities(context, artists, session=current)
            ranked = {kind: ranked[kind] or fallback[kind] for kind in _ENTITY_KINDS}
        entities = {
            kind: _resolve_entities(kind, ranked[kind], per_kind, session=current)
            for kind in _ENTITY_KINDS
        }
        # Near scenes need rollup ids: a phase 2 ranking adds none.
        entities["scene"] += _near_tiles(
            [row["id"] for row in heard["scene"]],
            per_kind - len(entities["scene"]),
            user_id=user_id,
            session=current,
        )
    return _interleave([genres, entities["scene"], entities["label"]])


def read_heard_entities(
    kind: str, user_id: int, *, limit: int, session: Session
) -> list[dict]:
    """``{id, slug}`` of the user's 90-day rollup rows for reviewed ``kind`` entities,
    most played first.

    Unreviewed entities are skipped before the limit; deleted ones are gone with
    their rollup rows (FK cascade). Rows whose latest play is older than the window
    are skipped too. A kind whose rows are all unreviewed or expired reads as
    empty, so it falls back to the phase 2 weighting.
    """
    if kind not in _ENTITY_KINDS:
        raise ValueError(f"Unknown entity kind: {kind}")
    rows = session.execute(
        text(f"""
            SELECT entity.id, entity.slug
            FROM user_{kind}_stats stats
            JOIN {kind}s entity ON entity.id = stats.{kind}_id
            WHERE stats.user_id = :user_id AND stats.stat_window = :window
              AND entity.reviewed
              -- The 90d rows only change when the user plays: a row whose latest
              -- play left the window is frozen history, not a heard facet.
              AND (stats.last_played_at IS NULL
                   OR stats.last_played_at >= NOW() - INTERVAL '90 days')
            ORDER BY stats.play_count DESC, stats.last_played_at DESC NULLS LAST,
                     entity.slug
            LIMIT :limit
        """),
        {"user_id": user_id, "window": _ROLLUP_WINDOW, "limit": limit},
    ).mappings()
    return [{"id": int(row["id"]), "slug": str(row["slug"])} for row in rows]


def _near_tiles(
    heard_scene_ids: list[int], room: int, *, user_id: int, session: Session
) -> list[dict]:
    """Near scene tiles for the ``room`` scene slots the heard scenes left.

    Home stays useful without them, so a failure only drops the near tiles.
    """
    if not heard_scene_ids or room <= 0:
        return []
    try:
        near = near_scenes(heard_scene_ids, limit=room, session=session)
        slugs = [row["slug"] for row in near]
        tiles = entity_tiles("scene", slugs, reviewed_only=True, session=session)
    except Exception:
        log.warning(
            "Home near scenes failed for user %s; keeping the heard scenes",
            user_id,
            exc_info=True,
        )
        return []
    return [{**tile, "reason": "near"} for tile in _first_resolved(slugs, tiles, room)]


def _rank_entities(
    context: dict, artists: list[str], *, session: Session
) -> dict[str, list[str]]:
    """Scene and label slugs, heaviest first.

    The weight of a ``(dimension, slug)`` is the sum over its artists of
    ``max(plays, 1)``, so a followed artist the user has not played still counts once.
    """
    ranked: dict[str, list[str]] = {kind: [] for kind in _ENTITY_KINDS}
    if not artists:
        return ranked
    plays = plays_by_artist(context)
    profiles = get_artist_facets_by_names(artists, session=session)
    weights: dict[tuple[str, str], int] = {}
    names: dict[tuple[str, str], str] = {}
    for artist in artists:
        seen: set[tuple[str, str]] = set()
        for facet in profiles.get(artist, []):
            key = (str(facet["dimension"]), str(facet["slug"]))
            if key[0] not in ranked or key in seen:
                continue
            seen.add(key)
            weights[key] = weights.get(key, 0) + max(plays.get(artist, 0), 1)
            names.setdefault(key, str(facet.get("name") or key[1]))
    for key in sorted(
        weights, key=lambda key: (-weights[key], names[key].casefold(), key[1])
    ):
        ranked[key[0]].append(key[1])
    return ranked


def _resolve_entities(
    kind: EntityKind, ranked: list[str], per_kind: int, *, session: Session
) -> list[dict]:
    """The first ``per_kind`` reviewed tiles in rank order.

    Every ranked slug is looked up in one read: unreviewed entities, and catalog labels
    with no entity row, can fill any number of top ranks above the reviewed ones.
    """
    if not ranked:
        return []
    # TEST_GAP: EXPLAIN ANALYZE of entity_tiles on production-shaped data is pending;
    # pg_db tests only prove correctness on a tiny library.
    tiles = entity_tiles(kind, ranked, reviewed_only=True, session=session)
    return _first_resolved(ranked, tiles, per_kind)


def _first_resolved(
    slugs: Iterable[str], tiles: dict[str, dict], limit: int
) -> list[dict]:
    resolved = [
        {**tiles[slug], "reason": "heard"}
        for slug in dict.fromkeys(slugs)
        if slug in tiles
    ]
    return resolved[:limit]


def _interleave(columns: list[list[dict]]) -> list[dict]:
    items: list[dict] = []
    for rank in range(max((len(column) for column in columns), default=0)):
        items.extend(column[rank] for column in columns if rank < len(column))
    return items


__all__ = ["FACET_MAP_PER_KIND", "build_facet_map", "read_heard_entities"]
