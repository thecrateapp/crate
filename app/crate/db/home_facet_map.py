"""Home "Your map": the genres, scenes and labels a user listens to, as tiles.

Scenes and labels are ranked by how much the user plays their artists; genres keep the
Home mix-seed order, which is already breadth-first by family. The payload carries
only catalog tiles: no per-user numbers leave this module.
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import nullcontext

from sqlalchemy.orm import Session

from crate.db.home_context import plays_by_artist
from crate.db.queries.artist_facets import get_artist_facets_by_names
from crate.db.queries.entities import EntityKind, entity_tiles
from crate.db.queries.genre_tiles import genre_tiles
from crate.db.tx import read_scope

FACET_MAP_PER_KIND = 8
# Interest artists read for scene and label weights (top played first, then followed).
_INTEREST_ARTISTS = 40
_ENTITY_KINDS: tuple[EntityKind, ...] = ("scene", "label")


def build_facet_map(
    context: dict,
    *,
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
        ranked = _rank_entities(context, artists, session=current)
        entities = {
            kind: _resolve_entities(kind, ranked[kind], per_kind, session=current)
            for kind in _ENTITY_KINDS
        }
    return _interleave([genres, entities["scene"], entities["label"]])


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
    resolved = [dict(tiles[slug]) for slug in dict.fromkeys(slugs) if slug in tiles]
    return resolved[:limit]


def _interleave(columns: list[list[dict]]) -> list[dict]:
    items: list[dict] = []
    for rank in range(max((len(column) for column in columns), default=0)):
        items.extend(column[rank] for column in columns if rank < len(column))
    return items


__all__ = ["FACET_MAP_PER_KIND", "build_facet_map"]
