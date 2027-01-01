import json
import os
import sys

from fastapi import APIRouter, Request, HTTPException

from crate.api.openapi_responses import (
    AUTH_ERROR_RESPONSES,
    error_response,
    merge_responses,
)
from crate.api.permissions import require_permission
from crate.api.schemas.settings import (
    CacheClearRequest,
    CacheClearResponse,
    EnrichmentUpdateRequest,
    LibrarySettingsUpdateRequest,
    PathsSettingsUpdateRequest,
    ProcessingSettingsUpdateRequest,
    RuntimeSettingsUpdateResponse,
    ScheduleIntervalsRequest,
    SettingsResponse,
    SettingsUpdateResponse,
    SmartMixSettingsUpdateRequest,
    SoulseekSettingsUpdateRequest,
    WorkerSettingsRequest,
)
from crate.smart_mix_ai import (
    ENABLED_SETTING,
    SEND_GENRE_SETTING,
    invalidate_refinement_gate,
)
from crate.smart_mix.stems import (
    DEFAULT_STEM_MAX_TRACKS_PER_PLAYLIST,
    STEM_MAX_TRACKS_PER_PLAYLIST_SETTING,
    STEM_MAX_TRACKS_PER_USER_SETTING,
    STEM_QUOTA_SETTING,
    STEM_UPLOADS_SETTING,
    stem_quota_gib,
    stem_track_limit,
)
from crate.db.audit import get_db_table_stats
from crate.db.cache_settings import get_int_setting, get_setting, set_setting
from crate.db.cache_store import (
    clear_all_cache_tables,
    delete_cache,
    delete_cache_prefix,
    get_cache_stats,
)
from crate.db.repositories.library import get_library_stats, get_library_track_count
from crate.scheduler import get_schedules
from crate.db.repositories.runtime_policy import (
    read_runtime_policy_state,
    read_schedules_state,
    update_admission_slots,
    update_schedules as persist_schedules,
)
from crate.runtime_policy_contract import PolicyRevisionConflict

router = APIRouter(prefix="/api/settings", tags=["settings"])

VALID_ENRICHMENT_SOURCES = {"lastfm", "spotify", "fanart", "setlistfm", "musicbrainz"}
DEFAULT_ENRICHMENT = (
    '{"lastfm":true,"spotify":true,"fanart":true,"setlistfm":true,"musicbrainz":true}'
)

_SETTINGS_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        400: error_response("The request could not be processed."),
        422: error_response("The request payload failed validation."),
    },
)


def _require_settings_manager(request: Request) -> dict:
    return require_permission(request, "settings.manage")


@router.get(
    "",
    response_model=SettingsResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Get administrative settings and runtime info",
)
def get_settings(request: Request):
    _require_settings_manager(request)
    runtime = read_runtime_policy_state()
    return {
        "schedules": get_schedules(),
        "worker": {
            "max_workers": runtime["policy"]["max_running"],
            "configured_revision": runtime["configured_revision"],
            "effective_revision": runtime["effective_revision"],
            "slot_semantics": "admission_limits",
        },
        "enrichment": json.loads(get_setting("enrichment_sources", DEFAULT_ENRICHMENT)),
        "cache_stats": get_cache_stats(),
        "db_stats": get_db_table_stats(),
        "library": {
            "path": "/music",
            "storage_layout": "v2-uuid",
            "audio_extensions": json.loads(
                get_setting(
                    "audio_extensions", '[".flac",".mp3",".m4a",".ogg",".opus"]'
                )
            ),
        },
        "processing": {
            "mb_auto_apply_threshold": int(
                get_setting("mb_auto_apply_threshold", "95")
            ),
            "enrichment_min_age_hours": int(
                get_setting("enrichment_min_age_hours", "24")
            ),
            "max_track_popularity": int(get_setting("max_track_popularity", "50")),
        },
        "paths": {
            "llm_refinement_enabled": get_setting(
                "paths_llm_refinement_enabled", "true"
            )
            == "true",
            "llm_refinement_cache_ttl_hours": 168,
        },
        "smart_mix": _get_smart_mix_settings(),
        "shows": _get_shows_settings(),
        "soulseek": {
            "url": get_setting(
                "slskd_url", os.environ.get("SLSKD_URL", "http://slskd:5030")
            ),
            "quality": get_setting("soulseek_quality", "flac"),
            "min_bitrate": int(get_setting("soulseek_min_bitrate", "320")),
            "username": get_setting(
                "slskd_username", os.environ.get("SLSKD_SLSK_USERNAME", "")
            ),
            "shares_music": get_setting("slskd_shares_music", "true") == "true",
            "discography_search_interval": get_int_setting(
                "soulseek_discography_search_interval", 10
            ),
            "discography_max_albums": get_int_setting(
                "soulseek_discography_max_albums", 50
            ),
        },
        "about": _get_about_info(),
    }


def _get_smart_mix_settings() -> dict:
    return {
        "ai_enabled": get_setting(ENABLED_SETTING, "false") == "true",
        "ai_send_genre": get_setting(SEND_GENRE_SETTING, "true") == "true",
        "stem_uploads_enabled": get_setting(STEM_UPLOADS_SETTING, "true") == "true",
        "stem_max_tracks_per_playlist": stem_track_limit(
            get_setting(STEM_MAX_TRACKS_PER_PLAYLIST_SETTING),
            default=DEFAULT_STEM_MAX_TRACKS_PER_PLAYLIST,
        ),
        "stem_max_tracks_per_user": stem_track_limit(
            get_setting(STEM_MAX_TRACKS_PER_USER_SETTING), default=None
        ),
        "stem_quota_gib": stem_quota_gib(get_setting(STEM_QUOTA_SETTING)),
    }


def _get_shows_settings() -> dict:
    from crate.db.queries.shows import get_unique_user_cities, get_upcoming_show_counts

    cities = []
    try:
        cities = get_unique_user_cities()
    except Exception:
        pass
    counts = {"show_count": 0, "lastfm_count": 0}
    try:
        counts = get_upcoming_show_counts()
    except Exception:
        pass
    return {
        "active_cities": [
            {"city": c["city"], "country": c.get("country", "")} for c in cities
        ],
        "upcoming_shows": counts["show_count"],
    }


def _get_about_info() -> dict:
    import subprocess

    git_commit = "unknown"
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            git_commit = result.stdout.strip()
    except Exception:
        pass

    track_count = get_library_track_count()
    stats = get_library_stats() if track_count > 0 else {}

    import time

    _start_time = getattr(_get_about_info, "_start", None)
    if not _start_time:
        _get_about_info._start = time.time()
        _start_time = _get_about_info._start
    uptime_sec = int(time.time() - _start_time)

    return {
        "version": "1.0.0",
        "git_commit": git_commit,
        "python": sys.version.split()[0],
        "uptime_seconds": uptime_sec,
        "artists": stats.get("artists", 0),
        "albums": stats.get("albums", 0),
        "tracks": stats.get("tracks", 0),
        "total_size_gb": round(stats.get("total_size", 0) / (1024**3), 2)
        if stats.get("total_size")
        else 0,
    }


@router.put(
    "/schedules",
    response_model=RuntimeSettingsUpdateResponse,
    responses=_SETTINGS_RESPONSES,
    summary="Update scheduler intervals",
)
def update_schedules(request: Request, body: ScheduleIntervalsRequest):
    _require_settings_manager(request)
    state = read_schedules_state()
    try:
        updated = persist_schedules(
            body.schedules,
            expected_revision=body.expected_revision or state["revision"],
        )
    except PolicyRevisionConflict as error:
        raise HTTPException(409, str(error)) from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return {"ok": True, "configured_revision": updated["revision"]}


@router.put(
    "/worker",
    response_model=RuntimeSettingsUpdateResponse,
    responses=_SETTINGS_RESPONSES,
    summary="Update worker concurrency settings",
)
def update_worker(request: Request, body: WorkerSettingsRequest):
    _require_settings_manager(request)
    try:
        state = update_admission_slots(
            body.max_workers, expected_revision=body.expected_revision
        )
    except PolicyRevisionConflict as error:
        raise HTTPException(409, str(error)) from None
    return {
        "ok": True,
        "configured_revision": state["configured_revision"],
        "effective_revision": state["effective_revision"],
    }


@router.put(
    "/enrichment",
    response_model=SettingsUpdateResponse,
    responses=_SETTINGS_RESPONSES,
    summary="Update enrichment source toggles",
)
def update_enrichment(request: Request, body: EnrichmentUpdateRequest):
    _require_settings_manager(request)
    payload = body.root
    invalid = set(payload.keys()) - VALID_ENRICHMENT_SOURCES
    if invalid:
        raise HTTPException(
            status_code=422, detail=f"Invalid sources: {', '.join(sorted(invalid))}"
        )
    set_setting("enrichment_sources", json.dumps(payload))
    return {"ok": True}


@router.post(
    "/cache/clear",
    response_model=CacheClearResponse,
    responses=_SETTINGS_RESPONSES,
    summary="Clear one or more cache namespaces",
)
def clear_cache(request: Request, body: CacheClearRequest):
    _require_settings_manager(request)
    cache_type = body.type
    valid_types = {"all", "enrichment", "lastfm", "analytics", "paths_llm"}
    if cache_type not in valid_types:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid cache type: must be one of {', '.join(sorted(valid_types))}",
        )

    # Clear Redis + PostgreSQL
    if cache_type == "all":
        delete_cache_prefix("")  # all cache keys
        clear_all_cache_tables()
        # Clear all Redis mb: keys
        from crate.db.cache_runtime import get_redis

        r = get_redis()
        if r:
            try:
                cursor = 0
                while True:
                    cursor, keys = r.scan(cursor, match="mb:*", count=100)
                    if keys:
                        r.delete(*keys)
                    if cursor == 0:
                        break
            except Exception:
                pass
    elif cache_type == "enrichment":
        delete_cache_prefix("enrichment:")
    elif cache_type == "lastfm":
        delete_cache_prefix("lastfm:")
    elif cache_type == "analytics":
        delete_cache("analytics")
        delete_cache("stats")
    elif cache_type == "paths_llm":
        delete_cache_prefix("paths:llm_refinement:")

    return {"ok": True, "type": cache_type}


@router.put(
    "/library",
    response_model=SettingsUpdateResponse,
    responses=_SETTINGS_RESPONSES,
    summary="Update library-related settings",
)
def update_library(request: Request, body: LibrarySettingsUpdateRequest):
    _require_settings_manager(request)
    if body.audio_extensions is not None:
        set_setting("audio_extensions", json.dumps(body.audio_extensions))
    return {"ok": True}


@router.put(
    "/processing",
    response_model=SettingsUpdateResponse,
    responses=_SETTINGS_RESPONSES,
    summary="Update processing thresholds and limits",
)
def update_processing(request: Request, body: ProcessingSettingsUpdateRequest):
    _require_settings_manager(request)
    if body.mb_auto_apply_threshold is not None:
        val = int(body.mb_auto_apply_threshold)
        if val < 50 or val > 100:
            raise HTTPException(status_code=422, detail="Threshold must be 50-100")
        set_setting("mb_auto_apply_threshold", str(val))
    if body.enrichment_min_age_hours is not None:
        val = int(body.enrichment_min_age_hours)
        if val < 1 or val > 168:
            raise HTTPException(status_code=422, detail="Must be 1-168 hours")
        set_setting("enrichment_min_age_hours", str(val))
    if body.max_track_popularity is not None:
        val = int(body.max_track_popularity)
        if val < 10 or val > 500:
            raise HTTPException(status_code=422, detail="Must be 10-500")
        set_setting("max_track_popularity", str(val))
    return {"ok": True}


@router.put(
    "/paths",
    response_model=SettingsUpdateResponse,
    responses=_SETTINGS_RESPONSES,
    summary="Update Music Paths settings",
)
def update_paths_settings(request: Request, body: PathsSettingsUpdateRequest):
    _require_settings_manager(request)
    if body.llm_refinement_enabled is not None:
        set_setting(
            "paths_llm_refinement_enabled",
            "true" if body.llm_refinement_enabled else "false",
        )
    return {"ok": True}


@router.put(
    "/smart-mix",
    response_model=SettingsUpdateResponse,
    responses=_SETTINGS_RESPONSES,
    summary="Update Smart Mix AI, stem upload, Smart Mix playlist and stem quota settings",
)
def update_smart_mix_settings(request: Request, body: SmartMixSettingsUpdateRequest):
    _require_settings_manager(request)
    if body.ai_enabled is not None:
        set_setting(ENABLED_SETTING, "true" if body.ai_enabled else "false")
    if body.ai_send_genre is not None:
        set_setting(SEND_GENRE_SETTING, "true" if body.ai_send_genre else "false")
    if body.stem_uploads_enabled is not None:
        set_setting(
            STEM_UPLOADS_SETTING, "true" if body.stem_uploads_enabled else "false"
        )
    if body.stem_max_tracks_per_playlist is not None:
        set_setting(
            STEM_MAX_TRACKS_PER_PLAYLIST_SETTING, str(body.stem_max_tracks_per_playlist)
        )
    if "stem_max_tracks_per_user" in body.model_fields_set:
        # An empty value is no limit.
        per_user = body.stem_max_tracks_per_user
        set_setting(
            STEM_MAX_TRACKS_PER_USER_SETTING, "" if per_user is None else str(per_user)
        )
    if body.stem_quota_gib is not None:
        set_setting(STEM_QUOTA_SETTING, str(body.stem_quota_gib))
    # Clients see the change on their next request, not after the gate expires.
    invalidate_refinement_gate()
    return {"ok": True}


@router.put(
    "/soulseek",
    response_model=SettingsUpdateResponse,
    responses=_SETTINGS_RESPONSES,
    summary="Update Soulseek integration settings",
)
def update_soulseek(request: Request, body: SoulseekSettingsUpdateRequest):
    _require_settings_manager(request)
    if body.url is not None:
        set_setting("slskd_url", body.url)
    if body.quality is not None:
        valid = ("flac", "flac_320", "any")
        if body.quality not in valid:
            raise HTTPException(
                status_code=422, detail=f"quality must be one of {valid}"
            )
        set_setting("soulseek_quality", body.quality)
    if body.min_bitrate is not None:
        set_setting("soulseek_min_bitrate", str(int(body.min_bitrate)))
    if body.username is not None:
        set_setting("slskd_username", body.username)
    if body.shares_music is not None:
        set_setting("slskd_shares_music", "true" if body.shares_music else "false")
    if body.discography_search_interval is not None:
        set_setting(
            "soulseek_discography_search_interval",
            str(body.discography_search_interval),
        )
    if body.discography_max_albums is not None:
        set_setting("soulseek_discography_max_albums", str(body.discography_max_albums))
    return {"ok": True}
