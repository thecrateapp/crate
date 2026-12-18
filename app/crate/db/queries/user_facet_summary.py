"""Per-user listening on a genre, scene or label page.

Scenes and labels read the ``user_scene_stats`` / ``user_label_stats`` rollups.
Genres have no rollup (``user_genre_stats`` is keyed by raw tag strings), so
their members, the genre page's artist room, are joined by exact name to the
user's ``user_artist_stats`` per request, with one ``ANY(:names)`` read.

The line shows the 90-day window (plays and heard artists); "new" means never
heard, from the all-time window. Rollups can lag behind live membership: a
stored membership edit marks the affected listeners stale and the backfill
sweep rebuilds them within a few sweeps, and tag- or catalog-derived changes
wait for the user's next refresh. Heard counts are therefore clamped to the
live member total and ``heard_artists + new_artists`` never exceeds it.
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.queries.catalog_local_browse import _raw_genre_slug_for_canonical
from crate.db.queries.entities import (
    EntityKind,
    _find,
    _members_sql,
    summarize_related_entities,
)
from crate.db.queries.genres_library_detail import (
    MIN_ARTIST_ROOM_MEMBERSHIP_SCORE,
    _genre_artists_sql,
)
from crate.db.tx import read_scope
from crate.entities import slugify_entity

FacetKind = Literal["genre", "scene", "label"]
FacetFilter = Literal["heard", "new"]
FACET_KINDS: tuple[FacetKind, ...] = ("genre", "scene", "label")
SUMMARY_WINDOW = "90d"
_ALL_TIME = "all_time"
# The 90d rows are rebuilt only when the user plays (or on a timezone change or
# a backfill), so a user who stopped keeps a frozen "last 90 days". A row whose
# latest play is older than the window has nothing left in it: read it as empty.
# Only the rolling window expires, and only on a known old last play (a NULL
# one is kept, like Home's reader); all time is kept. Needs a ``:recent`` param.
_STILL_CURRENT_SQL = (
    "(stat_window <> :recent OR last_played_at IS NULL "
    "OR last_played_at >= NOW() - INTERVAL '90 days')"
)
_HEARD_SQL = """EXISTS (
    SELECT 1 FROM user_artist_stats heard
    WHERE heard.user_id = :user_id AND heard.stat_window = 'all_time'
      AND heard.artist_name = artist.name
)"""


def _read(session: Session | None):
    return nullcontext(session) if session is not None else read_scope()


def _check(kind: str, artist_filter: str | None = None) -> None:
    if kind not in FACET_KINDS:
        raise ValueError(f"Unknown facet kind: {kind}")
    if artist_filter is not None and artist_filter not in ("heard", "new"):
        raise ValueError(f"Unknown artist filter: {artist_filter}")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _summary(
    kind: FacetKind,
    slug: str,
    *,
    plays: int,
    heard_recent: int,
    heard_all_time: int,
    total: int,
    last_played_at: datetime | None,
) -> dict:
    heard_ever = min(heard_all_time, total)
    return {
        "kind": kind,
        "slug": slug,
        "window": SUMMARY_WINDOW,
        "plays": int(plays),
        "heard_artists": min(heard_recent, heard_ever),
        "total_artists": int(total),
        "new_artists": max(0, total - heard_ever),
        "last_played_at": _iso(last_played_at),
    }


# ── scenes and labels ──────────────────────────────────────────────


def _find_entity(session: Session, kind: EntityKind, slug: str) -> dict | None:
    """The entity row the entity routes open for ``slug`` (alias to canonical)."""
    row = (
        session.execute(
            text(f"SELECT found.id, found.slug FROM ({_find(kind)}) found"),
            {"slug": slugify_entity(slug), "name": slug},
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def _entity_summary(
    session: Session, user_id: int, kind: EntityKind, slug: str
) -> dict | None:
    entity = _find_entity(session, kind, slug)
    if entity is None:
        return None
    rows = (
        session.execute(
            text(f"""
                SELECT stat_window, play_count, artist_count, last_played_at
                FROM user_{kind}_stats
                WHERE user_id = :user_id AND {kind}_id = :entity_id
                  AND stat_window = ANY(:windows)
                  AND {_STILL_CURRENT_SQL}
            """),
            {
                "user_id": user_id,
                "entity_id": entity["id"],
                "windows": [SUMMARY_WINDOW, _ALL_TIME],
                "recent": SUMMARY_WINDOW,
            },
        )
        .mappings()
        .all()
    )
    by_window = {row["stat_window"]: row for row in rows}
    recent = by_window.get(SUMMARY_WINDOW) or {}
    all_time = by_window.get(_ALL_TIME) or {}
    total = summarize_related_entities(kind, [entity["slug"]], session=session)[
        entity["slug"]
    ]["artist_count"]
    return _summary(
        kind,
        entity["slug"],
        plays=recent.get("play_count") or 0,
        heard_recent=recent.get("artist_count") or 0,
        heard_all_time=all_time.get("artist_count") or 0,
        total=int(total),
        last_played_at=recent.get("last_played_at"),
    )


def _entity_artists(
    session: Session,
    user_id: int,
    kind: EntityKind,
    slug: str,
    artist_filter: FacetFilter,
    limit: int,
) -> list[dict] | None:
    entity = _find_entity(session, kind, slug)
    if entity is None:
        return None
    condition = _HEARD_SQL if artist_filter == "heard" else f"NOT {_HEARD_SQL}"
    rows = (
        session.execute(
            text(_members_sql(kind, artist_filter=condition)),
            {
                "slug": entity["slug"],
                "name": entity["slug"],
                "user_id": user_id,
                "limit": limit,
                "offset": 0,
            },
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


# ── genres ─────────────────────────────────────────────────────────


def _find_genre(session: Session, slug: str) -> dict | None:
    """The raw genre the Listen genre page opens for ``slug``.

    Same order as ``get_local_catalog_genre_detail``: an exact raw genre slug
    first, then the strongest raw genre aliased to a canonical taxonomy slug.
    """
    query = text("SELECT id, slug FROM genres WHERE slug = :slug")
    row = session.execute(query, {"slug": slug}).mappings().first()
    if row is None:
        raw_slug = _raw_genre_slug_for_canonical(slug, session=session)
        if raw_slug is not None:
            row = session.execute(query, {"slug": raw_slug}).mappings().first()
    return dict(row) if row is not None else None


def _genre_members(session: Session, genre_id: int) -> list[dict]:
    rows = (
        session.execute(
            text(_genre_artists_sql()),
            {
                "genre_id": genre_id,
                "min_membership_score": MIN_ARTIST_ROOM_MEMBERSHIP_SCORE,
            },
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


def _member_stats(
    session: Session, user_id: int, names: list[str]
) -> dict[str, dict[str, dict]]:
    """``{window: {artist_name: stats}}`` for the members the user has heard."""
    if not names:
        return {}
    rows = (
        session.execute(
            text(f"""
                SELECT stat_window, artist_name, play_count, last_played_at
                FROM user_artist_stats
                WHERE user_id = :user_id
                  AND stat_window = ANY(:windows)
                  AND artist_name = ANY(:names)
                  AND {_STILL_CURRENT_SQL}
            """),
            {
                "user_id": user_id,
                "windows": [SUMMARY_WINDOW, _ALL_TIME],
                "recent": SUMMARY_WINDOW,
                "names": names,
            },
        )
        .mappings()
        .all()
    )
    stats: dict[str, dict[str, dict]] = {}
    for row in rows:
        stats.setdefault(row["stat_window"], {})[row["artist_name"]] = dict(row)
    return stats


def _genre_summary(session: Session, user_id: int, slug: str) -> dict | None:
    genre = _find_genre(session, slug)
    if genre is None:
        return None
    members = _genre_members(session, genre["id"])
    names = list(dict.fromkeys(member["artist_name"] for member in members))
    stats = _member_stats(session, user_id, names)
    recent = stats.get(SUMMARY_WINDOW, {})
    played = [row["last_played_at"] for row in recent.values() if row["last_played_at"]]
    return _summary(
        "genre",
        genre["slug"],
        plays=sum(int(row["play_count"] or 0) for row in recent.values()),
        heard_recent=len(recent),
        heard_all_time=len(stats.get(_ALL_TIME, {})),
        total=len(names),
        last_played_at=max(played) if played else None,
    )


def _genre_artists(
    session: Session,
    user_id: int,
    slug: str,
    artist_filter: FacetFilter,
    limit: int,
) -> list[dict] | None:
    genre = _find_genre(session, slug)
    if genre is None:
        return None
    members = _genre_members(session, genre["id"])
    names = list(dict.fromkeys(member["artist_name"] for member in members))
    heard = set(_member_stats(session, user_id, names).get(_ALL_TIME, {}))
    want_heard = artist_filter == "heard"
    return [
        member for member in members if (member["artist_name"] in heard) == want_heard
    ][:limit]


# ── public API ─────────────────────────────────────────────────────


def get_user_facet_summary(
    user_id: int,
    kind: FacetKind,
    slug: str,
    *,
    session: Session | None = None,
) -> dict | None:
    """``{kind, slug, window, plays, heard_artists, total_artists, new_artists,
    last_played_at}`` for one user and facet; ``None`` when the facet does not exist.

    ``slug`` in the result is the resolved one: the canonical scene or label slug
    for an alias, the raw genre slug for a canonical taxonomy slug.
    ``last_played_at`` is the latest play in the 90-day window (ISO string).
    """
    _check(kind)
    with _read(session) as current:
        if kind == "genre":
            return _genre_summary(current, user_id, slug)
        return _entity_summary(current, user_id, kind, slug)


def list_user_facet_artists(
    user_id: int,
    kind: FacetKind,
    slug: str,
    filter: FacetFilter,  # noqa: A002 - the API query parameter is named filter
    *,
    limit: int = 50,
    session: Session | None = None,
) -> list[dict] | None:
    """Members the user has heard (all time) or never heard, in member order.

    Scenes and labels return ``list_entity_members`` dicts; genres return the
    genre page's artist dicts. ``None`` when the facet does not exist.
    """
    _check(kind, filter)
    with _read(session) as current:
        if kind == "genre":
            return _genre_artists(current, user_id, slug, filter, limit)
        return _entity_artists(current, user_id, kind, slug, filter, limit)


__all__ = [
    "FACET_KINDS",
    "SUMMARY_WINDOW",
    "FacetFilter",
    "FacetKind",
    "get_user_facet_summary",
    "list_user_facet_artists",
]
