from __future__ import annotations

import logging

from datetime import datetime, timezone

from crate.db.home_builders import (
    _build_core_playlists,
    _build_core_discovery_artists,
    _build_custom_mix_summaries,
    _build_home_upcoming,
    _build_mix_rows,
    _build_radio_stations,
    _build_recommended_tracks,
    _build_recent_global_artists,
    _build_suggested_albums,
    _build_upcoming_albums,
    _fallback_recent_interest_tracks,
    _get_home_hero_bundle,
    _query_discovery_tracks,
    _track_payload,
)
from crate.db.home_context import (
    get_cached_home_context,
    merged_artists_from_context,
    plays_by_artist,
    recent_releases_from_context,
)
from crate.db.home_builder_global_recommendations import (
    global_artist_uids_from_context,
    global_recommended_track_rows,
    global_suggested_albums,
    merge_global_track_rows,
    merge_suggested_albums,
)
from crate.db.home_album_surfaces import merge_upcoming_albums
from crate.db.home_facet_map import build_facet_map
from crate.db.home_personalized_collections import (
    get_home_favorite_artists,
    get_home_recently_played,
)
from crate.db.queries.user_library_stats_month import get_month_replay_mix
from crate.db.releases import get_new_releases


log = logging.getLogger(__name__)

# Home context limits of the discovery payload (and of the facet-map section).
_PAYLOAD_CONTEXT_LIMITS = {
    "top_artist_limit": 28,
    "top_album_limit": 12,
    "top_genre_limit": 8,
}


def _build_home_recommended_tracks(
    user_id: int,
    *,
    recent_releases: list[dict],
    interest_artists_lower: list[str],
    top_genres_lower: list[str],
    limit: int,
    global_artist_uids: list[str] | None = None,
    global_track_rows: list[dict] | None = None,
) -> list[dict]:
    discovery_fallback = _query_discovery_tracks(
        user_id,
        genres=top_genres_lower[:4],
        excluded_artist_names=interest_artists_lower[:16],
        limit=max(limit * 6, 120),
    )
    if not discovery_fallback and interest_artists_lower:
        discovery_fallback = _fallback_recent_interest_tracks(
            user_id,
            interest_artists_lower=interest_artists_lower,
            limit=max(limit * 4, 80),
        )
    local_rows = _build_recommended_tracks(
        user_id,
        recent_releases=recent_releases,
        interest_artists_lower=interest_artists_lower,
        limit=limit,
        fallback_tracks=discovery_fallback,
    )
    if len(local_rows) >= limit:
        return local_rows
    return merge_global_track_rows(
        local_rows,
        global_track_rows
        if global_track_rows is not None
        else global_recommended_track_rows(global_artist_uids or [], limit=limit),
        limit=limit,
    )


def _global_home_track_rows(context: dict, *, limit: int) -> list[dict]:
    return global_recommended_track_rows(
        global_artist_uids_from_context(context),
        limit=limit,
    )


def get_home_section(user_id: int, section_id: str, limit: int = 42) -> dict | None:
    if section_id == "facet-map":
        items = _snapshot_facet_map(user_id)
        if items is None:
            # No Home snapshot yet: build from the Home payload's context only, so
            # "View all" ranks like the Home rail and skips the wider context below.
            payload_context = get_cached_home_context(
                user_id, **_PAYLOAD_CONTEXT_LIMITS
            )
            items = _safe_facet_map(user_id, payload_context)
        return {
            "id": section_id,
            "title": "Your map",
            "subtitle": "Genres, scenes and labels you listen to",
            "items": items[:limit],
        }

    context = get_cached_home_context(
        user_id,
        top_artist_limit=max(limit * 2, 28),
        top_album_limit=max(limit, 12),
        top_genre_limit=max(limit, 8),
    )
    top_artists = context["top_artists"]
    top_albums = context["top_albums"]
    top_genres_lower = context["top_genres_lower"]
    mix_seed_genres = context["mix_seed_genres"]
    interest_artists_lower = context["interest_artists_lower"]
    recent_releases = recent_releases_from_context(context)

    if section_id == "recently-played":
        return {
            "id": section_id,
            "title": "Recently played",
            "subtitle": "Albums, artists and playlists you touched most recently.",
            "items": get_home_recently_played(user_id),
        }

    if section_id == "custom-mixes":
        return {
            "id": section_id,
            "title": "Custom mixes",
            "subtitle": "Dynamic playlists shaped around your own listening profile.",
            "items": _build_custom_mix_summaries(
                user_id,
                mix_seed_genres=mix_seed_genres,
                interest_artists_lower=interest_artists_lower,
                top_genres_lower=top_genres_lower,
                mix_count=limit,
                recent_releases=recent_releases,
                global_track_rows=_global_home_track_rows(
                    context, limit=max(limit * 8, 64)
                ),
                plays_by_artist=plays_by_artist(context),
            ),
        }

    if section_id == "suggested-albums":
        return {
            "id": section_id,
            "title": "Suggested new albums for you",
            "subtitle": "Recent releases from the artists you already care about.",
            "items": _build_home_suggested_albums(recent_releases, limit),
        }

    if section_id == "upcoming-albums":
        return {
            "id": section_id,
            "title": "What's coming up",
            "subtitle": "Upcoming releases, starting with the nearest date.",
            "items": _build_home_upcoming_albums(limit),
        }

    if section_id == "recommended-tracks":
        rows = _build_home_recommended_tracks(
            user_id,
            recent_releases=recent_releases,
            interest_artists_lower=interest_artists_lower,
            top_genres_lower=top_genres_lower,
            limit=limit,
            global_artist_uids=global_artist_uids_from_context(context),
        )
        return {
            "id": section_id,
            "title": "Recommended new tracks",
            "subtitle": "Fresh cuts from artists and albums that line up with your taste.",
            "items": [_track_payload(row) for row in rows],
        }

    if section_id == "radio-stations":
        return {
            "id": section_id,
            "title": "Radio stations",
            "subtitle": "Artist and album radios seeded from the things you replay the most.",
            "items": _build_radio_stations(top_artists, top_albums, limit),
        }

    if section_id == "favorite-artists":
        return {
            "id": section_id,
            "title": "Favorite artists",
            "subtitle": "Your most played names over the last few months.",
            "items": get_home_favorite_artists(user_id),
        }

    if section_id == "core-tracks":
        discovery_artists = _build_core_discovery_artists(
            user_id,
            top_genres_lower=top_genres_lower,
            interest_artists_lower=interest_artists_lower,
            limit=max(limit, 14),
        )
        return {
            "id": section_id,
            "title": "Artist Sets",
            "subtitle": "Discovery-forward artist sets, ending with familiar anchors.",
            "items": _build_core_playlists(
                user_id,
                top_artists,
                min(limit, 7),
                discovery_artists=discovery_artists,
            ),
        }

    return None


def _snapshot_facet_map(user_id: int) -> list[dict] | None:
    """The facet map of the warm per-user Home snapshot, or None when there is none.

    Reads (and never builds) the snapshot, so a warm "View all" runs no facet reads.
    """
    # home_discovery_surface imports this module (through home_personalized_sections).
    from crate.db.home_discovery_surface import get_home_discovery_snapshot

    try:
        payload = get_home_discovery_snapshot(user_id)
    except Exception:
        log.warning(
            "Home snapshot unavailable for the facet map of user %s",
            user_id,
            exc_info=True,
        )
        return None
    snapshot = payload.get("snapshot") if isinstance(payload, dict) else None
    items = payload.get("facet_map") if isinstance(payload, dict) else None
    if not isinstance(snapshot, dict) or snapshot.get("pending"):
        return None
    # A snapshot built before the facet map existed has no key: build instead.
    return list(items) if isinstance(items, list) else None


def _safe_facet_map(user_id: int, context: dict) -> list[dict]:
    # Home stays useful without the map, so a failure here only empties it.
    try:
        return build_facet_map(context, user_id=user_id)
    except Exception:
        log.warning(
            "Home facet map failed for user %s; leaving it empty",
            user_id,
            exc_info=True,
        )
        return []


def _precomputed_new_arrivals_mix(
    user_id: int,
    *,
    interest_artists_lower: list[str],
    top_genres_lower: list[str],
    recent_releases: list[dict],
) -> dict[str, tuple[str, str, list[dict]]]:
    # Home is still useful without this mix, so a failure here only drops it.
    try:
        mix = _build_mix_rows(
            user_id,
            interest_artists_lower=interest_artists_lower,
            top_genres_lower=top_genres_lower,
            mix_id="my-new-arrivals",
            limit=18,
            recent_releases=recent_releases,
        )
    except Exception:
        log.exception("Home new arrivals mix failed for user %s; skipping it", user_id)
        return {}
    return {"my-new-arrivals": mix} if mix[0] and mix[2] else {}


def build_home_discovery_payload(user_id: int) -> dict:
    context = get_cached_home_context(user_id, **_PAYLOAD_CONTEXT_LIMITS)
    top_albums = context["top_albums"]
    followed_names_lower = context["followed_names_lower"]
    followed = context["followed"]
    top_artist_names_lower = context["top_artist_names_lower"]
    top_genres_lower = context["top_genres_lower"]
    mix_seed_genres = context["mix_seed_genres"]
    interest_artists_lower = context["interest_artists_lower"]

    hero_bundle = _get_home_hero_bundle(
        user_id, followed_names_lower, top_artist_names_lower[:8], top_genres_lower[:4]
    )
    hero = hero_bundle["hero"] if hero_bundle else None
    recent_releases = recent_releases_from_context(context)

    precomputed_mixes = _precomputed_new_arrivals_mix(
        user_id,
        interest_artists_lower=interest_artists_lower,
        top_genres_lower=top_genres_lower,
        recent_releases=recent_releases,
    )

    suggested_albums = _build_home_suggested_albums(recent_releases, 14)
    upcoming_albums = _build_home_upcoming_albums(14)
    global_track_rows = _global_home_track_rows(context, limit=64)
    recommended_tracks = _build_home_recommended_tracks(
        user_id,
        recent_releases=recent_releases,
        interest_artists_lower=interest_artists_lower,
        top_genres_lower=top_genres_lower,
        limit=18,
        global_track_rows=global_track_rows,
    )
    custom_mixes = _build_custom_mix_summaries(
        user_id,
        mix_seed_genres=mix_seed_genres,
        interest_artists_lower=interest_artists_lower,
        top_genres_lower=top_genres_lower,
        mix_count=8,
        recent_releases=recent_releases,
        precomputed_mixes=precomputed_mixes,
        global_track_rows=global_track_rows,
        plays_by_artist=plays_by_artist(context),
    )
    merged_artists = merged_artists_from_context(context)
    discovery_artists = _build_core_discovery_artists(
        user_id,
        top_genres_lower=top_genres_lower,
        interest_artists_lower=interest_artists_lower,
        limit=14,
    )
    current_month = datetime.now(timezone.utc).strftime("%Y-%m")

    return {
        "hero": hero,
        "hero_surfaces": hero_bundle["hero_surfaces"] if hero_bundle else None,
        "recently_played": get_home_recently_played(user_id),
        "custom_mixes": custom_mixes,
        "suggested_albums": suggested_albums,
        "upcoming_albums": upcoming_albums,
        "recommended_tracks": [_track_payload(row) for row in recommended_tracks],
        "radio_stations": _build_radio_stations(merged_artists, top_albums, 14),
        "favorite_artists": get_home_favorite_artists(user_id),
        "essentials": _build_core_playlists(
            user_id, merged_artists, 7, discovery_artists=discovery_artists
        ),
        "recent_global_artists": _build_recent_global_artists(7),
        "replay": get_month_replay_mix(user_id, current_month, limit=18),
        "upcoming": _build_home_upcoming(
            user_id, lookup_limit=120, item_limit=12, followed=followed
        ),
        "facet_map": _safe_facet_map(user_id, context),
    }


def _build_home_suggested_albums(recent_releases: list[dict], limit: int) -> list[dict]:
    local_albums = _build_suggested_albums(recent_releases, limit)
    return merge_suggested_albums(
        local_albums,
        global_suggested_albums(limit),
        limit=limit,
    )


def _build_home_upcoming_albums(limit: int) -> list[dict]:
    requested_limit = max(1, int(limit or 1))
    local_albums = _build_upcoming_albums(
        get_new_releases(upcoming=True, limit=max(requested_limit * 4, 40)),
        requested_limit * 4,
    )
    global_albums = global_suggested_albums(max(requested_limit * 4, 40))
    return merge_upcoming_albums(
        local_albums,
        global_albums,
        limit=requested_limit,
    )


__all__ = [
    "build_home_discovery_payload",
    "get_home_section",
]
