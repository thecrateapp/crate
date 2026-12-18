import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Mapping, TypeGuard

from crate.db.repositories.smart_mix_refinements import invalidate_for_tracks
from crate.audio_fingerprint import compute_audio_fingerprint_with_source
from crate.db.cache_store import set_cache
from crate.db.events import emit_task_event
from crate.db.genres import cleanup_invalid_genre_taxonomy_nodes
from crate.db.jobs.analysis import (
    get_albums_needing_popularity,
    get_artists_needing_analysis,
    get_artists_needing_bliss,
    list_tracks_missing_audio_fingerprints,
    requeue_tracks,
    store_track_audio_fingerprint,
)
from crate.db.jobs.analysis import (
    update_album_popularity as _db_update_album_popularity,
)
from crate.db.jobs.analysis_storage import (
    SmartMixPublication,
    capture_smart_mix_source,
    publish_smart_mix_profile,
    record_smart_mix_failure,
    resolve_smart_mix_track,
)
from crate.db.jobs.smart_mix_backfill import (
    campaign_targets_current,
    claim_smart_mix_backfill_batch,
    complete_smart_mix_campaign,
    count_smart_mix_in_flight,
    get_smart_mix_campaign,
    queue_next_smart_mix_batch,
    record_smart_mix_model_availability,
    refresh_live_smart_mix_coverage,
    refresh_smart_mix_coverage,
    refresh_smart_mix_coverage_after_pass,
    release_smart_mix_claims,
    seconds_since_smart_mix_change,
    smart_mix_profile_dedup_key,
)
from crate.db.repositories.library import (
    get_library_album,
    get_library_albums,
    get_library_artist,
    get_library_artists,
    get_library_tracks,
    update_track_analysis,
)
from crate.db.repositories.smart_mix_signals import (
    TrackMixSignals,
    get_track_mix_signals,
    store_track_mix_beats,
    store_track_mix_voice,
)
from crate.db.repositories.tasks import create_task
from crate.smart_mix.source import smart_mix_source_revision
from crate.smart_mix.backfill_window import backfill_window_limit
from crate.task_progress import TaskProgress, emit_progress, entity_label
from crate.worker_handlers import TaskHandler, is_cancelled, run_again_later

log = logging.getLogger(__name__)

CHUNK_SIZE = 10

# Default / max limits for task parameters
_DEFAULT_INFER_GENRE_TAXONOMY_LIMIT = 200
_MAX_INFER_GENRE_TAXONOMY_LIMIT = 500
_DEFAULT_REBUILD_GENRE_TAXONOMY_ALIAS_LIMIT = 80
_MAX_REBUILD_GENRE_TAXONOMY_ALIAS_LIMIT = 300
_DEFAULT_REBUILD_GENRE_TAXONOMY_NODE_LIMIT = 12
_MAX_REBUILD_GENRE_TAXONOMY_NODE_LIMIT = 50
_DEFAULT_ENRICH_GENRE_DESCRIPTIONS_LIMIT = 120
_MAX_ENRICH_GENRE_DESCRIPTIONS_LIMIT = 500
_DEFAULT_SYNC_MB_GENRE_GRAPH_LIMIT = 80
_MAX_SYNC_MB_GENRE_GRAPH_LIMIT = 300
_DEFAULT_BACKFILL_FINGERPRINT_LIMIT = 5000
_MAX_BACKFILL_FINGERPRINT_LIMIT = 50_000

# Concurrency / backpressure constants
_POPULARITY_CHUNK_SLEEP_SECONDS = 0.25
_WAIT_WHILE_PRESSURED_MAX_SLEEP_SECONDS = 300
# The night-window limit keeps only a few analyses in flight, so a slot freed by
# a finished analysis should be refilled within seconds rather than a poll later.
# The coordinator waits as a pending task, not in a worker process, and checks
# less often the longer its slots stay as they are, but at least every 10 s: an
# analysis takes about 25 s, so a longer wait would leave a freed slot idle for a
# good part of one.
_SMART_MIX_BACKFILL_POLL_SECONDS = 3
_SMART_MIX_BACKFILL_MAX_POLL_SECONDS = 10


def _now() -> datetime:
    return datetime.now(UTC)


# Registry of post-processing functions for fan-out coordinators.
# Keyed by the child task_type. Called once by the last chunk to complete.
# Lazy-populated after handler functions are defined (see bottom of module).
_PARENT_FINALIZERS: dict[str, Callable[[str], dict | None]] = {}


def register_parent_finalizer(
    task_type: str, finalizer: Callable[[str], dict | None]
) -> None:
    """Register fan-in post-processing for a child task type."""
    _PARENT_FINALIZERS[task_type] = finalizer


def _handle_compute_analytics(task_id: str, params: dict, config: dict) -> dict:
    from crate.analytics import compute_analytics

    lib = Path(config["library_path"])
    exts = set(config.get("audio_extensions", [".flac", ".mp3", ".m4a"]))

    p = TaskProgress(phase="analytics", phase_count=2)

    class CancellationObserved(Exception):
        pass

    def _progress(data):
        if is_cancelled(task_id):
            raise CancellationObserved()
        p.done = data.get("artists_done", p.done)
        p.total = data.get("artists_total", p.total)
        p.item = data.get("artist", p.item)
        emit_progress(task_id, p)

    emit_progress(task_id, p, force=True)
    if is_cancelled(task_id):
        return {
            "status": "cancelled",
            "execution": {"status": "cancelled", "effects": "not_started"},
        }
    try:
        data = compute_analytics(
            lib, exts, progress_callback=_progress, incremental=True
        )
    except CancellationObserved:
        return {
            "status": "cancelled",
            "execution": {"status": "partial", "phase": "analytics"},
        }
    if is_cancelled(task_id):
        return {
            "status": "cancelled",
            "execution": {"status": "partial", "phase": "analytics"},
        }
    from crate.db.repositories.agent_task_control import with_task_authority

    with_task_authority(task_id, lambda: set_cache("analytics", data, ttl=3600))

    p.phase = "stats"
    p.phase_index = 1
    p.done = 0
    p.total = 0
    p.item = "Computing stats..."
    emit_progress(task_id, p, force=True)
    artists = albums = tracks = total_size = 0
    formats: dict[str, int] = {}
    for artist_dir in lib.iterdir():
        if is_cancelled(task_id):
            return {
                "status": "cancelled",
                "execution": {
                    "status": "partial",
                    "analytics_cache_updated": True,
                    "artists_scanned": artists,
                },
            }
        if not artist_dir.is_dir() or artist_dir.name.startswith("."):
            continue
        artists += 1
        for album_dir in artist_dir.iterdir():
            if not album_dir.is_dir() or album_dir.name.startswith("."):
                continue
            albums += 1
            for file_path in album_dir.iterdir():
                if file_path.is_file() and file_path.suffix.lower() in exts:
                    tracks += 1
                    ext = file_path.suffix.lower()
                    formats[ext] = formats.get(ext, 0) + 1
                    total_size += file_path.stat().st_size

    stats = {
        "artists": artists,
        "albums": albums,
        "tracks": tracks,
        "formats": formats,
        "total_size_gb": round(total_size / (1024**3), 2),
    }
    with_task_authority(task_id, lambda: set_cache("stats", stats, ttl=3600))

    emit_task_event(
        task_id,
        "info",
        {
            "message": f"Analytics complete: {artists} artists, {albums} albums, {tracks} tracks"
        },
    )
    return {"artists": artists, "albums": albums, "tracks": tracks}


def _handle_refresh_user_listening_stats(
    task_id: str, params: dict, config: dict
) -> dict:
    from crate.api.cache_events import broadcast_invalidation
    from crate.db.domain_events import append_domain_event
    from crate.db.repositories.tasks import release_task_dedup_key
    from crate.db.repositories.user_library_aggregate_runner import (
        refresh_user_listening_or_facets,
    )

    user_id = int(params.get("user_id") or 0)
    if user_id <= 0:
        return {"ok": False, "error": "Missing user_id"}

    # Plays committed from here on queue a follow-up instead of being
    # deduplicated against a refresh that has already read the dirty days.
    release_task_dedup_key(task_id)

    p = TaskProgress(phase="stats", phase_count=1, total=1, item=f"user:{user_id}")
    emit_progress(task_id, p, force=True)
    # Enqueues the instance rollup rebuild for the refreshed days in the same
    # transaction, so the task exists exactly when the new days are committed.
    # A user pending only on the facet marker (backfill, membership edit)
    # rebuilds just the scene/label rollups; either way the event below and
    # the history invalidation go out once.
    refresh_user_listening_or_facets(user_id)
    append_domain_event(
        "user.listening_aggregates.updated",
        {"user_id": user_id},
        scope="user",
        subject_key=str(user_id),
    )
    # POST /api/me/play-events broadcasts ``history`` before this debounced
    # refresh runs, so clients refetched the rollup-backed reads (the facet
    # listening line, /api/me/stats) one refresh early. Once per completed
    # refresh, now that the rollups are committed, they refetch again. The
    # scope is global like the play-events one: each client refetches its own
    # /api/me data.
    broadcast_invalidation("history")
    emit_task_event(
        task_id, "info", {"message": f"Listening stats refreshed for user {user_id}"}
    )
    return {"ok": True, "user_id": user_id}


def _handle_rebuild_instance_listening_days(
    task_id: str, params: dict, config: dict
) -> dict:
    del config
    from datetime import date

    from crate.db.jobs.instance_listening_rollups import rebuild_instance_listening

    raw_days = params.get("days")
    if not isinstance(raw_days, list) or not raw_days:
        return {"status": "skipped", "reason": "no days"}
    try:
        days = sorted({date.fromisoformat(str(day)) for day in raw_days})
    except ValueError:
        return {"ok": False, "error": "Invalid days"}
    keys = params.get("keys")
    result = rebuild_instance_listening(
        days, keys if isinstance(keys, dict) else {}, task_id=task_id
    )
    return {"ok": True, "days": len(days), **result}


def _handle_backfill_instance_listening_rollups(
    task_id: str, params: dict, config: dict
) -> dict:
    del params, config
    from crate.db.jobs.instance_listening_rollups import rebuild_instance_listening

    p = TaskProgress(phase="stats", phase_count=1, total=1, item="instance")
    emit_progress(task_id, p, force=True)
    result = rebuild_instance_listening(None, task_id=task_id)
    emit_task_event(
        task_id,
        "info",
        {"message": f"Instance listening rollups rebuilt: {result['track_rows']} rows"},
    )
    return {"ok": True, **result}


def _handle_refresh_home_discovery_snapshot(
    task_id: str, params: dict, config: dict
) -> dict:
    del task_id, config
    from crate.api.cache_events import broadcast_invalidation
    from crate.db.home import get_cached_home_discovery
    from crate.db.home_section_surface import warm_home_sections

    user_id = int(params.get("user_id") or 0)
    if user_id <= 0:
        return {"ok": False, "error": "Missing user_id"}
    get_cached_home_discovery(user_id, fresh=True)
    warm_home_sections(user_id)
    broadcast_invalidation("home")
    return {"ok": True, "user_id": user_id}


def _handle_refresh_user_stats_dashboard_snapshot(
    task_id: str, params: dict, config: dict
) -> dict:
    del task_id, config
    from crate.api.cache_events import broadcast_invalidation
    from crate.db.user_stats_dashboard_surface import (
        refresh_user_stats_dashboard_snapshot,
    )

    user_id = int(params.get("user_id") or 0)
    if user_id <= 0:
        return {"ok": False, "error": "Missing user_id"}
    window = str(params.get("window") or "30d")
    refresh_user_stats_dashboard_snapshot(
        user_id,
        window=window,
        month=params.get("month"),
        tracks_limit=int(params.get("tracks_limit") or 12),
        artists_limit=int(params.get("artists_limit") or 10),
        albums_limit=int(params.get("albums_limit") or 14),
        genres_limit=int(params.get("genres_limit") or 10),
        replay_limit=int(params.get("replay_limit") or 36),
    )
    broadcast_invalidation("history")
    return {"ok": True, "user_id": user_id, "window": window}


def _handle_refresh_instance_stats_dashboard_snapshot(
    task_id: str, params: dict, config: dict
) -> dict:
    del task_id, config
    from crate.api.cache_events import broadcast_invalidation
    from crate.db.instance_stats_dashboard_surface import (
        refresh_instance_stats_dashboard_snapshot,
    )

    window = str(params.get("window") or "30d")
    refresh_instance_stats_dashboard_snapshot(
        window=window,
        month=params.get("month"),
        tracks_limit=int(params.get("tracks_limit") or 12),
        artists_limit=int(params.get("artists_limit") or 10),
        albums_limit=int(params.get("albums_limit") or 14),
        genres_limit=int(params.get("genres_limit") or 10),
        replay_limit=int(params.get("replay_limit") or 36),
    )
    broadcast_invalidation("history")
    return {"ok": True, "window": window}


def _handle_refresh_collection_insights(
    task_id: str, params: dict, config: dict
) -> dict:
    del task_id, config
    from crate.db.collection_insights_surface import refresh_collection_insights
    from crate.api.cache_events import broadcast_invalidation

    window = str(params.get("window") or "30d")
    refresh_collection_insights(window=window)
    broadcast_invalidation("collection-insights")
    return {"ok": True, "window": window}


def _handle_analyze_album_full(task_id: str, params: dict, config: dict) -> dict:
    """Analyze audio + compute bliss vectors for a single album."""
    artist = params.get("artist", "")
    album_name = params.get("album", "")

    p = TaskProgress(
        phase="audio_analysis",
        phase_count=2,
        item=entity_label(artist=artist, album=album_name),
    )
    emit_progress(task_id, p, force=True)
    analysis_result = _handle_analyze_tracks(
        task_id, {"artist": artist, "album": album_name}, config
    )

    p.phase = "bliss"
    p.phase_index = 1
    p.done = 0
    p.total = 0
    emit_progress(task_id, p, force=True)
    from crate.bliss import analyze_directory, is_available, store_vectors

    bliss_count = 0
    if is_available():
        album_data = get_library_album(artist, album_name)
        if album_data:
            album_path = album_data.get("path", "")
            if album_path and Path(album_path).is_dir():
                vectors = analyze_directory(str(album_path))
                if isinstance(vectors, dict) and vectors:
                    store_vectors(vectors)
                    bliss_count = len(vectors)
    else:
        lib = Path(config["library_path"])

        artist_data = get_library_artist(artist)
        folder = (artist_data.get("folder_name") if artist_data else None) or artist
        artist_dir = lib / folder
        if artist_dir.is_dir():
            vectors = analyze_directory(str(artist_dir)) if is_available() else []
            if isinstance(vectors, dict) and vectors:
                store_vectors(vectors)
                bliss_count = len(vectors)

    emit_task_event(
        task_id,
        "info",
        {
            "message": f"Album analysis complete: {artist} — {album_name} ({analysis_result.get('analyzed', 0)} analyzed, {bliss_count} bliss vectors)",
        },
    )
    return {
        "analyzed": analysis_result.get("analyzed", 0),
        "failed": analysis_result.get("failed", 0),
        "bliss": bliss_count,
    }


def _handle_analyze_tracks(task_id: str, params: dict, config: dict) -> dict:
    """Analyze audio tracks for BPM, key, energy, mood with batched inference."""
    from crate.audio_analysis import PANNS_BATCH_SIZE, analyze_batch, analyze_track

    artist = params.get("artist")
    album_name = params.get("album")

    tracks_to_analyze = []
    if artist and album_name:
        album_data = get_library_album(artist, album_name)
        if album_data:
            tracks = get_library_tracks(album_data["id"])
            tracks_to_analyze = [
                (track["path"], track)
                for track in tracks
                if not track.get("bpm") or track.get("energy") is None
            ]
    elif artist:
        albums = get_library_albums(artist)
        for album in albums:
            tracks = get_library_tracks(album["id"])
            tracks_to_analyze.extend(
                (track["path"], track)
                for track in tracks
                if not track.get("bpm") or track.get("energy") is None
            )
    elif params.get("artists"):
        for artist_name in params["artists"]:
            albums = get_library_albums(artist_name)
            for album in albums:
                tracks = get_library_tracks(album["id"])
                tracks_to_analyze.extend(
                    (track["path"], track)
                    for track in tracks
                    if not track.get("bpm") or track.get("energy") is None
                )
    else:
        all_artists, _total = get_library_artists(per_page=10000)
        need_names = get_artists_needing_analysis()
        need_analysis = [
            artist_row for artist_row in all_artists if artist_row["name"] in need_names
        ]

        if len(need_analysis) > CHUNK_SIZE:
            emit_task_event(
                task_id,
                "info",
                {"message": f"Splitting {len(need_analysis)} artists into chunks..."},
            )
            return _chunk_coordinator(
                task_id, params, config, "analyze_all", _handle_analyze_tracks
            )

        for artist_row in need_analysis:
            albums = get_library_albums(artist_row["name"])
            for album in albums:
                tracks = get_library_tracks(album["id"])
                tracks_to_analyze.extend(
                    (track["path"], track) for track in tracks if not track.get("bpm")
                )

    total = len(tracks_to_analyze)
    analyzed = 0
    failed = 0
    batch_size = PANNS_BATCH_SIZE
    p = TaskProgress(phase="audio_analysis", phase_count=1, total=total)

    for batch_start in range(0, total, batch_size):
        if is_cancelled(task_id):
            break

        batch = tracks_to_analyze[batch_start : batch_start + batch_size]
        batch_paths = [path for path, _track in batch]

        p.done = batch_start
        p.item = entity_label(
            title=str(batch[0][1].get("title") or ""), path=batch[0][0]
        )
        emit_progress(task_id, p)

        try:
            results = analyze_batch(batch_paths)
            for (path, _track), result in zip(batch, results):
                if result.get("bpm") is not None:
                    update_track_analysis(
                        path,
                        bpm=result["bpm"],
                        key=result["key"],
                        scale=result["scale"],
                        energy=result["energy"],
                        mood=result["mood"],
                        danceability=result.get("danceability"),
                        valence=result.get("valence"),
                        acousticness=result.get("acousticness"),
                        instrumentalness=result.get("instrumentalness"),
                        loudness=result.get("loudness"),
                        dynamic_range=result.get("dynamic_range"),
                        spectral_complexity=result.get("spectral_complexity"),
                    )
                    analyzed += 1
                else:
                    failed += 1
        except Exception:
            log.warning(
                "Batch analysis failed for %d tracks", len(batch), exc_info=True
            )
            for path, _track in batch:
                try:
                    result = analyze_track(path)
                    if result.get("bpm") is not None:
                        update_track_analysis(
                            path,
                            bpm=result["bpm"],
                            key=result["key"],
                            scale=result["scale"],
                            energy=result["energy"],
                            mood=result["mood"],
                            danceability=result.get("danceability"),
                            valence=result.get("valence"),
                            acousticness=result.get("acousticness"),
                            instrumentalness=result.get("instrumentalness"),
                            loudness=result.get("loudness"),
                            dynamic_range=result.get("dynamic_range"),
                            spectral_complexity=result.get("spectral_complexity"),
                        )
                        analyzed += 1
                    else:
                        failed += 1
                except Exception:
                    log.warning("Failed to analyze %s", path, exc_info=True)
                    failed += 1

    return {"analyzed": analyzed, "failed": failed, "total": total}


def _chunk_coordinator(
    task_id: str,
    params: dict,
    config: dict,
    chunk_task_type: str,
    chunk_handler: Callable[[str, dict, dict], dict],
    filter_fn: Callable[[Mapping[str, Any]], bool] | None = None,
) -> dict:
    """Fan-out: split artists into chunks, dispatch as parallel sub-tasks, return immediately.

    The coordinator does NOT block waiting for chunks. It dispatches them
    and returns `_delegated=True` so the actor wrapper keeps the parent task
    alive without occupying a worker slot.

    Each chunk, on completion, calls `_try_complete_parent()` to check if
    all siblings are done. The last one to finish runs the post-processing
    callback and marks the parent task as completed.

    This avoids deadlocks regardless of how many Dramatiq workers are available.
    """
    all_artists, total = get_library_artists(per_page=10000)

    if filter_fn:
        all_artists = [artist for artist in all_artists if filter_fn(artist)]
        total = len(all_artists)

    if total == 0:
        return {"chunks": 0, "artists": 0, "message": "Nothing to process"}

    chunks = []
    for index in range(0, total, CHUNK_SIZE):
        chunk_artists = [
            artist["name"] for artist in all_artists[index : index + CHUNK_SIZE]
        ]
        chunks.append(chunk_artists)

    emit_task_event(
        task_id,
        "info",
        {"message": f"Dispatching {total} artists in {len(chunks)} parallel chunks"},
    )

    for index, chunk in enumerate(chunks):
        if is_cancelled(task_id):
            break
        create_task(
            chunk_task_type,
            {"artists": chunk, "chunk_index": index, "total_chunks": len(chunks)},
            parent_task_id=task_id,
        )

    p = TaskProgress(phase="dispatched", phase_count=1, total=len(chunks), done=0)
    p.item = f"0/{len(chunks)} chunks"
    emit_progress(task_id, p)

    return {"_delegated": True, "chunks": len(chunks), "artists": total}


def _try_complete_parent(parent_task_id: str, child_task_type: str = "") -> None:
    """Called by the actor wrapper after a chunk is marked completed.

    Atomically checks if all siblings are done. The last one wins the
    race (via DB-level claim) and runs any post-processing finalization.
    """
    from crate.db.repositories.tasks import check_siblings_complete, update_task

    status = check_siblings_complete(parent_task_id)
    if not status["all_done"]:
        p = TaskProgress(
            phase="processing",
            phase_count=1,
            total=status["total"],
            done=status["completed"] + status["failed"],
            errors=status["failed"],
        )
        p.item = f"{p.done}/{status['total']} chunks"
        emit_progress(parent_task_id, p)
        return

    # All chunks done — run type-specific finalization
    result: dict = {
        "chunks": status["total"],
        "completed": status["completed"],
        "failed": status["failed"],
    }

    finalize_fn = _PARENT_FINALIZERS.get(child_task_type)
    if finalize_fn and status["failed"] == 0:
        try:
            extra = finalize_fn(parent_task_id)
            if extra:
                result.update(extra)
        except Exception:
            log.warning(
                "Finalization failed for parent %s", parent_task_id, exc_info=True
            )
            result["finalization_error"] = True
    elif finalize_fn:
        result["finalization_skipped"] = True

    update_task(parent_task_id, status="completed", result=result)
    emit_task_event(
        parent_task_id,
        "info",
        {
            "message": f"All {status['total']} chunks complete ({status['failed']} failed)"
        },
    )


def _handle_compute_bliss(task_id: str, params: dict, config: dict) -> dict:
    """Fan-out coordinator for bliss computation."""
    from crate.bliss import is_available

    if not is_available():
        return {"error": "crate-cli bliss command not available"}

    if params.get("artists"):
        return _handle_bliss_chunk(task_id, params, config)

    need_bliss_names = get_artists_needing_bliss()

    return _chunk_coordinator(
        task_id,
        params,
        config,
        "compute_bliss",
        _handle_bliss_chunk,
        filter_fn=lambda artist: artist["name"] in need_bliss_names,
    )


def _handle_bliss_chunk(task_id: str, params: dict, config: dict) -> dict:
    """Process a chunk of artists for bliss vectors."""
    from crate.bliss import analyze_directory, store_vectors

    lib = Path(config["library_path"])
    artists = params.get("artists", [])
    analyzed = 0

    p = TaskProgress(phase="bliss", phase_count=1, total=len(artists))

    for index, name in enumerate(artists):
        if is_cancelled(task_id):
            break
        artist = get_library_artist(name)
        folder = (artist.get("folder_name") if artist else None) or name
        artist_dir = lib / folder
        if not artist_dir.is_dir():
            continue

        p.done = index
        p.item = entity_label(artist=name)
        emit_progress(task_id, p)
        vectors = analyze_directory(str(artist_dir))
        if vectors:
            store_vectors(vectors)
            analyzed += len(vectors)

    emit_task_event(
        task_id,
        "info",
        {
            "message": f"Bliss chunk complete: {analyzed} vectors from {len(artists)} artists"
        },
    )
    return {"analyzed": analyzed, "artists": len(artists)}


def _popularity_finalize(parent_task_id: str | None = None) -> dict | None:
    """Post-processing after all popularity chunks complete."""
    del parent_task_id
    from crate.api.cache_events import broadcast_invalidation
    from crate.db.cache_settings import set_setting
    from crate.db.cache_store import delete_cache_prefix
    from crate.popularity import (
        ARTIST_TOP_TRACK_RANKING_VERSION,
        recompute_track_popularity_scores,
    )

    scored = recompute_track_popularity_scores()
    set_setting(
        "artist_top_track_ranking_version",
        ARTIST_TOP_TRACK_RANKING_VERSION,
    )
    for prefix in (
        "listen:artist_top_tracks:v1:",
        "listen:artist_top_tracks:v2:",
        "listen:artist_top_tracks:v3:",
        "listen:artist_page:",
    ):
        delete_cache_prefix(prefix)
    broadcast_invalidation("catalog", "home")
    return {"tracks_scored": scored.get("tracks_scored", 0)}


def _handle_compute_popularity(task_id: str, params: dict, config: dict) -> dict:
    """Fan-out coordinator for popularity fetching.

    Without artists param: dispatches chunks and returns immediately.
    With artists param: processes a single chunk (fan-in handled by actor wrapper).
    """
    if params.get("artists"):
        return _handle_popularity_chunk(task_id, params, config)

    result = _chunk_coordinator(
        task_id, params, config, "compute_popularity", _handle_popularity_chunk
    )
    if result.get("chunks") == 0:
        result.update(_popularity_finalize() or {})
    return result


def _handle_popularity_chunk(task_id: str, params: dict, config: dict) -> dict:
    """Process a chunk of artists for popularity data using threads."""
    import re

    from crate.popularity import (
        _lastfm_get,
        _normalize_popularity,
        _parse_int,
        refresh_artist_track_popularity_signals,
    )

    artists = params.get("artists", [])
    albums_fetched = 0
    lastfm_track_matches = 0
    spotify_track_matches = 0

    p = TaskProgress(phase="popularity", phase_count=1, total=len(artists))

    for index, artist_name in enumerate(artists):
        if is_cancelled(task_id):
            break
        p.done = index
        p.item = entity_label(artist=artist_name)
        emit_progress(task_id, p)

        albums = get_albums_needing_popularity(artist_name)

        for album in albums:
            album_name = album.get("tag_album") or album["name"]
            album_name = re.sub(r"^\d{4}\s*-\s*", "", album_name)
            data = _lastfm_get(
                "album.getinfo", artist=artist_name, album=album_name, autocorrect="1"
            )
            if data and "album" in data:
                info = data["album"]
                listeners = _parse_int(info.get("listeners", 0))
                playcount = _parse_int(info.get("playcount", 0))
                if listeners > 0:
                    _db_update_album_popularity(album["id"], listeners, playcount)
                    albums_fetched += 1
            time.sleep(_POPULARITY_CHUNK_SLEEP_SECONDS)

        refresh_result = refresh_artist_track_popularity_signals(artist_name)
        lastfm_track_matches += int(refresh_result.get("lastfm_matches", 0))
        spotify_track_matches += int(refresh_result.get("spotify_matches", 0))

    try:
        _normalize_popularity(artists)
    except Exception:
        log.debug("Failed to normalize popularity scores", exc_info=True)

    emit_task_event(
        task_id,
        "info",
        {
            "message": (
                f"Popularity chunk complete: {albums_fetched} albums, "
                f"{lastfm_track_matches} Last.fm track matches, "
                f"{spotify_track_matches} Spotify matches from {len(artists)} artists"
            ),
        },
    )
    return {
        "albums_fetched": albums_fetched,
        "lastfm_track_matches": lastfm_track_matches,
        "spotify_track_matches": spotify_track_matches,
        "artists": len(artists),
    }


def _handle_index_genres(task_id: str, params: dict, config: dict) -> dict:
    from crate.genre_indexer import index_all_genres

    p = TaskProgress(phase="indexing_genres", phase_count=1)

    def _genre_progress(data):
        p.done = data.get("done", p.done)
        p.total = data.get("total", p.total)
        p.item = data.get("artist", p.item)
        emit_progress(task_id, p)

    emit_task_event(task_id, "info", {"message": "Indexing genres..."})
    result = index_all_genres(progress_callback=_genre_progress)
    genre_count = result.get("total_genres", 0)
    emit_task_event(
        task_id, "info", {"message": f"Genres indexed: {genre_count} genres"}
    )
    try:
        from crate.api.cache_events import broadcast_invalidation

        broadcast_invalidation("library", "home")
    except Exception:
        log.debug("Failed to broadcast genre index invalidation", exc_info=True)
    return result


def _handle_infer_genre_taxonomy(task_id: str, params: dict, config: dict) -> dict:
    from crate.ai.consumers import resume_action, revalidate_call
    from crate.genre_taxonomy_inference import infer_genre_taxonomy_batch

    ai_call = resume_action(
        "genres.description.generate",
        params.get("ai_acceptance"),
        actor_id=params.get("actor_user_id"),
        job_id=task_id,
    )

    limit = max(
        1,
        min(
            int(params.get("limit") or _DEFAULT_INFER_GENRE_TAXONOMY_LIMIT),
            _MAX_INFER_GENRE_TAXONOMY_LIMIT,
        ),
    )
    focus_slug = (params.get("focus_slug") or "").strip().lower() or None
    aggressive = bool(params.get("aggressive", True))
    include_external = bool(params.get("include_external", True))

    emit_task_event(
        task_id,
        "info",
        {
            "message": "Inferring taxonomy for unmapped genres...",
            "limit": limit,
            "focus_slug": focus_slug,
            "aggressive": aggressive,
            "include_external": include_external,
        },
    )
    p_tax = TaskProgress(phase="infer_taxonomy", phase_count=1, total=limit)

    def _tax_progress(data):
        p_tax.done = data.get("done", p_tax.done)
        p_tax.total = data.get("total", p_tax.total)
        p_tax.item = data.get("genre", p_tax.item)
        emit_progress(task_id, p_tax)

    result = infer_genre_taxonomy_batch(
        limit=limit,
        focus_slug=focus_slug,
        aggressive=aggressive,
        include_external=include_external,
        progress_callback=_tax_progress,
        event_callback=lambda data: emit_task_event(task_id, "info", data),
        ai_call=ai_call,
    )
    revalidate_call(ai_call)
    emit_task_event(
        task_id,
        "info",
        {
            "message": (
                f"Genre taxonomy inference complete: {result.get('mapped', 0)} mapped, "
                f"{result.get('remaining_unmapped', 0)} still unmapped"
            )
        },
    )
    return result


def _handle_rebuild_genre_taxonomy_proposals(
    task_id: str, params: dict, config: dict
) -> dict:
    from crate.ai.consumers import resume_action, revalidate_call
    from crate.genre_taxonomy_proposals import build_genre_taxonomy_rebuild_proposal

    ai_call = resume_action(
        "genres.taxonomy.propose",
        params.get("ai_acceptance"),
        actor_id=params.get("actor_user_id"),
        job_id=task_id,
    )

    alias_limit = max(
        1,
        min(
            int(
                params.get("alias_limit") or _DEFAULT_REBUILD_GENRE_TAXONOMY_ALIAS_LIMIT
            ),
            _MAX_REBUILD_GENRE_TAXONOMY_ALIAS_LIMIT,
        ),
    )
    node_limit = max(
        0,
        min(
            int(params.get("node_limit") or _DEFAULT_REBUILD_GENRE_TAXONOMY_NODE_LIMIT),
            _MAX_REBUILD_GENRE_TAXONOMY_NODE_LIMIT,
        ),
    )
    include_external = bool(params.get("include_external", True))
    aggressive = bool(params.get("aggressive", True))

    emit_task_event(
        task_id,
        "info",
        {
            "message": "Building review-only genre taxonomy rebuild proposal...",
            "alias_limit": alias_limit,
            "node_limit": node_limit,
            "include_external": include_external,
            "aggressive": aggressive,
        },
    )
    p_rebuild = TaskProgress(
        phase="taxonomy_proposal",
        phase_count=2,
        total=alias_limit + node_limit,
    )

    def _proposal_progress(data):
        p_rebuild.phase = data.get("phase", p_rebuild.phase)
        p_rebuild.done = data.get("done", p_rebuild.done)
        p_rebuild.total = data.get("total", p_rebuild.total)
        p_rebuild.item = data.get("item", p_rebuild.item)
        emit_progress(task_id, p_rebuild)

    result = build_genre_taxonomy_rebuild_proposal(
        alias_limit=alias_limit,
        node_limit=node_limit,
        include_external=include_external,
        aggressive=aggressive,
        progress_callback=_proposal_progress,
        event_callback=lambda data: emit_task_event(task_id, "info", data),
        ai_call=ai_call,
    )
    revalidate_call(ai_call)
    summary = result.get("summary") or {}
    emit_task_event(
        task_id,
        "info",
        {
            "message": (
                f"Taxonomy rebuild proposal ready: "
                f"{summary.get('alias_proposals', 0)} alias proposals, "
                f"{summary.get('node_proposals', 0)} node proposals"
            ),
            "summary": summary,
        },
    )
    return result


def _handle_enrich_genre_descriptions(task_id: str, params: dict, config: dict) -> dict:
    from crate.genre_descriptions import enrich_genre_descriptions_batch

    limit = max(
        1,
        min(
            int(params.get("limit") or _DEFAULT_ENRICH_GENRE_DESCRIPTIONS_LIMIT),
            _MAX_ENRICH_GENRE_DESCRIPTIONS_LIMIT,
        ),
    )
    focus_slug = (params.get("focus_slug") or "").strip().lower() or None
    force = bool(params.get("force", False))

    emit_task_event(
        task_id,
        "info",
        {
            "message": "Enriching genre descriptions from Wikidata...",
            "limit": limit,
            "focus_slug": focus_slug,
            "force": force,
        },
    )
    p_desc = TaskProgress(phase="genre_descriptions", phase_count=1, total=limit)

    def _desc_progress(data):
        p_desc.done = data.get("done", p_desc.done)
        p_desc.total = data.get("total", p_desc.total)
        p_desc.item = data.get("genre", p_desc.item)
        emit_progress(task_id, p_desc)

    result = enrich_genre_descriptions_batch(
        limit=limit,
        focus_slug=focus_slug,
        force=force,
        progress_callback=_desc_progress,
        event_callback=lambda data: emit_task_event(task_id, "info", data),
    )
    emit_task_event(
        task_id,
        "info",
        {
            "message": (
                f"Genre description enrichment complete: {result.get('updated', 0)} updated, "
                f"{result.get('remaining_without_external', 0)} still without external description"
            )
        },
    )
    return result


def _handle_sync_musicbrainz_genre_graph(
    task_id: str, params: dict, config: dict
) -> dict:
    from crate.genre_descriptions import sync_musicbrainz_genre_graph_batch

    limit = max(
        1,
        min(
            int(params.get("limit") or _DEFAULT_SYNC_MB_GENRE_GRAPH_LIMIT),
            _MAX_SYNC_MB_GENRE_GRAPH_LIMIT,
        ),
    )
    focus_slug = (params.get("focus_slug") or "").strip().lower() or None
    force = bool(params.get("force", False))

    emit_task_event(
        task_id,
        "info",
        {
            "message": "Syncing MusicBrainz genre relationships...",
            "limit": limit,
            "focus_slug": focus_slug,
            "force": force,
        },
    )
    p_mbg = TaskProgress(phase="mb_genre_graph", phase_count=1, total=limit)

    def _mbg_progress(data):
        p_mbg.done = data.get("done", p_mbg.done)
        p_mbg.total = data.get("total", p_mbg.total)
        p_mbg.item = data.get("genre", p_mbg.item)
        emit_progress(task_id, p_mbg)

    result = sync_musicbrainz_genre_graph_batch(
        limit=limit,
        focus_slug=focus_slug,
        force=force,
        progress_callback=_mbg_progress,
        event_callback=lambda data: emit_task_event(task_id, "info", data),
    )
    emit_task_event(
        task_id,
        "info",
        {
            "message": (
                f"MusicBrainz genre graph sync complete: {result.get('edges_synced', 0)} edges, "
                f"{result.get('matched_musicbrainz', 0)} genres matched"
            )
        },
    )
    return result


def _handle_cleanup_invalid_genre_taxonomy(
    task_id: str, params: dict, config: dict
) -> dict:
    emit_task_event(
        task_id, "info", {"message": "Removing invalid MusicBrainz taxonomy nodes..."}
    )
    result = cleanup_invalid_genre_taxonomy_nodes(dry_run=False)
    p = TaskProgress(
        phase="cleanup",
        phase_count=1,
        done=result.get("deleted_count", 0),
        total=result.get("invalid_count", 0),
    )
    emit_progress(task_id, p, force=True)
    emit_task_event(
        task_id,
        "info",
        {
            "message": (
                f"Genre taxonomy cleanup complete: {result.get('deleted_count', 0)} invalid nodes removed, "
                f"{result.get('edge_count', 0)} dangling edges cleared"
            )
        },
    )
    return result


def _handle_requeue_analysis(task_id: str, params: dict, config: dict) -> dict:
    """Reset analysis/bliss state to 'pending' so background daemons re-process tracks.
    Accepts: artist, album (name), album_id, track_id, or scope='all'."""
    emit_task_event(task_id, "info", {"message": "Requeuing tracks for re-analysis..."})
    scope = params.get("scope")
    artist = params.get("artist")
    album_name = params.get("album") or params.get("album_folder")
    album_id = params.get("album_id")
    track_id = params.get("track_id")
    what = params.get("what", "both")  # 'analysis', 'bliss', or 'both'

    cols = []
    pipelines = []
    if what in ("analysis", "both"):
        cols.append("analysis_state = 'pending'")
        pipelines.append("analysis")
    if what in ("bliss", "both"):
        cols.append("bliss_state = 'pending'")
        pipelines.append("bliss")
    if not cols:
        return {"requeued": 0}

    set_clause = ", ".join(cols)

    count = requeue_tracks(
        set_clause,
        track_id=track_id,
        album_id=album_id,
        artist=artist,
        album_name=album_name,
        scope=scope,
        pipelines=pipelines,
    )

    if count == 0 and not track_id and not album_id and not artist and scope != "all":
        return {"requeued": 0, "error": "No scope specified"}

    log.info(
        "Requeued %d tracks for %s (scope: %s)",
        count,
        what,
        track_id or album_id or artist or scope,
    )
    emit_task_event(task_id, "info", {"message": f"Requeued {count} tracks for {what}"})
    return {"requeued": count, "what": what}


def _handle_backfill_track_audio_fingerprints(
    task_id: str, params: dict, config: dict
) -> dict:
    limit = max(
        1,
        min(
            int(params.get("limit") or _DEFAULT_BACKFILL_FINGERPRINT_LIMIT),
            _MAX_BACKFILL_FINGERPRINT_LIMIT,
        ),
    )
    tracks = list_tracks_missing_audio_fingerprints(
        limit=limit,
        track_id=int(params["track_id"]) if params.get("track_id") else None,
        album_id=int(params["album_id"]) if params.get("album_id") else None,
        artist=params.get("artist"),
        album=params.get("album"),
    )
    total = len(tracks)
    processed = 0
    fingerprinted = 0
    failed = 0

    emit_task_event(
        task_id,
        "info",
        {
            "message": "Backfilling track audio fingerprints...",
            "limit": limit,
            "selected": total,
        },
    )
    progress = TaskProgress(phase="fingerprints", phase_count=1, total=total)
    emit_progress(task_id, progress, force=True)

    from crate.resource_governor import wait_while_pressured

    for index, track in enumerate(tracks, start=1):
        if is_cancelled(task_id):
            emit_task_event(
                task_id, "warning", {"message": "Fingerprint backfill cancelled"}
            )
            break

        progress.done = index - 1
        progress.item = entity_label(
            artist=track.get("artist", ""),
            album=track.get("album", ""),
            title=track.get("title", ""),
            path=track.get("path", ""),
        )
        emit_progress(task_id, progress)

        if not wait_while_pressured(
            label="track audio fingerprint",
            task_type="backfill_track_audio_fingerprints",
            is_cancelled_fn=is_cancelled,
            task_id=task_id,
            params=params,
            emit_event_fn=emit_task_event,
            max_sleep_seconds=_WAIT_WHILE_PRESSURED_MAX_SLEEP_SECONDS,
        ):
            break

        fingerprint_payload = compute_audio_fingerprint_with_source(track["path"])
        processed += 1
        if fingerprint_payload is None:
            failed += 1
            continue

        fingerprint, fingerprint_source = fingerprint_payload
        store_track_audio_fingerprint(
            int(track["id"]),
            fingerprint=fingerprint,
            fingerprint_source=fingerprint_source,
        )
        fingerprinted += 1

    progress.done = processed
    emit_progress(task_id, progress, force=True)
    emit_task_event(
        task_id,
        "info",
        {
            "message": (
                f"Track fingerprint backfill complete: {fingerprinted} stored, "
                f"{failed} failed, {processed} processed"
            )
        },
    )
    return {
        "processed": processed,
        "fingerprinted": fingerprinted,
        "failed": failed,
        "remaining": max(total - processed, 0),
    }


def _invalidate_refinements(track_entity_uid: str) -> None:
    """Drop the AI refinements of the track's previous profile revision (SM4).

    Their keys already miss with the new revision; this frees the rows. A
    failure here must not fail the profile, which is stored.
    """
    try:
        invalidate_for_tracks([track_entity_uid])
    except Exception:
        log.warning("Smart Mix refinement invalidation failed", exc_info=True)


def _handle_compute_smart_mix_profile(task_id: str, params: dict, config: dict) -> dict:
    del config
    track = resolve_smart_mix_track(
        track_id=int(params["track_id"]) if params.get("track_id") else None,
        track_entity_uid=params.get("track_entity_uid"),
    )
    if track is None:
        return {"error": "Smart Mix track not found"}

    track_id = int(track["id"])
    path = str(track["path"])
    claim_token = params.get("claim_token")
    # The model signals are stamped with when the file was read (SM3-D16).
    read_at = datetime.now(UTC)
    capture = capture_smart_mix_source(track_id, path, claim_token=claim_token)
    source_revision = capture.source_revision
    signals = _stored_signals(track_id, source_revision)
    beats = _smart_mix_beats(path, track_id, source_revision, signals, read_at)
    try:
        from crate.audio_analysis import analyze_mix_profile

        draft = analyze_mix_profile(path, beats)
    except Exception as exc:
        record_smart_mix_failure(track_id, path, str(exc), claim_token=claim_token)
        log.warning("Smart Mix analysis failed for %s", path, exc_info=True)
        _refresh_live_coverage()
        return {
            "error": f"Smart Mix analysis failed: {exc}",
            "track_id": track_id,
        }

    # Voice per phrase (SM3-D13); a voice failure leaves the draft as it was.
    from crate.smart_mix.vocals import VoiceWindowBytes, add_vocal_presence

    def keep_voice(windows: VoiceWindowBytes) -> None:
        if _source_unchanged(path, source_revision, "voice windows"):
            store_track_mix_voice(
                track_id,
                source_revision,
                detector=windows.detector,
                hop_ms=windows.hop_ms,
                scores=windows.scores,
                updated_at=read_at,
            )

    draft = add_vocal_presence(
        draft, path, stored=_stored_voice(signals), keep=keep_voice
    )

    try:
        outcome = publish_smart_mix_profile(capture, draft)
    except Exception as exc:
        record_smart_mix_failure(track_id, path, str(exc), claim_token=claim_token)
        log.warning("Smart Mix profile publication failed for %s", path, exc_info=True)
        _refresh_live_coverage()
        return {
            "error": f"Smart Mix profile publication failed: {exc}",
            "track_id": track_id,
        }
    stored = outcome is SmartMixPublication.PUBLISHED
    if stored and track.get("entity_uid"):
        _invalidate_refinements(str(track["entity_uid"]))
    _refresh_live_coverage()
    if stored:
        emit_task_event(
            task_id,
            "info",
            {
                "message": "Smart Mix profile ready",
                "track_id": track_id,
                "quality": str(draft.quality),
            },
        )
    return {
        "track_id": track_id,
        "stored": stored,
        "outcome": str(outcome),
        "quality": str(draft.quality),
    }


def _stored_signals(track_id: int, source_revision: str) -> TrackMixSignals | None:
    """The model outputs stored for this file (SM3-D16), or None.

    Signals of another source revision describe another audio and are never reused.
    A failed lookup only costs running the models again.
    """
    try:
        signals = get_track_mix_signals(track_id)
    except Exception:
        log.warning(
            "Smart Mix could not read the stored signals of track %s; the models run "
            "again",
            track_id,
            exc_info=True,
        )
        return None
    if signals is None or signals.source_revision != source_revision:
        return None
    return signals


def _source_unchanged(path: str, source_revision: str, signals: str) -> bool:
    """Whether the file is still the one the task captured.

    The models read the file after the capture; if it was replaced since, their
    outputs may describe the new audio, so they are stored under neither revision.
    """
    if smart_mix_source_revision(path) == source_revision:
        return True
    log.warning(
        "Smart Mix did not store the %s of %s: the file changed during the task",
        signals,
        path,
    )
    return False


def _smart_mix_beats(
    path: str,
    track_id: int,
    source_revision: str,
    signals: TrackMixSignals | None,
    read_at: datetime,
):
    """Beats and downbeats from Beat This! (SM3-D14), or None: without them the
    analysis keeps its own beat tracker, so a model failure never fails the profile.

    Beats stored for this file by the current tracker are reused without running the
    model (SM3-D16), except bars of three madmom never checked: they predate the meter
    arbiter and run again. The model's beats are stored, stamped with ``read_at``,
    while the file is still the captured one, and a failure to store them only logs. A
    track the model gives no beats stores nothing.
    """
    from crate.smart_mix.beat_model import (
        BeatTrack,
        beat_tracker_name,
        track_file_beats,
    )

    tracker = beat_tracker_name()
    if (
        signals is not None
        and signals.beat_tracker == tracker
        and signals.beats_ms
        and not (signals.beats_per_bar == 3 and signals.meter_arbiter is None)
    ):
        return BeatTrack(
            tracker=tracker,
            beats_ms=signals.beats_ms,
            downbeats_ms=signals.downbeats_ms or (),
            beats_per_bar=signals.beats_per_bar,
            meter_margin=signals.meter_margin,
            meter_arbiter=signals.meter_arbiter,
        )
    try:
        beats = track_file_beats(path)
    except Exception:
        log.warning(
            "Beat This! failed for %s; the analysis keeps its own beat tracker",
            path,
            exc_info=True,
        )
        return None
    if beats is None:
        return None
    if not _source_unchanged(path, source_revision, "Beat This! beats"):
        return beats
    try:
        store_track_mix_beats(
            track_id,
            source_revision,
            tracker=beats.tracker,
            beats_ms=beats.beats_ms,
            downbeats_ms=beats.downbeats_ms,
            beats_per_bar=beats.beats_per_bar,
            meter_margin=beats.meter_margin,
            meter_arbiter=beats.meter_arbiter,
            updated_at=read_at,
        )
    except Exception:
        log.warning(
            "Smart Mix could not store the Beat This! beats of %s; the profile goes on",
            path,
            exc_info=True,
        )
    return beats


def _beat_model_available() -> bool:
    from crate.smart_mix import beat_model

    return beat_model.beat_model_available()


def _stored_voice(signals: TrackMixSignals | None):
    """The voice windows stored for this file, whatever their detector, or None."""
    from crate.smart_mix.vocals import VoiceWindowBytes

    if (
        signals is None
        or signals.vocal_detector is None
        or signals.voice_hop_ms is None
        or signals.voice_scores is None
    ):
        return None
    return VoiceWindowBytes(
        detector=signals.vocal_detector,
        hop_ms=signals.voice_hop_ms,
        scores=signals.voice_scores,
    )


def _refresh_live_coverage() -> None:
    try:
        refresh_live_smart_mix_coverage()
    except Exception:
        log.warning("Smart Mix coverage refresh failed", exc_info=True)


def _handle_backfill_smart_mix_profiles(
    task_id: str, params: dict, config: dict
) -> dict:
    from crate.resource_governor import record_decision, should_defer_task

    campaign = get_smart_mix_campaign()
    if not _smart_mix_campaign_running(campaign):
        return {"claimed": 0, "queued": 0, "control": _campaign_control(campaign)}
    # The actor asked the governor just before; if it has changed its mind
    # since, wait in the queue like the actor would rather than in this process.
    decision = should_defer_task("backfill_smart_mix_profiles", params)
    if not decision.allowed:
        record_decision(
            decision, task_type="backfill_smart_mix_profiles", source="task_loop"
        )
        return run_again_later(
            min(
                max(1, decision.defer_seconds),
                _WAIT_WHILE_PRESSURED_MAX_SLEEP_SECONDS,
            ),
            progress=f"Deferred by resource governor: {decision.reason}",
        )

    # Smart Mix playlists go first (STEM-D2): while one has a track to separate, the
    # coordinator claims nothing and makes sure the separation runs. Analyses already
    # accepted finish; the backfill resumes once the playlists' work is done.
    from crate.worker_handlers import smart_mix_stems

    if smart_mix_stems.playlist_stem_work_pending(config.get("library_path")):
        smart_mix_stems.wake_stem_task()
        return run_again_later(
            smart_mix_stems.BACKFILL_WAIT_SECONDS,
            progress="Waiting for the stems of Smart Mix playlists",
        )

    # Only the claims of this backfill count as in flight; imports and manual
    # reanalyses never take a backfill claim. The night window sets how many may
    # be in flight. A change of window, or of the settings, applies to the next
    # claim; analyses already accepted keep running. While the limit is reached
    # the coordinator goes back to the queue, so it never holds a worker process
    # that a child could use.
    window = backfill_window_limit(campaign, now=_now())
    in_flight = count_smart_mix_in_flight()
    if in_flight >= window.limit:
        return run_again_later(
            _smart_mix_backfill_poll_seconds(),
            progress=(
                f"Waiting for a free slot: {in_flight} of {window.limit} "
                f"in flight ({window.window})"
            ),
        )

    batch_size = max(1, min(int(campaign.get("batch_size") or 25), 100))
    max_attempts = int(campaign.get("max_attempts") or 3)

    offline_ids = [
        int(track_id)
        for track_id in (params.get("offline_track_ids") or [])[:batch_size]
        if track_id
    ]
    from crate.crate_cli import has_subcommands, is_available

    model_available = _beat_model_available()
    # The service loop's wake-up reads it: a setup without the model never reopens
    # its campaign by itself.
    record_smart_mix_model_availability(model_available)
    claimed = claim_smart_mix_backfill_batch(
        limit=min(batch_size, window.limit - in_flight),
        max_in_flight=window.limit,
        offline_track_ids=offline_ids,
        max_attempts=max_attempts,
        claimed_by=f"task:{task_id}",
        promote_python_profiles=is_available() and has_subcommands(),
        # Profiles at the target on the analyzer's own beats (new imports, library
        # reanalyses) get Beat This!'s when this worker can run it.
        upgrade_own_tracker=model_available,
    )
    queued = 0
    released: list[int] = []
    from crate.db.repositories.tasks import create_task_dedup

    for track in claimed:
        track_id = int(track["id"])
        child_id = create_task_dedup(
            "compute_smart_mix_profile",
            {
                "track_id": track_id,
                "track_entity_uid": track.get("entity_uid"),
                "claim_token": track.get("claim_token"),
            },
            dedup_key=smart_mix_profile_dedup_key(track_id),
        )
        if child_id:
            queued += 1
        else:
            released.append(track_id)
    if released:
        release_smart_mix_claims(released)

    # The claim counts again under its lock, so an empty claim can also mean
    # another coordinator took the free slots; only nothing in flight ends it.
    # With analyses still running, the coordinator waits for them rather than
    # chaining passes, and coverage refreshes that would change nothing, until
    # they finish.
    if not claimed:
        in_flight = count_smart_mix_in_flight()
        if in_flight == 0:
            _refresh_pass_coverage(refresh_smart_mix_coverage, max_attempts)
            complete_smart_mix_campaign()
            return {"claimed": 0, "queued": 0, "completed": True}
        return run_again_later(
            _smart_mix_backfill_poll_seconds(),
            progress=f"Waiting for the {in_flight} analyses in flight to finish",
        )
    # The coordinator has no retries, so the next pass is queued first: a pass
    # that failed before queueing it would stop the backfill for good.
    next_task_id = queue_next_smart_mix_batch(batches=1, claimed=len(claimed))
    _refresh_pass_coverage(refresh_smart_mix_coverage_after_pass, max_attempts)
    return {
        "claimed": len(claimed),
        "queued": queued,
        "released": len(released),
        "window": window.window,
        "limit": window.limit,
        "next_task_id": next_task_id,
    }


def _refresh_pass_coverage(refresh: Callable[..., Any], max_attempts: int) -> None:
    """Refresh the coverage read model without ever failing the pass.

    The coverage only feeds Admin; the next pass, a finished analysis or the
    refresh Admin can request brings it up to date again.
    """
    try:
        refresh(max_attempts=max_attempts)
    except Exception:
        log.warning(
            "Smart Mix coverage refresh failed; the backfill pass carries on",
            exc_info=True,
        )


def _smart_mix_backfill_poll_seconds() -> int:
    """How long a waiting coordinator stays in the queue before it checks again.

    As long as the slots have stayed as they are: 3 s right after a claim or a
    finished analysis, then about double each time while nothing changes, up to
    10 s. Each check is a whole actor cycle, so a long analysis or a child the
    governor defers no longer costs one every 3 s.
    """
    since_change = seconds_since_smart_mix_change()
    if since_change is None:
        return _SMART_MIX_BACKFILL_MAX_POLL_SECONDS
    return round(
        min(
            _SMART_MIX_BACKFILL_MAX_POLL_SECONDS,
            max(_SMART_MIX_BACKFILL_POLL_SECONDS, since_change),
        )
    )


def _smart_mix_campaign_running(campaign: dict | None) -> TypeGuard[dict]:
    # A campaign of another analyzer or schema (left running across a deploy) never
    # claims for this one; an operator starts a campaign for the current target.
    return (
        campaign is not None
        and campaign.get("status") == "running"
        and campaign_targets_current(campaign)
    )


def _campaign_control(campaign: dict | None) -> str:
    if not campaign:
        return "idle"
    if not campaign_targets_current(campaign):
        return "superseded"
    return str(campaign.get("status"))


def _handle_refresh_smart_mix_coverage(
    task_id: str, params: dict, config: dict
) -> dict:
    del task_id, config
    campaign = get_smart_mix_campaign() or {}
    snapshot = refresh_smart_mix_coverage(
        max_attempts=int(
            params.get("max_attempts") or campaign.get("max_attempts") or 3
        )
    )
    return {"total_tracks": snapshot["total_tracks"]}


# Populate finalizers now that handler functions are defined
register_parent_finalizer("compute_popularity", _popularity_finalize)


def _handle_refresh_dirty_listening_stats(
    task_id: str, params: dict, config: dict
) -> dict:
    from crate.db.repositories.user_library_aggregate_runner import (
        schedule_dirty_listening_refreshes,
    )

    user_ids = schedule_dirty_listening_refreshes()
    return {"ok": True, "users": len(user_ids)}


ANALYSIS_TASK_HANDLERS: dict[str, TaskHandler] = {
    "compute_analytics": _handle_compute_analytics,
    "refresh_user_listening_stats": _handle_refresh_user_listening_stats,
    "refresh_dirty_listening_stats": _handle_refresh_dirty_listening_stats,
    "rebuild_instance_listening_days": _handle_rebuild_instance_listening_days,
    "backfill_instance_listening_rollups": _handle_backfill_instance_listening_rollups,
    "refresh_home_discovery_snapshot": _handle_refresh_home_discovery_snapshot,
    "refresh_user_stats_dashboard_snapshot": _handle_refresh_user_stats_dashboard_snapshot,
    "refresh_instance_stats_dashboard_snapshot": _handle_refresh_instance_stats_dashboard_snapshot,
    "refresh_collection_insights": _handle_refresh_collection_insights,
    "index_genres": _handle_index_genres,
    "infer_genre_taxonomy": _handle_infer_genre_taxonomy,
    "rebuild_genre_taxonomy_proposals": _handle_rebuild_genre_taxonomy_proposals,
    "enrich_genre_descriptions": _handle_enrich_genre_descriptions,
    "sync_musicbrainz_genre_graph": _handle_sync_musicbrainz_genre_graph,
    "cleanup_invalid_genre_taxonomy": _handle_cleanup_invalid_genre_taxonomy,
    "compute_popularity": _handle_compute_popularity,
    "compute_smart_mix_profile": _handle_compute_smart_mix_profile,
    "backfill_smart_mix_profiles": _handle_backfill_smart_mix_profiles,
    "refresh_smart_mix_coverage": _handle_refresh_smart_mix_coverage,
    "backfill_track_audio_fingerprints": _handle_backfill_track_audio_fingerprints,
    # Re-analysis: just resets state, background daemons pick up the work
    "analyze_tracks": _handle_requeue_analysis,
    "analyze_all": _handle_requeue_analysis,
    "analyze_album_full": _handle_requeue_analysis,
    "compute_bliss": _handle_requeue_analysis,
}
