import logging

from fastapi import APIRouter, Request

from crate.api.auth import _require_auth
from crate.api.browse_album import router as album_router
from crate.api.browse_artist import api_browse_filters, router as artist_router
from crate.api.browse_media import api_browse_moods, router as media_router
from crate.api.curation import curated_playlists
from crate.api.openapi_responses import AUTH_ERROR_RESPONSES
from crate.api.schemas import BrowseExplorePageResponse
from crate.db.cache_store import get_cache, set_cache
from crate.db.home_builder_upcoming_artists import _build_recent_global_artists
from crate.db.queries.entities import EntityKind, explore_entity_tiles
from crate.db.queries.global_catalog import list_global_catalog_genres
from crate.db.repositories.global_catalog_state import (
    catalog_serves_global,
    get_catalog_state,
)
from crate.db.ui_snapshot_reads import get_ui_snapshot
from crate.db.ui_snapshot_shared import decorate_snapshot

router = APIRouter()
router.include_router(artist_router)
router.include_router(album_router)
router.include_router(media_router)

_EXPLORE_PAGE_CACHE_TTL_SECONDS = 600
_EXPLORE_FACETS_CACHE_KEY = "listen:explore_page:facets:v1"
# Payload key and entity kind of each Explore facet tile row.
_EXPLORE_FACET_KINDS: tuple[tuple[str, EntityKind], ...] = (
    ("scenes", "scene"),
    ("labels", "label"),
)
_GLOBAL_GENRES_SNAPSHOT_MAX_AGE_SECONDS = 86_400
log = logging.getLogger(__name__)


def _global_genres_snapshot_items() -> list[dict] | None:
    try:
        snapshot = get_ui_snapshot(
            "global-catalog-genres",
            "crate-core",
            max_age_seconds=_GLOBAL_GENRES_SNAPSHOT_MAX_AGE_SECONDS,
        )
    except Exception:
        log.debug("Global genre snapshot unavailable", exc_info=True)
        return None
    if not snapshot:
        return None
    items = decorate_snapshot(snapshot).get("items")
    return list(items) if isinstance(items, list) else None


def _explore_genres(local_genres: list[dict]) -> list[dict]:
    try:
        if not catalog_serves_global(get_catalog_state()):
            return local_genres
        global_genres = _global_genres_snapshot_items()
        if global_genres is None:
            global_genres = list_global_catalog_genres()
    except Exception:
        log.warning(
            "Global genre summaries unavailable; using local Explore genres",
            exc_info=True,
        )
        return local_genres

    payloads = [
        {
            "name": genre["canonical_name"],
            "slug": genre["canonical_slug"],
            "cnt": int(genre.get("artist_count") or 0),
            "count": int(genre.get("artist_count") or 0),
            "description": genre.get("description"),
            "top_artists": list(genre.get("top_artists") or []),
            "cover_url": genre.get("cover_url"),
        }
        for genre in global_genres
        if int(genre.get("artist_count") or 0) > 0
    ]
    return payloads or local_genres


@router.get(
    "/api/browse/explore-page",
    response_model=BrowseExplorePageResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Get the bundled Explore page payload",
)
def api_browse_explore_page(request: Request):
    user = _require_auth(request)
    cache_key = f"listen:explore_page:v3:{user['id']}"
    cached = get_cache(cache_key, max_age_seconds=_EXPLORE_PAGE_CACHE_TTL_SECONDS)
    if cached is not None:
        return cached

    filters = dict(api_browse_filters(request))
    filters["genres"] = _explore_genres(list(filters.get("genres") or []))
    try:
        recent_global_artists = _build_recent_global_artists(7)
    except Exception:
        log.warning("Recent global artists unavailable for Explore", exc_info=True)
        recent_global_artists = []
    facets, facets_ok = _explore_facet_tiles()
    payload = {
        "filters": filters,
        "playlists": curated_playlists(request)[:8],
        "moods": api_browse_moods(request),
        "recent_global_artists": recent_global_artists,
        "scenes": facets["scenes"],
        "labels": facets["labels"],
    }
    # A failed scene or label read is served empty but not cached for the whole TTL.
    if facets_ok:
        set_cache(cache_key, payload, ttl=_EXPLORE_PAGE_CACHE_TTL_SECONDS)
    return payload


def _explore_facet_tiles() -> tuple[dict[str, list[dict]], bool]:
    """Scene and label tiles shared by every user, and whether both kinds were read.

    The lists are the same for everyone, so they are cached once under a global key
    (cleared with the rest of ``listen:explore_page:`` on library changes). Each kind
    fails on its own, and a partial result is never cached.
    """
    cached = get_cache(
        _EXPLORE_FACETS_CACHE_KEY, max_age_seconds=_EXPLORE_PAGE_CACHE_TTL_SECONDS
    )
    if isinstance(cached, dict):
        return {
            "scenes": list(cached.get("scenes") or []),
            "labels": list(cached.get("labels") or []),
        }, True
    facets: dict[str, list[dict]] = {}
    complete = True
    for key, kind in _EXPLORE_FACET_KINDS:
        try:
            facets[key] = explore_entity_tiles(kind)
        except Exception:
            log.warning("Explore %s tiles unavailable", kind, exc_info=True)
            facets[key] = []
            complete = False
    if complete:
        set_cache(
            _EXPLORE_FACETS_CACHE_KEY, facets, ttl=_EXPLORE_PAGE_CACHE_TTL_SECONDS
        )
    return facets, complete
