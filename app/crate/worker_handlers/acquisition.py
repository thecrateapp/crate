import glob
import logging
import re
import shutil
import time
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse

from crate.agent_diagnostics import DiagnosticError
from crate.acquisition_tasks import (
    build_tidal_download_params,
    tidal_download_dedup_key,
)
from crate.audio import get_audio_files, read_tags
from crate.db.cache_settings import get_setting
from crate.db.cache_store import delete_cache, get_cache, set_cache
from crate.db.domain_events import append_domain_event
from crate.db.events import emit_task_event
from crate.db.jobs.acquisition import (
    get_due_prereleases,
    mark_artist_new_releases_checked,
    set_new_release_tidal_source,
    update_artist_latest_release_date,
)
from crate.db.repositories.library import (
    delete_quarantined_album,
    get_library_album,
    get_library_album_by_id,
    get_library_artist,
    get_library_artists,
    get_library_tracks,
    quarantine_album,
    unquarantine_album,
)
from crate.db.queries.browse import find_album_row
from crate.db.repositories.library_contributions import record_album_contribution
from crate.db.releases import (
    clear_new_release_preview_source_url,
    mark_release_downloaded,
    mark_release_downloading,
    merge_new_release_preview_tracks,
    upsert_new_release,
)
from crate.db.repositories.tasks import (
    create_task_dedup,
    find_active_task_by_type_params,
)
from crate.db.tidal import (
    add_tidal_download,
    get_tidal_download,
    has_new_release_preview_download,
    update_tidal_download,
)


from crate.db.repositories.user_library import follow_artist, like_track, save_album
from crate.task_progress import (
    TaskProgress,
    emit_progress,
    emit_item_event,
    entity_label,
)
from crate.storage_import import (
    ManagedTrackPlacement,
    infer_album_identity,
    install_managed_track,
    resolve_import_album_target,
    resolve_managed_track_destination,
)
from crate.storage_layout import (
    UnsafeMutationPathError,
    ensure_within_roots,
    upload_staging_root,
)
from crate.worker_handlers import (
    TaskHandler,
    is_cancelled,
    run_again_later,
    start_scan,
)

log = logging.getLogger(__name__)

# Incomplete batch downloads are set aside here, under the downloads root.
_DISCOGRAPHY_FAILED_DIR = "_discography_failed"

SOULSEEK_AUDIO_EXTENSIONS = frozenset(
    {
        ".flac",
        ".mp3",
        ".m4a",
        ".ogg",
        ".opus",
        ".wav",
        ".aac",
        ".alac",
        ".aiff",
        ".ape",
        ".wma",
    }
)


def _coerce_moved_count(value: object) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else 0
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0


NEW_RELEASE_SCAN_TTL = timedelta(hours=12)
# check_new_releases asks MusicBrainz about every artist. It works through
# them in batches of at most this long and then gives its worker back with
# run_again_later, so queued maintenance work runs between batches. Artists
# already checked in the current run are skipped through their
# new_releases_checked_at, which is the cursor.
NEW_RELEASE_BATCH_SECONDS = 600
NEW_RELEASE_CONTINUE_SECONDS = 1.0
# While MusicBrainz is in its shared cooldown the run waits this long without
# marking any artist as checked, instead of spending the cycle on failures.
NEW_RELEASE_MUSICBRAINZ_RETRY_SECONDS = 300
NEW_RELEASE_RUN_TTL_SECONDS = 3 * 86400
PRERELEASE_PROMOTION_LOOKBACK_DAYS = 60
PRERELEASE_PROMOTION_MAX_DOWNLOADS = 10
PRERELEASE_PROMOTION_MAX_LOOKUPS = 10
PRERELEASE_PROMOTION_CURSOR_KEY = "new_releases:promotion_cursor"


def _emit_acquisition_domain_event(
    event_type: str,
    *,
    task_id: str,
    source: str,
    entity_type: str,
    artist: str = "",
    album: str = "",
    path: str = "",
    moved: int = 0,
    payload: dict | None = None,
) -> None:
    body = {
        "task_id": task_id,
        "source": source,
        "entity_type": entity_type,
        "artist": artist,
        "album": album,
        "path": path,
        "moved": moved,
    }
    if payload:
        body.update(payload)
    append_domain_event(
        event_type,
        body,
        scope="library.acquisition",
        subject_key=artist or album or task_id,
    )


def _broadcast_release_cache_invalidation(artist_name: str) -> None:
    try:
        from crate.api.cache_events import broadcast_invalidation

        scopes = ["library", "upcoming", "home"]
        artist_row = get_library_artist(artist_name)
        if artist_row and artist_row.get("id"):
            scopes.append(f"artist:{artist_row['id']}")
        broadcast_invalidation(*dict.fromkeys(scopes))
    except Exception:
        log.debug("Failed to broadcast release cache invalidation", exc_info=True)


def _sanitize_import_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]', "", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned or "Unknown"


def _normalize_artist_folder_key(name: str) -> str:
    return re.sub(r"^[.\s]+", "", (name or "").strip()).casefold()


def _safe_artist_folder_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]', "", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = re.sub(r"^[.\s]+", "", cleaned)
    cleaned = cleaned.rstrip(" .")
    return cleaned or "Unknown Artist"


def _resolve_library_artist_folder_name(
    lib: Path, preferred_artist: str = "", staged_artist: str = ""
) -> str:
    candidates = [
        preferred_artist,
        staged_artist,
        _safe_artist_folder_name(preferred_artist),
        _safe_artist_folder_name(staged_artist),
    ]
    seen: set[str] = set()
    filtered_candidates: list[str] = []
    for candidate in candidates:
        if not candidate:
            continue
        key = candidate.casefold()
        if key in seen:
            continue
        seen.add(key)
        filtered_candidates.append(candidate)

    existing_dirs = [d.name for d in lib.iterdir() if d.is_dir()]
    existing_by_exact: dict[str, str] = {}
    existing_by_normalized: dict[str, str] = {}
    for name in existing_dirs:
        exact_key = name.casefold()
        normalized_key = _normalize_artist_folder_key(name)
        current_exact = existing_by_exact.get(exact_key)
        current_normalized = existing_by_normalized.get(normalized_key)
        if current_exact is None or (
            current_exact.startswith(".") and not name.startswith(".")
        ):
            existing_by_exact[exact_key] = name
        if current_normalized is None or (
            current_normalized.startswith(".") and not name.startswith(".")
        ):
            existing_by_normalized[normalized_key] = name

    for candidate in filtered_candidates:
        exact = existing_by_exact.get(candidate.casefold())
        if exact:
            return exact
    for candidate in filtered_candidates:
        normalized = existing_by_normalized.get(_normalize_artist_folder_key(candidate))
        if normalized:
            return normalized

    for candidate in filtered_candidates:
        existing = get_library_artist(candidate)
        if existing and existing.get("folder_name"):
            return str(existing["folder_name"])

    return _safe_artist_folder_name(preferred_artist or staged_artist)


def _resolve_tidal_preferred_artist_name(
    url: str, params: dict, download_id: int | None
) -> str:
    if params.get("artist"):
        return params["artist"]

    row = get_tidal_download(download_id) if download_id else None
    content_type = (
        params.get("content_type") or (row or {}).get("content_type") or ""
    ).lower()

    if row and row.get("artist"):
        return row["artist"]
    if content_type == "artist":
        if row and row.get("title"):
            return row["title"]
        if params.get("album"):
            return params["album"]
    if "/artist/" in url and row and row.get("title"):
        return row["title"]
    return ""


def _align_tidal_staged_artist_dirs(
    processing_path: str, lib: Path, preferred_artist: str
) -> list[str]:
    processing_root = Path(processing_path)
    if not processing_root.is_dir():
        return []

    artist_dirs = [p for p in processing_root.iterdir() if p.is_dir()]
    if not artist_dirs:
        return []

    if preferred_artist and len(artist_dirs) == 1:
        current_dir = artist_dirs[0]
        target_name = _resolve_library_artist_folder_name(
            lib, preferred_artist, current_dir.name
        )
        if current_dir.name != target_name:
            target_dir = processing_root / target_name
            ensure_within_roots(target_dir, (processing_root,))
            if not target_dir.exists():
                current_dir.rename(target_dir)
                artist_dirs = [target_dir]
            else:
                for child in list(current_dir.iterdir()):
                    shutil.move(str(child), str(target_dir / child.name))
                try:
                    current_dir.rmdir()
                except OSError:
                    pass
                artist_dirs = [target_dir]

    return [p.name for p in artist_dirs]


def _find_album_dirs_recursive(root: Path, extensions: set[str]) -> list[Path]:
    album_dirs: list[Path] = []
    seen: set[str] = set()
    for directory in sorted([root, *root.rglob("*")]):
        if not directory.is_dir():
            continue
        tracks = get_audio_files(directory, list(extensions))
        if not tracks:
            continue
        key = str(directory.resolve())
        if key not in seen:
            seen.add(key)
            album_dirs.append(directory)
    return album_dirs


def _uploaded_album_already_in_library(album_dir: Path) -> dict | None:
    artist, album = _uploaded_album_identity(album_dir)
    if not artist or not album:
        return None
    existing = find_album_row(artist, album)
    if not existing:
        return None
    return {
        "artist": artist,
        "album": album,
        "album_id": existing.get("id"),
        "path": existing.get("path"),
    }


def _uploaded_album_identity(album_dir: Path) -> tuple[str, str]:
    artist, album = infer_album_identity(album_dir)
    return artist.strip(), album.strip()


def _uploaded_album_identity_key(artist: str, album: str) -> tuple[str, str]:
    return artist.casefold(), album.casefold()


def _safe_extract_zip(zip_path: Path, dest_dir: Path):
    with zipfile.ZipFile(zip_path, "r") as archive:
        for member in archive.infolist():
            try:
                ensure_within_roots(
                    dest_dir / member.filename, (dest_dir,), allow_root=True
                )
            except UnsafeMutationPathError as error:
                raise ValueError(f"Unsafe zip entry: {member.filename}") from error
        archive.extractall(dest_dir)


def _group_loose_audio_files(
    raw_dir: Path, grouped_dir: Path, extensions: set[str]
) -> int:
    moved = 0
    grouped_dir.mkdir(parents=True, exist_ok=True)
    for file_path in sorted(raw_dir.iterdir()):
        if not file_path.is_file() or file_path.suffix.lower() not in extensions:
            continue
        tags = read_tags(file_path)
        artist = _sanitize_import_name(
            tags.get("albumartist") or tags.get("artist") or "Unknown Artist"
        )
        album = _sanitize_import_name(tags.get("album") or "Singles")
        target_dir = grouped_dir / artist / album
        target_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(file_path), str(target_dir / file_path.name))
        moved += 1
    return moved


def _seed_uploaded_library(user_id: int | None, imported_albums: list[dict]):
    if not user_id:
        return

    seen_artists: set[str] = set()
    seen_album_ids: set[int] = set()
    seen_track_ids: set[int] = set()

    for item in imported_albums:
        artist = item.get("artist") or ""
        album = item.get("album") or ""
        if artist and artist not in seen_artists:
            follow_artist(user_id, artist)
            seen_artists.add(artist)

        if not artist or not album:
            continue

        album_row = get_library_album(artist, album)
        if not album_row:
            album_id = item.get("album_id")
            if album_id:
                album_row = get_library_album_by_id(int(album_id))
        if not album_row:
            continue

        album_id = album_row["id"]
        if album_id not in seen_album_ids:
            save_album(user_id, album_id)
            seen_album_ids.add(album_id)

        for track in get_library_tracks(album_id):
            track_id = track.get("id")
            if track_id and track_id not in seen_track_ids:
                like_track(user_id, track_id=track_id)
                seen_track_ids.add(track_id)


def _record_uploaded_library_contributions(
    *,
    user_id: int | None,
    source: str,
    source_ref: str,
    imported_albums: list[dict],
) -> list[dict]:
    if not user_id:
        return []

    contributions: list[dict] = []
    for item in imported_albums:
        artist = str(item.get("artist") or "").strip()
        album = str(item.get("album") or "").strip()
        if not artist or not album:
            continue
        album_row = get_library_album(artist, album)
        if not album_row:
            continue
        tracks = get_library_tracks(int(album_row["id"]))
        track_entity_uids = [
            str(track["entity_uid"])
            for track in tracks
            if track.get("entity_uid") is not None
        ]
        contribution = record_album_contribution(
            user_id=int(user_id),
            source=source,
            source_ref=f"{source_ref}:{album_row['id']}",
            album_id=int(album_row["id"]),
            album_entity_uid=album_row.get("entity_uid"),
            artist_name=artist,
            album_name=album,
            track_entity_uids=track_entity_uids,
            metadata={
                "task_source_ref": source_ref,
                "source_path": item.get("source_path"),
                "dest": item.get("dest"),
                "status": item.get("status"),
            },
        )
        contributions.append(contribution)
    return contributions


def _emit_acquisition_completed_for_albums(
    *,
    task_id: str,
    source: str,
    entity_type: str,
    moved_albums: list[dict],
) -> None:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for moved_album in moved_albums:
        artist = str(moved_album.get("artist") or "").strip()
        if not artist:
            continue
        grouped[artist].append(
            {
                "album": str(moved_album.get("album") or ""),
                "path": str(moved_album.get("path") or ""),
                "moved": int(moved_album.get("moved") or 0),
            }
        )

    for artist, albums in grouped.items():
        primary = albums[0] if albums else {"album": "", "path": "", "moved": 0}
        _emit_acquisition_domain_event(
            "library.acquisition.completed",
            task_id=task_id,
            source=source,
            entity_type=entity_type,
            artist=artist,
            album=primary.get("album", "") if len(albums) == 1 else "",
            path=primary.get("path", "") if len(albums) == 1 else "",
            moved=sum(int(item.get("moved") or 0) for item in albums),
            payload={"albums": albums, "album_count": len(albums)},
        )


def _upgrade_album_id(params: dict) -> int | None:
    raw = params.get("upgrade_album_id")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _finalize_upgrade_quarantine(
    *,
    task_id: str,
    upgrade_album_id: int | None,
    original_album_path: str,
    moved_albums: list[dict],
) -> None:
    if not upgrade_album_id:
        return

    moved_paths = {
        str(item.get("path") or "").strip() for item in moved_albums if item.get("path")
    }

    # Managed V2 upgrades usually re-import into the same album directory.
    # In that case sync_album updates the quarantined album row in-place, so
    # deleting the quarantined row would delete the fresh replacement too.
    if original_album_path and original_album_path in moved_paths:
        if unquarantine_album(upgrade_album_id):
            emit_task_event(
                task_id,
                "info",
                {
                    "message": f"Finalized album upgrade in-place (id={upgrade_album_id})"
                },
            )
        return

    try:
        deleted = delete_quarantined_album(upgrade_album_id)
        if deleted:
            emit_task_event(
                task_id,
                "info",
                {"message": f"Replaced old album records (id={upgrade_album_id})"},
            )
    except Exception:
        log.warning(
            "Failed to clean up quarantined album %s",
            upgrade_album_id,
            exc_info=True,
        )


def _tidal_download_inner(
    task_id, params, config, url, quality, download_id, lib, *, authorize=None
):
    from crate.library_sync import LibrarySync
    from crate.m4a_fix import repair_tidal_artifacts
    from crate.tidal import (
        PROCESSING_DIR,
        download,
        get_album_track_count,
        get_album_tracks,
        inspect_download_tree,
        move_to_library_detailed,
    )

    from crate.tidal import ensure_auth

    def _checkpoint(effect=None):
        if authorize:
            return authorize(effect)
        if effect:
            return effect()
        return None

    if not ensure_auth():
        if download_id:
            update_tidal_download(
                download_id, status="failed", error="Tidal auth expired"
            )
        return {
            "error": "Tidal authentication expired — refresh in Settings",
            "phase": "auth",
        }

    # Quarantine old album if this is a quality upgrade
    upgrade_album_id = _upgrade_album_id(params)
    upgrade_album_path = ""
    if upgrade_album_id:
        upgrade_album = get_library_album_by_id(upgrade_album_id)
        upgrade_album_path = str((upgrade_album or {}).get("path") or "")
        if quarantine_album(upgrade_album_id, task_id):
            emit_task_event(
                task_id,
                "info",
                {
                    "message": f"Quarantined existing album #{upgrade_album_id} for upgrade"
                },
            )

    artist_name = params.get("artist", "")
    album_name = params.get("album", "")
    entity_type = params.get("entity_type") or params.get("content_type") or "album"
    desc = f"{artist_name} - {album_name}" if artist_name else url
    emit_task_event(task_id, "info", {"message": f"Downloading from Tidal: {desc}"})
    _emit_acquisition_domain_event(
        "library.acquisition.started",
        task_id=task_id,
        source="tidal",
        entity_type=str(entity_type),
        artist=artist_name,
        album=album_name,
    )

    p = TaskProgress(
        phase="downloading",
        phase_count=3,
        item=entity_label(artist=artist_name, album=album_name),
    )
    emit_progress(task_id, p, force=True)

    def _dl_progress(data):
        p.done = data.get("done", p.done)
        if data.get("total"):
            p.total = data["total"]
        track = data.get("track")
        if track:
            p.item = track
            emit_item_event(task_id, message=f"Downloaded: {track}", title=track)
        emit_progress(task_id, p)

    processing_id = params.get("agent_tidal_processing_id") or task_id

    def _processing_id(suffix=""):
        return f"{processing_id}{suffix}"

    def _download_task_id(suffix):
        return (
            task_id if params.get("agent_tidal_processing_id") else f"{task_id}{suffix}"
        )

    _checkpoint()
    result = download(
        url,
        quality=quality,
        task_id=task_id,
        progress_callback=_dl_progress,
        checkpoint=_checkpoint if authorize else None,
        **(
            {"processing_id": processing_id}
            if params.get("agent_tidal_processing_id")
            else {}
        ),
    )

    if not result.get("success"):
        if download_id:
            update_tidal_download(
                download_id,
                status="failed",
                error=result.get("error", "Download failed"),
            )
        return {"error": result.get("error", "Download failed"), "phase": "download"}

    def _cleanup_progress(data):
        p.phase = "cleanup"
        p.done = data.get("done", p.done)
        p.total = data.get("total", p.total)
        emit_progress(task_id, p)

    def _refresh_result(current_result: dict) -> dict:
        refreshed = inspect_download_tree(Path(current_result["path"]))
        merged = dict(current_result)
        merged.update(refreshed)
        return merged

    def _repair_result(current_result: dict) -> tuple[dict, dict]:
        _checkpoint()
        repair = repair_tidal_artifacts(
            Path(current_result["path"]),
            allow_lossy_rename=True,
            progress_callback=_cleanup_progress,
        )
        refreshed = _refresh_result(current_result)
        refreshed["repair_summary"] = repair
        return refreshed, repair

    def _is_lossless_request(requested_quality: str) -> bool:
        return (requested_quality or "").lower() in {"high", "max", "lossless"}

    def _run_normal_fallback(current_result: dict, reason: str) -> dict:
        emit_task_event(task_id, "warn", {"message": reason})
        fallback = download(
            url,
            quality="normal",
            task_id=_download_task_id("_normal"),
            progress_callback=_dl_progress,
            checkpoint=_checkpoint if authorize else None,
            **(
                {"processing_id": _processing_id("_normal")}
                if params.get("agent_tidal_processing_id")
                else {}
            ),
        )
        if not fallback.get("success"):
            return {
                "error": fallback.get("error", "Fallback download failed"),
                "phase": "download",
            }
        fallback, fallback_repair = _repair_result(fallback)
        fallback["quality_fallback"] = "normal"
        fallback["repair_summary"] = fallback_repair
        try:
            ensure_within_roots(current_result.get("path", ""), (PROCESSING_DIR,))
            shutil.rmtree(current_result.get("path", ""), ignore_errors=True)
        except Exception:
            log.debug(
                "Failed to remove abandoned Tidal staging dir %s",
                current_result.get("path"),
                exc_info=True,
            )
        emit_task_event(
            task_id,
            "info",
            {
                "message": "Tidal delivered lossy/incomplete lossless output; using clean M4A fallback instead"
            },
        )
        return fallback

    result, repair = _repair_result(result)

    if repair.get("deleted"):
        mb = repair["bytes_freed"] / (1024 * 1024)
        emit_task_event(
            task_id,
            "info",
            {
                "message": f"Cleaned up {repair['deleted']} Tidal temp artifacts ({mb:.0f} MB)",
            },
        )
    if repair.get("remuxed_to_flac") or repair.get("renamed_to_flac"):
        recovered = repair.get("remuxed_to_flac", 0) + repair.get("renamed_to_flac", 0)
        emit_task_event(
            task_id,
            "info",
            {
                "message": f"Recovered {recovered} lossless files from Tidal wrappers before import",
            },
        )
    if repair.get("renamed_to_m4a"):
        emit_task_event(
            task_id,
            "warn",
            {
                "message": f"Normalized {repair['renamed_to_m4a']} AAC/ALAC files to M4A so they can be served directly",
            },
        )

    if _is_lossless_request(quality) and repair.get("unrecoverable"):
        fallback = _run_normal_fallback(
            result,
            "Lossless Tidal output contained unrecoverable temp/AAC wrappers; retrying in normal quality",
        )
        if fallback.get("error"):
            if download_id:
                update_tidal_download(
                    download_id, status="failed", error=str(fallback["error"])[:200]
                )
            return fallback
        result = fallback
        repair = result.get("repair_summary", {})

    # Validate track count for album downloads and retry if partial
    content_type = str(
        params.get("entity_type") or params.get("content_type") or "album"
    )
    is_preview_download = bool(params.get("preview_for_new_release_id"))
    if content_type == "album" and result.get("success") and not is_preview_download:
        album_id = url.rstrip("/").split("/")[-1]
        expected = get_album_track_count(album_id)
        if not expected:
            expected = len(get_album_tracks(album_id) or []) or None
        actual_audio = result.get("audio_file_count", result.get("file_count", 0))
        if expected and actual_audio < expected:
            emit_task_event(
                task_id,
                "warn",
                {
                    "message": f"Partial download: got {actual_audio}/{expected} tracks, retrying..."
                },
            )
            retry_result = download(
                url,
                quality=quality,
                task_id=_download_task_id("_retry"),
                progress_callback=_dl_progress,
                checkpoint=_checkpoint if authorize else None,
                **(
                    {"processing_id": _processing_id("_retry")}
                    if params.get("agent_tidal_processing_id")
                    else {}
                ),
            )
            if retry_result.get("success"):
                retry_result, retry_repair = _repair_result(retry_result)
                retry_audio = retry_result.get("audio_file_count", 0)
                if retry_audio > actual_audio:
                    try:
                        ensure_within_roots(result.get("path", ""), (PROCESSING_DIR,))
                        shutil.rmtree(result.get("path", ""), ignore_errors=True)
                    except Exception:
                        log.debug(
                            "Failed to remove abandoned Tidal retry dir %s",
                            result.get("path"),
                            exc_info=True,
                        )
                    result = retry_result
                    repair = retry_repair
                    emit_task_event(
                        task_id,
                        "info",
                        {"message": f"Retry improved: {retry_audio}/{expected} tracks"},
                    )
                else:
                    emit_task_event(
                        task_id,
                        "warn",
                        {
                            "message": f"Retry didn't improve: still {actual_audio}/{expected} tracks"
                        },
                    )
            actual_audio = result.get("audio_file_count", result.get("file_count", 0))
            if actual_audio < expected and _is_lossless_request(quality):
                fallback = _run_normal_fallback(
                    result,
                    f"Lossless download only produced {actual_audio}/{expected} usable tracks; retrying in normal quality",
                )
                if fallback.get("error"):
                    if download_id:
                        update_tidal_download(
                            download_id,
                            status="failed",
                            error=str(fallback["error"])[:200],
                        )
                    return fallback
                result = fallback
                repair = result.get("repair_summary", {})
                actual_audio = result.get(
                    "audio_file_count", result.get("file_count", 0)
                )
            if actual_audio < expected:
                message = (
                    f"Partial Tidal download: got {actual_audio}/{expected} tracks"
                )
                if result.get("errors"):
                    message = f"{message}. {result['errors'][-1]}"
                if download_id:
                    update_tidal_download(
                        download_id, status="failed", error=message[:200]
                    )
                return {"error": message, "phase": "download"}
    if is_preview_download and result.get("success"):
        actual_audio = result.get("audio_file_count", result.get("file_count", 0))
        if not actual_audio:
            message = "Tidal preview download produced no playable files"
            if download_id:
                update_tidal_download(download_id, status="failed", error=message)
            return {"error": message, "phase": "download"}

    if download_id:
        update_tidal_download(download_id, status="processing")
    if result.get("warning"):
        emit_task_event(
            task_id,
            "info",
            {
                "message": f"Tidal reported partial issues but files were produced: {result['warning']}"
            },
        )

    invalid_audio = list(result.get("invalid_audio_files") or [])
    temp_artifacts = list(result.get("temp_artifact_files") or [])
    if invalid_audio or temp_artifacts:
        artifact_count = len(invalid_audio) + len(temp_artifacts)
        message = f"Tidal download produced invalid staging artifacts ({artifact_count} files); import aborted"
        details = invalid_audio[:2] + temp_artifacts[:2]
        emit_task_event(task_id, "warn", {"message": message, "files": details})
        error_detail = result.get("errors", [])[-1] if result.get("errors") else message
        if download_id:
            update_tidal_download(
                download_id, status="failed", error=str(error_detail)[:200]
            )
        return {"error": message, "phase": "cleanup", "invalid_files": details}

    preferred_artist_name = _resolve_tidal_preferred_artist_name(
        url, params, download_id
    )
    staged_artists = _align_tidal_staged_artist_dirs(
        result["path"], lib, preferred_artist_name
    )

    selection = params.get("agent_tidal_selection")
    if selection:
        from crate.agent_acquisition import _local_album_present, _normalized_release
        from crate.storage_import import (
            iter_audio_files_recursive,
            resolve_import_album_target,
        )

        processing_root = Path(result["path"])
        album_dirs = [
            album_dir
            for artist_dir in processing_root.iterdir()
            if artist_dir.is_dir()
            for album_dir in artist_dir.iterdir()
            if album_dir.is_dir() and iter_audio_files_recursive(album_dir)
        ]
        expected_identity = (
            _normalized_release(selection["artist"]),
            _normalized_release(selection["title"]),
        )
        staged_identities = [
            tuple(
                _normalized_release(part)
                for part in infer_album_identity(
                    album_dir, fallback_artist=album_dir.parent.name
                )
            )
            for album_dir in album_dirs
        ]
        if len(album_dirs) != 1 or staged_identities != [expected_identity]:
            raise DiagnosticError(
                "SOURCE_CONFLICT",
                "Tidal staged release does not match the approved album",
            )
        _checkpoint()
        if _local_album_present(selection["artist"], selection["title"]):
            raise DiagnosticError("ALREADY_EXISTS", "Release is already in Crate")
        _, target_dir, _ = resolve_import_album_target(
            lib, selection["artist"], selection["title"]
        )
        if target_dir.exists():
            raise DiagnosticError(
                "ALREADY_EXISTS", "Album destination already exists on disk"
            )

    emit_task_event(
        task_id,
        "info",
        {"message": f"Moving {result.get('file_count', 0)} files to library"},
    )
    p.phase = "moving"
    p.phase_index = 1
    p.done = 0
    p.total = result.get("file_count", 0)
    emit_progress(task_id, p, force=True)

    # Suppress the library_watcher for the artists we're about to write to
    # /music. Otherwise the watcher sees the new files, enqueues its own
    # process_new_content which runs _reorganize_artist_folders in a parallel
    # worker, moving Album/ -> YYYY/Album/ and yanking the filesystem out
    # from under the sync_artist iterator below — FileNotFoundError, task
    # fails, Dramatiq retries the whole 5 GB download.
    #
    # The processing key is cross-process via Redis/PG cache. We inspect
    # the processing directory directly to enumerate the target artist
    # names (tiddl writes to /tmp/.../<task_id>/<ArtistName>/) because the
    # params.artist field is empty for artist-wide URL downloads.
    processing_root = Path(result["path"])
    if not staged_artists and processing_root.is_dir():
        staged_artists = [p.name for p in processing_root.iterdir() if p.is_dir()]
    for staged in staged_artists:
        set_cache(f"processing:{staged.lower()}", True, ttl=3600)

    try:
        _checkpoint()
        moved_albums = move_to_library_detailed(
            result["path"],
            str(lib),
            replace_existing_audio=bool(upgrade_album_id),
            authorize=authorize if selection else None,
        )
        modified_artists = sorted(
            {
                str(item.get("artist") or "")
                for item in moved_albums
                if item.get("artist")
            }
        )
        # move_to_library may have canonicalized names slightly differently;
        # make sure every emitted artist has a processing mark too.
        for current_artist in modified_artists:
            set_cache(f"processing:{current_artist.lower()}", True, ttl=3600)
    except Exception:
        for staged in staged_artists:
            delete_cache(f"processing:{staged.lower()}")
        raise

    if not moved_albums:
        if download_id:
            update_tidal_download(download_id, status="failed", error="No files moved")
        return {"error": "No files were moved", "phase": "move"}

    # All post-move work runs under the processing flag so the watcher's
    # debounce loop treats any filesystem activity as ours and stays out.
    try:
        # Download Tidal cover for specific album if provided
        cover_url = params.get("cover_url", "")
        current_album = params.get("album", "")
        if cover_url and moved_albums:
            for moved_album in moved_albums:
                current_artist = str(moved_album.get("artist") or "")
                candidate_album = str(moved_album.get("album") or "")
                if current_album and candidate_album != current_album:
                    continue
                album_dir = Path(str(moved_album.get("path") or ""))
                if not album_dir.is_dir():
                    continue
                cover_path = album_dir / "cover.jpg"
                if not cover_path.exists():
                    try:
                        import requests

                        resp = requests.get(cover_url, timeout=15)
                        if resp.status_code == 200 and len(resp.content) > 1000:
                            cover_path.write_bytes(resp.content)
                            log.info(
                                "Downloaded Tidal cover for %s/%s",
                                current_artist,
                                candidate_album,
                            )
                    except Exception:
                        log.debug("Failed to download Tidal cover", exc_info=True)

        emit_task_event(
            task_id,
            "info",
            {"message": f"Syncing {len(moved_albums)} imported album(s) to library"},
        )
        p.phase = "syncing"
        p.phase_index = 2
        p.done = 0
        p.total = len(moved_albums)
        emit_progress(task_id, p, force=True)
        sync = LibrarySync(config)
        for index, moved_album in enumerate(moved_albums, start=1):
            current_artist = str(moved_album.get("artist") or "")
            current_album_name = str(moved_album.get("album") or "")
            album_dir = Path(str(moved_album.get("path") or ""))
            try:
                _checkpoint()
                if album_dir.is_dir():
                    p.done = index
                    p.item = entity_label(
                        artist=current_artist, album=current_album_name
                    )
                    emit_progress(task_id, p)
                    _checkpoint(lambda: sync.sync_album(album_dir, current_artist))
            except Exception as exc:
                if authorize and isinstance(exc, DiagnosticError):
                    raise
                # Sync failures here must not trigger a Dramatiq retry —
                # the files are already on disk, re-downloading large
                # albums would be pointless. A later artist-level
                # process task can recover after the acquisition settles.
                log.warning(
                    "Sync failed for %s / %s",
                    current_artist,
                    current_album_name,
                    exc_info=True,
                )
    finally:
        # Let the watcher react to any remaining file changes from the
        # queued process_new_content as normal.
        for name in set(staged_artists) | set(modified_artists):
            delete_cache(f"processing:{name.lower()}")

    if not params.get("agent_tidal_defer_scan"):
        try:
            _checkpoint(start_scan)
        except Exception as exc:
            if authorize and isinstance(exc, DiagnosticError):
                raise
            log.debug(
                "Failed to start library scan after Tidal download", exc_info=True
            )

    emit_task_event(
        task_id,
        "info",
        {
            "message": f"Download complete: {len(modified_artists)} artists",
            "artists": modified_artists,
        },
    )
    now = datetime.now(timezone.utc).isoformat()
    if download_id:
        update_tidal_download(download_id, status="completed", completed_at=now)

    new_release_id = params.get("new_release_id")
    if new_release_id:
        try:
            mark_release_downloaded(new_release_id)
        except Exception:
            log.debug(
                "Failed to mark release %s as downloaded", new_release_id, exc_info=True
            )

    _finalize_upgrade_quarantine(
        task_id=task_id,
        upgrade_album_id=upgrade_album_id,
        original_album_path=upgrade_album_path,
        moved_albums=moved_albums,
    )

    _emit_acquisition_completed_for_albums(
        task_id=task_id,
        source="tidal",
        entity_type=str(entity_type),
        moved_albums=moved_albums,
    )

    return {
        "success": True,
        "url": url,
        "quality": result.get("quality_fallback", quality),
        "requested_quality": quality,
        "files": result.get("file_count", 0),
        "artists": modified_artists,
        "albums": [
            {
                "artist": str(item.get("artist") or ""),
                "album": str(item.get("album") or ""),
                "moved": _coerce_moved_count(item.get("moved")),
            }
            for item in moved_albums
        ],
    }


def _handle_tidal_download(
    task_id: str, params: dict, config: dict, *, authorize=None
) -> dict:
    url = params.get("url", "")
    quality = params.get("quality", "max")
    download_id = params.get("download_id")
    lib = Path(config["library_path"])

    if not url:
        if download_id:
            update_tidal_download(download_id, status="failed", error="No URL")
        return {"error": "No URL provided"}

    if download_id:
        update_tidal_download(download_id, status="downloading", task_id=task_id)

    try:
        result = _tidal_download_inner(
            task_id,
            params,
            config,
            url,
            quality,
            download_id,
            lib,
            authorize=authorize,
        )
        if isinstance(result, dict) and result.get("error"):
            error_message = str(result.get("error") or "Tidal download failed")
            phase = str(result.get("phase") or "").strip()
            if phase:
                error_message = f"{error_message} (phase: {phase})"
            raise RuntimeError(error_message)
        return result
    except Exception as exc:
        if download_id:
            try:
                update_tidal_download(
                    download_id, status="failed", error=str(exc)[:200]
                )
            except Exception:
                log.debug(
                    "Failed to update tidal_download %s status to failed",
                    download_id,
                    exc_info=True,
                )
        # Restore quarantined album on failure
        upgrade_album_id = _upgrade_album_id(params)
        if upgrade_album_id:
            try:
                unquarantine_album(upgrade_album_id)
                log.info(
                    "Restored quarantined album %s after download failure",
                    upgrade_album_id,
                )
            except Exception:
                log.warning(
                    "Failed to unquarantine album %s", upgrade_album_id, exc_info=True
                )
        raise


def _update_new_releases_progress(
    task_id: str,
    p: TaskProgress,
    artist_name: str,
    done: int,
    new_count: int,
) -> None:
    p.done = done
    p.item = entity_label(artist=artist_name)
    emit_progress(task_id, p)


def _empty_tidal_release_match() -> dict:
    return {
        "tidal_url": "",
        "tidal_id": "",
        "cover_url": "",
        "tracks": 0,
        "quality": "",
    }


def _release_track_count(value: object) -> int:
    try:
        return max(0, int(str(value or 0)))
    except (ValueError, TypeError):
        return 0


def _release_search_key(value: object) -> str:
    raw = str(value or "").casefold()
    return " ".join(re.findall(r"[^\W_]+", raw)) or " ".join(raw.split())


def _find_tidal_release_match(
    artist_name: str,
    title: str,
    *,
    expected_tracks: int = 0,
    release_type: str = "",
) -> dict:
    from crate import tidal as tidal_mod

    try:
        tidal_results = tidal_mod.search(
            f"{artist_name} {title}", content_type="albums", limit=10
        )
        wanted = _release_search_key(title)
        wanted_artist = _release_search_key(artist_name)
        matches = []
        for tidal_album in tidal_results.get("albums", []):
            title_match = _release_search_key(tidal_album.get("title"))
            if (
                not wanted
                or title_match != wanted
                or not wanted_artist
                or _release_search_key(tidal_album.get("artist")) != wanted_artist
                or not tidal_album.get("url")
            ):
                continue
            tracks = _release_track_count(tidal_album.get("tracks"))
            if not tracks:
                continue
            if expected_tracks and tracks < expected_tracks:
                continue
            source_type = str(tidal_album.get("type") or "").casefold()
            if release_type.casefold() == "album" and source_type in {"single", "ep"}:
                continue
            if (
                not expected_tracks
                and release_type.casefold() == "album"
                and source_type != "album"
                and tracks <= 3
            ):
                continue
            matches.append(
                {
                    "tidal_url": _normalize_tidal_url(tidal_album.get("url", "")),
                    "tidal_id": str(tidal_album.get("id", "")),
                    "cover_url": tidal_album.get("cover", ""),
                    "tracks": tracks,
                    "quality": tidal_album.get("quality", ""),
                }
            )
        if matches:
            return min(
                matches, key=lambda match: abs(match["tracks"] - expected_tracks)
            )
    except Exception:
        log.debug("Tidal search failed for %s - %s", artist_name, title, exc_info=True)

    return _empty_tidal_release_match()


def _get_tidal_release_tracklist(album_id: str) -> list[dict]:
    if not album_id:
        return []
    from crate import tidal as tidal_mod

    try:
        return tidal_mod.album_tracks_to_release_tracklist(
            tidal_mod.get_album_tracks(album_id)
        )
    except Exception:
        log.debug("Tidal album tracklist failed for %s", album_id, exc_info=True)
        return []


def _normalize_tidal_url(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    path = parsed.path.strip("/")
    if parsed.netloc and "tidal.com" in parsed.netloc and path:
        return f"https://tidal.com/{path}"
    return raw


def _norm_release_match(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (value or "").lower())


def _tidal_track_matches(track: dict, artist_name: str, title: str) -> bool:
    return _norm_release_match(track.get("artist", "")) == _norm_release_match(
        artist_name
    ) and _norm_release_match(track.get("title", "")) == _norm_release_match(title)


def _quality_label(value) -> str:
    if isinstance(value, list):
        return ",".join(str(item) for item in value if item)
    return str(value or "")


def _coerce_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _recently_checked_for_new_releases(
    artist: Mapping[str, object], *, now: datetime
) -> bool:
    checked_at = _coerce_datetime(artist.get("new_releases_checked_at"))
    if not checked_at:
        return False
    return now - checked_at < NEW_RELEASE_SCAN_TTL


def _quality_values(value) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if item]
    if isinstance(value, str) and value:
        return [value]
    return []


def _find_tidal_preview_tracks(artist_name: str, tracklist: list[dict]) -> dict:
    from crate import tidal as tidal_mod

    preview_tracks: list[dict] = []
    best_cover = ""
    best_source_url = ""
    best_source_album = ""
    best_quality: list[str] = []
    seen_track_ids: set[str] = set()

    for track in tracklist:
        title = str(track.get("title") or "").strip()
        if not title:
            continue
        try:
            results = tidal_mod.search(
                f"{title} {artist_name}", content_type="tracks", limit=10
            )
        except Exception:
            log.debug(
                "Tidal preview search failed for %s - %s",
                artist_name,
                title,
                exc_info=True,
            )
            continue

        album_by_title = {}
        for album in results.get("albums", []):
            if _norm_release_match(album.get("artist", "")) == _norm_release_match(
                artist_name
            ):
                album_by_title[_norm_release_match(album.get("title", ""))] = album
        match = next(
            (
                tidal_track
                for tidal_track in results.get("tracks", [])
                if _tidal_track_matches(tidal_track, artist_name, title)
            ),
            None,
        )
        if not match:
            continue

        track_id = str(match.get("id") or "")
        if track_id and track_id in seen_track_ids:
            continue
        if track_id:
            seen_track_ids.add(track_id)

        album = album_by_title.get(_norm_release_match(match.get("album", ""))) or {}
        cover_url = str(album.get("cover") or match.get("album_cover") or "")
        album_url = str(album.get("url") or match.get("album_url") or "")
        album_id = str(match.get("album_id") or "")
        if not album_url and album_id:
            album_url = f"https://tidal.com/album/{album_id}"
        source_url = _normalize_tidal_url(album_url)
        track_url = _normalize_tidal_url(str(match.get("url") or source_url))
        quality = _quality_values(match.get("quality") or album.get("quality"))
        if cover_url and not best_cover:
            best_cover = cover_url
        if source_url and not best_source_url:
            best_source_url = source_url
            best_source_album = str(album.get("title") or match.get("album") or title)
        if quality and not best_quality:
            best_quality = quality

        preview_tracks.append(
            {
                "source": "tidal",
                "id": track_id,
                "title": match.get("title") or title,
                "duration": match.get("duration") or track.get("duration"),
                "position": track.get("position"),
                "url": track_url,
                "source_url": source_url,
                "album": match.get("album") or album.get("title") or "",
                "quality": quality,
            }
        )

    return {
        "preview_tracks": preview_tracks,
        "cover_url": best_cover,
        "source_url": best_source_url,
        "source_album": best_source_album,
        "source_name": "tidal" if preview_tracks else "",
        "quality": _quality_label(best_quality),
    }


def _queue_release_preview_download(
    release_id: int,
    *,
    artist_name: str,
    source_album: str,
    source_url: str,
    cover_url: str,
) -> str:
    if not source_url:
        return ""

    clean_url = _normalize_tidal_url(source_url)
    tidal_id = clean_url.rstrip("/").split("/")[-1]
    if has_new_release_preview_download(release_id, tidal_id):
        return ""

    quality = get_setting("tidal_quality", "max")
    download_id = add_tidal_download(
        tidal_url=clean_url,
        tidal_id=tidal_id,
        content_type="album",
        title=f"{artist_name} - {source_album}",
        artist=artist_name,
        cover_url=cover_url or None,
        quality=quality,
        status="queued",
        priority=10,
        source="new_release_preview",
        metadata={
            "preview_for_new_release_id": release_id,
            "preview_album": source_album,
        },
    )
    task_params = build_tidal_download_params(
        url=clean_url,
        quality=quality,
        download_id=download_id,
        content_type="album",
        artist=artist_name,
        album=source_album,
        cover_url=cover_url,
    )
    task_params["preview_for_new_release_id"] = release_id
    dedup_key = tidal_download_dedup_key(task_params)
    task_id = create_task_dedup(
        "tidal_download",
        task_params,
        dedup_key=dedup_key,
    ) or find_active_task_by_type_params(
        "tidal_download", task_params, dedup_key=dedup_key
    )
    if task_id:
        update_tidal_download(download_id, task_id=task_id)
    return task_id or ""


def _find_cover_art_archive_release_group_cover(mbid: str) -> str:
    release_group_id = (mbid or "").strip()
    if not release_group_id:
        return ""

    cache_key = f"caa:release-group-cover:{release_group_id}"
    cached = get_cache(cache_key)
    if cached is not None:
        return str(cached or "")

    url = f"https://coverartarchive.org/release-group/{release_group_id}/front-500"
    try:
        import requests

        response = requests.head(url, timeout=6, allow_redirects=False)
        if response.status_code in {200, 302, 307}:
            set_cache(cache_key, url, ttl=86400 * 30)
            return url
        if response.status_code == 404:
            set_cache(cache_key, "", ttl=86400)
    except Exception:
        log.debug(
            "Cover Art Archive lookup failed for release group %s",
            release_group_id,
            exc_info=True,
        )
    return ""


def _register_new_release(
    task_id: str,
    artist_name: str,
    release: dict,
    today: str,
    known_date: str,
    auto_download: bool,
) -> tuple[int, bool]:
    release_date = release.get("first_release_date", "")
    if not release_date:
        return 0, False

    is_future = release_date > today
    is_release_day = release_date == today
    is_new = release_date > known_date
    if not is_future and not is_release_day and not is_new:
        return 0, True

    title = release.get("title", "")
    year = release.get("year", "")
    if not title:
        return 0, False

    artist_credit = release.get("artist-credit", "")
    if isinstance(artist_credit, str) and "various" in artist_credit.lower():
        return 0, False

    release_group_id = str(release.get("mbid", ""))
    try:
        from crate.musicbrainz_ext import get_release_group_tracklist

        tracklist = get_release_group_tracklist(release_group_id)
    except Exception:
        log.debug("Failed to load MB tracklist for %s", release_group_id, exc_info=True)
        tracklist = []
    tidal_data = _find_tidal_release_match(
        artist_name,
        title,
        expected_tracks=len(tracklist),
        release_type=str(release.get("type") or ""),
    )
    if tracklist and _release_track_count(tidal_data["tracks"]) < len(tracklist):
        tidal_data = _empty_tidal_release_match()
    tidal_tracklist = _get_tidal_release_tracklist(tidal_data["tidal_id"])
    if tidal_tracklist and len(tidal_tracklist) > len(tracklist):
        tracklist = tidal_tracklist
    preview_data = _find_tidal_preview_tracks(artist_name, tracklist)
    cover_source = ""
    cover_url = tidal_data["cover_url"]
    if cover_url:
        cover_source = "tidal"
    if not cover_url and preview_data["cover_url"]:
        cover_url = preview_data["cover_url"]
        cover_source = "tidal"
    if not cover_url:
        cover_url = _find_cover_art_archive_release_group_cover(release_group_id)
        cover_source = "cover_art_archive" if cover_url else ""
    source_url = tidal_data["tidal_url"]
    source_name = "tidal" if source_url else ""
    release_id = upsert_new_release(
        artist_name=artist_name,
        album_title=title,
        tidal_id=tidal_data["tidal_id"],
        tidal_url=tidal_data["tidal_url"],
        cover_url=cover_url,
        year=year,
        tracks=max(_release_track_count(tidal_data["tracks"]), len(tracklist)),
        quality=_quality_label(tidal_data["quality"] or preview_data["quality"]),
        release_date=release_date,
        release_type=release.get("type", "Album"),
        mb_release_group_id=release_group_id,
        source_name=source_name,
        source_url=source_url,
        cover_source=cover_source,
        tracklist=tracklist,
        preview_tracks=preview_data["preview_tracks"],
    )
    merge_new_release_preview_tracks(
        release_id,
        preview_data["preview_tracks"],
        source_url=source_url,
        cover_url=cover_url,
        quality=_quality_label(tidal_data["quality"] or preview_data["quality"]),
    )
    if not source_url and preview_data["preview_tracks"]:
        preview_source_urls = [
            _normalize_tidal_url(str(track.get("source_url") or track.get("url") or ""))
            for track in preview_data["preview_tracks"]
        ]
        clear_new_release_preview_source_url(release_id, preview_source_urls)
    _broadcast_release_cache_invalidation(artist_name)
    if preview_data["preview_tracks"]:
        try:
            queued_preview_tasks: list[str] = []
            seen_sources: set[str] = set()
            for preview_track in preview_data["preview_tracks"]:
                preview_source_url = _normalize_tidal_url(
                    str(
                        preview_track.get("source_url")
                        or preview_track.get("url")
                        or ""
                    )
                )
                if not preview_source_url or preview_source_url in seen_sources:
                    continue
                seen_sources.add(preview_source_url)
                preview_task_id = _queue_release_preview_download(
                    release_id,
                    artist_name=artist_name,
                    source_album=str(
                        preview_track.get("album")
                        or preview_data["source_album"]
                        or title
                    ),
                    source_url=preview_source_url,
                    cover_url=cover_url,
                )
                if preview_task_id:
                    queued_preview_tasks.append(preview_task_id)
            if queued_preview_tasks:
                emit_task_event(
                    task_id,
                    "new_release_preview_download_queued",
                    {
                        "message": (
                            f"Queued {len(queued_preview_tasks)} Tidal preview source(s) "
                            f"for {artist_name} - {title}"
                        ),
                        "artist": artist_name,
                        "album": title,
                        "preview_task_ids": queued_preview_tasks,
                    },
                )
        except Exception:
            log.debug(
                "Failed to queue preview download for %s - %s",
                artist_name,
                title,
                exc_info=True,
            )
    emit_task_event(
        task_id,
        "new_release_found",
        {
            "message": f"New: {artist_name} - {title} ({year})",
            "artist": artist_name,
            "album": title,
        },
    )
    if auto_download and tidal_data["tidal_url"] and not is_future:
        mark_release_downloading(release_id)
        task_params = build_tidal_download_params(
            url=tidal_data["tidal_url"],
            quality=get_setting("tidal_quality", "max"),
            artist=artist_name,
            album=title,
            new_release_id=release_id,
        )
        create_task_dedup(
            "tidal_download",
            task_params,
            dedup_key=tidal_download_dedup_key(task_params),
        )

    return 1, False


def _musicbrainz_unavailable() -> bool:
    """True while the shared MusicBrainz cooldown says not to ask it.

    ``crate.musicbrainz_client`` ships with the shared back-off; until it is
    present every request is allowed, as before.
    """
    try:
        from crate.musicbrainz_client import is_musicbrainz_unavailable
    except ImportError:
        return False
    try:
        return bool(is_musicbrainz_unavailable())
    except Exception:
        log.debug("MusicBrainz availability check failed", exc_info=True)
        return False


def _new_release_run_key(task_id: str) -> str:
    return f"new_releases:run:{task_id}"


def _load_new_release_run(task_id: str, now: datetime) -> dict:
    """State of this run across its batches: start time and running totals.

    Artists skipped as recent are not carried over: every batch walks the
    whole list again, so the last batch counts all of them.
    """
    state = None
    try:
        state = get_cache(_new_release_run_key(task_id))
    except Exception:
        log.debug("Could not read the new-release run state", exc_info=True)
    if isinstance(state, dict) and _coerce_datetime(state.get("started_at")):
        return {
            "started_at": state["started_at"],
            "checked": int(state.get("checked") or 0),
            "new_releases": int(state.get("new_releases") or 0),
        }
    return {"started_at": now.isoformat(), "checked": 0, "new_releases": 0}


def _save_new_release_run(task_id: str, state: dict) -> None:
    try:
        set_cache(_new_release_run_key(task_id), state, ttl=NEW_RELEASE_RUN_TTL_SECONDS)
    except Exception:
        log.debug("Could not save the new-release run state", exc_info=True)


def _clear_new_release_run(task_id: str) -> None:
    try:
        delete_cache(_new_release_run_key(task_id))
    except Exception:
        log.debug("Could not clear the new-release run state", exc_info=True)


def _checked_in_this_run(artist: Mapping[str, object], started_at: datetime) -> bool:
    checked_at = _coerce_datetime(artist.get("new_releases_checked_at"))
    return bool(checked_at and checked_at >= started_at)


def _new_release_totals(state: dict, skipped_recent: int) -> dict:
    return {
        "checked": state["checked"],
        "skipped_recent": skipped_recent,
        "new_releases": state["new_releases"],
    }


def _check_artist_new_releases(
    task_id: str,
    artist: Mapping,
    *,
    mb_get_releases,
    auto_download: bool,
    now: datetime,
) -> tuple[bool, int] | None:
    """Check one artist; return (checked, new releases), None when MusicBrainz
    became unavailable and the artist was left for a later batch."""
    name = str(artist["name"])
    mbid = artist.get("mbid")
    try:
        mb_releases = mb_get_releases(mbid)
        if not mb_releases:
            if _musicbrainz_unavailable():
                return None
            mark_artist_new_releases_checked(name, now)
            return True, 0

        latest_mb = mb_releases[0]
        latest_mb_date = latest_mb.get("first_release_date", "")
        if not latest_mb_date:
            mark_artist_new_releases_checked(name, now)
            return True, 0

        known_date = artist.get("latest_release_date") or ""
        today = time.strftime("%Y-%m-%d")

        if not known_date:
            update_artist_latest_release_date(name, latest_mb_date)
            known_date = today

        new_count = 0
        for release in mb_releases:
            added_count, should_stop = _register_new_release(
                task_id,
                name,
                release,
                today,
                known_date,
                auto_download,
            )
            if should_stop:
                break
            new_count += added_count

        if new_count or latest_mb_date > known_date:
            update_artist_latest_release_date(name, latest_mb_date)

        mark_artist_new_releases_checked(name, now)
        time.sleep(1)
        return True, new_count
    except Exception:
        if _musicbrainz_unavailable():
            return None
        log.debug("New release check failed for %s", name, exc_info=True)
        mark_artist_new_releases_checked(name, now)
        return False, 0


def _handle_check_new_releases(task_id: str, params: dict, config: dict) -> dict:
    from crate.musicbrainz_ext import get_artist_releases as mb_get_releases

    auto_download = get_setting("auto_download_new_releases", "false").lower() == "true"
    force = bool(params.get("force"))
    now = datetime.now(timezone.utc)
    batch_deadline = time.monotonic() + NEW_RELEASE_BATCH_SECONDS

    all_artists, total = get_library_artists(per_page=10000)
    if not all_artists:
        _clear_new_release_run(task_id)
        return {"checked": 0, "skipped_recent": 0, "new_releases": 0}

    state = _load_new_release_run(task_id, now)
    started_at = _coerce_datetime(state["started_at"]) or now
    skipped_recent = 0

    p = TaskProgress(phase="checking", phase_count=1, total=total)

    for i, artist in enumerate(all_artists):
        if is_cancelled(task_id):
            break

        name = artist["name"]

        if i % 5 == 0:
            _update_new_releases_progress(task_id, p, name, i, state["new_releases"])

        if not artist.get("mbid"):
            continue
        # Checked by an earlier batch of this run (forced or not).
        if _checked_in_this_run(artist, started_at):
            continue
        if not force and _recently_checked_for_new_releases(artist, now=now):
            skipped_recent += 1
            continue

        if _musicbrainz_unavailable():
            _save_new_release_run(task_id, state)
            p.done = i
            p.item = "Waiting for MusicBrainz"
            emit_progress(task_id, p, force=True)
            return run_again_later(
                NEW_RELEASE_MUSICBRAINZ_RETRY_SECONDS, progress=p.to_json()
            )

        outcome = _check_artist_new_releases(
            task_id,
            artist,
            mb_get_releases=mb_get_releases,
            auto_download=auto_download,
            now=now,
        )
        if outcome is None:
            _save_new_release_run(task_id, state)
            p.done = i
            p.item = "Waiting for MusicBrainz"
            emit_progress(task_id, p, force=True)
            return run_again_later(
                NEW_RELEASE_MUSICBRAINZ_RETRY_SECONDS, progress=p.to_json()
            )
        checked, added = outcome
        state["checked"] += int(checked)
        state["new_releases"] += added

        if time.monotonic() >= batch_deadline and i + 1 < len(all_artists):
            # Give the worker back; the next batch skips everyone checked so far.
            _save_new_release_run(task_id, state)
            p.done = i + 1
            emit_progress(task_id, p, force=True)
            return run_again_later(NEW_RELEASE_CONTINUE_SECONDS, progress=p.to_json())

    _clear_new_release_run(task_id)
    return _new_release_totals(state, skipped_recent)


def _handle_promote_due_releases(task_id: str, params: dict, config: dict) -> dict:
    today = datetime.now(timezone.utc).date()
    cursor = _release_track_count(get_cache(PRERELEASE_PROMOTION_CURSOR_KEY))
    releases = get_due_prereleases(
        today,
        lookback_days=PRERELEASE_PROMOTION_LOOKBACK_DAYS,
        after_release_id=cursor,
    )
    quality = get_setting("tidal_quality", "max")
    queued = 0
    lookups = 0
    already_in_library = 0
    waiting_for_source = 0
    last_lookup_id = None
    p = TaskProgress(phase="promoting", phase_count=1, total=len(releases))

    for index, release in enumerate(releases, start=1):
        if is_cancelled(task_id) or queued >= PRERELEASE_PROMOTION_MAX_DOWNLOADS:
            break
        release_id = int(release["id"])
        artist_name = str(release.get("artist_name") or "")
        album_title = str(release.get("album_title") or "")
        p.done = index
        p.item = entity_label(artist=artist_name, album=album_title)
        emit_progress(task_id, p)

        tracklist = release.get("tracklist_json") or []
        expected_tracks = max(
            _release_track_count(release.get("tracks")),
            len(tracklist) if isinstance(tracklist, list) else 0,
        )
        library_tracks = int(release.get("library_track_count") or 0)
        if expected_tracks and library_tracks >= expected_tracks:
            mark_release_downloaded(release_id)
            already_in_library += 1
            continue

        if lookups >= PRERELEASE_PROMOTION_MAX_LOOKUPS:
            waiting_for_source += 1
            continue
        lookups += 1
        last_lookup_id = release_id
        match = _find_tidal_release_match(
            artist_name,
            album_title,
            expected_tracks=expected_tracks,
            release_type=str(release.get("release_type") or ""),
        )
        tidal_url = match["tidal_url"]
        if not tidal_url or (
            expected_tracks
            and _release_track_count(match.get("tracks")) < expected_tracks
        ):
            waiting_for_source += 1
            continue
        if tidal_url != _normalize_tidal_url(str(release.get("tidal_url") or "")):
            set_new_release_tidal_source(
                release_id, tidal_id=match["tidal_id"], tidal_url=tidal_url
            )

        task_params = build_tidal_download_params(
            url=tidal_url,
            quality=quality,
            artist=artist_name,
            album=album_title,
            cover_url=str(release.get("cover_url") or ""),
            new_release_id=release_id,
        )
        create_task_dedup(
            "tidal_download",
            task_params,
            dedup_key=tidal_download_dedup_key(task_params),
        )
        mark_release_downloading(release_id)
        queued += 1
        emit_task_event(
            task_id,
            "info",
            {
                "message": f"Released today or earlier, downloading: {artist_name} - {album_title}",
                "artist": artist_name,
                "album": album_title,
                "release_date": release.get("release_date"),
            },
        )

    if last_lookup_id is not None:
        set_cache(PRERELEASE_PROMOTION_CURSOR_KEY, last_lookup_id, ttl=86400 * 7)

    return {
        "due": len(releases),
        "queued": queued,
        "already_in_library": already_in_library,
        "waiting_for_source": waiting_for_source,
    }


def _search_alternate_peers(
    task_id: str,
    artist: str,
    skip_username: str,
    failed_files: list[dict],
    config: dict,
) -> list[dict]:
    """Search other peers for the failed files.

    Returns the transfers it enqueued as ``{"username", "filename"}`` rows
    (``filename`` is the remote full path), so a caller can tell them apart
    from unrelated downloads.
    """
    import re
    from crate import soulseek

    quality_filter = get_setting("soulseek_quality", "flac")
    enqueued: list[dict] = []

    for failed in failed_files:
        filename = failed.get("filename", "")
        if not filename:
            continue
        track_name = re.sub(r"^\d+[\s._-]*", "", filename)
        track_name = re.sub(r"\.[^.]+$", "", track_name)
        search_query = f"{artist} {track_name}"

        emit_task_event(
            task_id, "info", {"message": f"Searching alternate peer for: {track_name}"}
        )
        alt_search_id = soulseek.start_search(search_query)
        if not alt_search_id:
            continue

        time.sleep(12)
        alt_results = soulseek.get_search_results(alt_search_id, quality_filter)

        found = False
        for result in alt_results:
            if result.get("username") == skip_username:
                continue
            for file_info in result.get("files", []):
                file_name = (
                    file_info.get("filename", "").replace("\\", "/").split("/")[-1]
                )
                if track_name.lower() in file_name.lower():
                    try:
                        download_result = soulseek.download_files(
                            result["username"], [file_info]
                        )
                        if download_result.get("enqueued"):
                            emit_task_event(
                                task_id,
                                "info",
                                {
                                    "message": f"Downloading {track_name} from {result['username']}"
                                },
                            )
                            enqueued.append(
                                {
                                    "username": result["username"],
                                    "filename": file_info.get("filename", ""),
                                }
                            )
                            found = True
                            break
                    except Exception:
                        log.debug(
                            "Failed to download %s from %s via soulseek",
                            track_name,
                            result["username"],
                            exc_info=True,
                        )
            if found:
                break
        if not found:
            emit_task_event(
                task_id, "info", {"message": f"No alternate source for: {track_name}"}
            )

    alt_wait = 0
    while alt_wait < 120:
        time.sleep(5)
        alt_wait += 5
        all_downloads = soulseek.get_downloads()
        active = [
            download
            for download in all_downloads
            if "Completed" not in download.get("state", "")
            and "Errored" not in download.get("state", "")
            and "Rejected" not in download.get("state", "")
        ]
        if not active:
            break

    return enqueued


def _soulseek_download_completed(download: dict) -> bool:
    state = download.get("state", "")
    return "Completed" in state and "Errored" not in state and "Rejected" not in state


def _soulseek_download_failed(download: dict) -> bool:
    state = download.get("state", "")
    return "Errored" in state or "Rejected" in state


def _soulseek_download_active(download: dict) -> bool:
    state = download.get("state", "")
    return (
        "Completed" not in state and "Errored" not in state and "Rejected" not in state
    )


def _infer_soulseek_artist_name(artist: str, original_files: list[str]) -> str:
    if artist and len(artist) > 2:
        return artist

    for file_path in original_files:
        parts = file_path.replace("\\", "/").split("/")
        for part in parts:
            if " - " in part and len(part) > 5:
                candidate = part.split(" - ")[0].strip()
                if len(candidate) > 2:
                    return candidate

    return artist


def _normalize_soulseek_path(value: str) -> str:
    return value.replace("\\", "/").strip("/").casefold()


def _select_soulseek_task_downloads(
    downloads: list[dict],
    *,
    username: str,
    expected_files: list[str] | None = None,
) -> list[dict]:
    expected = {
        _normalize_soulseek_path(path) for path in (expected_files or []) if path
    }
    selected: list[dict] = []
    for download in downloads:
        if username and download.get("username") != username:
            continue
        if expected:
            full_path = _normalize_soulseek_path(str(download.get("fullPath") or ""))
            if full_path not in expected:
                continue
        selected.append(download)
    return selected


def _select_soulseek_alternate_completions(
    downloads: list[dict], original_files: list[str]
) -> list[dict]:
    expected_names = {
        Path(path.replace("\\", "/")).name.casefold() for path in original_files if path
    }
    if not expected_names:
        return [
            download for download in downloads if _soulseek_download_completed(download)
        ]
    return [
        download
        for download in downloads
        if _soulseek_download_completed(download)
        and str(download.get("filename") or "").casefold() in expected_names
    ]


def _locate_soulseek_download_file(
    download_root: Path, download: dict, *, strict: bool = False
) -> Path | None:
    """Find a completed transfer under ``download_root``.

    Matches by remote path first and falls back to the bare file name, unless
    ``strict`` is set. Files set aside under ``_discography_failed`` are never
    returned.
    """
    full_path = str(download.get("fullPath") or "")
    filename = Path(full_path.replace("\\", "/")).name or str(
        download.get("filename") or ""
    )
    if not filename:
        return None

    full_suffix = _normalize_soulseek_path(full_path)
    dir_suffix = _normalize_soulseek_path(str(download.get("directory") or ""))
    last_dir = dir_suffix.rsplit("/", 1)[-1]
    filename_norm = filename.casefold()

    best_match: Path | None = None
    best_score: tuple[int, int] | None = None
    # ``glob.escape``: names such as "01 [Live].flac" are not glob patterns.
    for candidate in download_root.rglob(glob.escape(filename)):
        if not candidate.is_file():
            continue
        relative = candidate.relative_to(download_root)
        if _DISCOGRAPHY_FAILED_DIR in relative.parts:
            continue
        rel_norm = _normalize_soulseek_path(str(relative))
        score: tuple[int, int] | None = None
        if full_suffix and rel_norm.endswith(full_suffix):
            score = (3, -len(rel_norm))
        elif dir_suffix and rel_norm.endswith(f"{dir_suffix}/{filename_norm}"):
            score = (2, -len(rel_norm))
        elif last_dir and rel_norm.endswith(f"/{last_dir}/{filename_norm}"):
            score = (2, -len(rel_norm))
        elif last_dir and rel_norm == f"{last_dir}/{filename_norm}":
            score = (2, -len(rel_norm))
        elif not strict and candidate.name.casefold() == filename_norm:
            score = (1, -len(rel_norm))
        if score is None:
            continue
        if best_score is None or score > best_score:
            best_match = candidate
            best_score = score
    return best_match


def _poll_soulseek_download_completion(
    task_id: str,
    artist: str,
    username: str,
    file_count: int,
    config: dict,
    expected_files: list[str] | None = None,
) -> list[dict] | dict:
    from crate import soulseek

    max_wait = 900
    max_retries = 3
    elapsed = 0
    retries_done = 0
    completed_files: list[dict] = []

    p = TaskProgress(
        phase="downloading",
        phase_count=1,
        total=file_count,
        item=entity_label(artist=artist),
    )
    seen_completed: set[str] = set()

    while elapsed < max_wait:
        if is_cancelled(task_id):
            return {"status": "cancelled"}

        time.sleep(5)
        elapsed += 5
        downloads = soulseek.get_downloads()
        user_downloads = _select_soulseek_task_downloads(
            downloads,
            username=username,
            expected_files=expected_files,
        )
        if not user_downloads:
            break

        completed = sum(
            1 for download in user_downloads if _soulseek_download_completed(download)
        )
        failed = [
            download
            for download in user_downloads
            if _soulseek_download_failed(download)
        ]
        in_progress = sum(
            1 for download in user_downloads if _soulseek_download_active(download)
        )

        # Emit per-track events for newly completed files
        for dl in user_downloads:
            fname = dl.get("filename", "")
            if _soulseek_download_completed(dl) and fname not in seen_completed:
                seen_completed.add(fname)
                emit_item_event(task_id, message=f"Downloaded: {fname}", title=fname)
            elif _soulseek_download_active(dl) and fname not in seen_completed:
                pct = dl.get("percentComplete", 0)
                speed = dl.get("averageSpeed", 0)
                if pct > 0:
                    speed_str = (
                        f"{speed // 1024} KB/s"
                        if speed < 1048576
                        else f"{speed / 1048576:.1f} MB/s"
                    )
                    p.item = f"{fname} ({pct}% @ {speed_str})"

        p.done = completed
        p.errors = len(failed)
        emit_progress(task_id, p)

        if completed >= file_count:
            return [
                download
                for download in user_downloads
                if _soulseek_download_completed(download)
            ]

        if failed and in_progress == 0 and retries_done < max_retries:
            retryable = [
                download
                for download in failed
                if "Rejected" not in download.get("state", "")
            ]
            if retryable:
                retries_done += 1
                emit_task_event(
                    task_id,
                    "info",
                    {
                        "message": f"Retrying {len(retryable)} errored files (attempt {retries_done}/{max_retries})"
                    },
                )
                for download in retryable:
                    full_path = download.get("fullPath", "")
                    if not full_path:
                        continue
                    try:
                        soulseek.download_files(
                            username,
                            [{"filename": full_path, "size": download.get("size", 0)}],
                        )
                    except Exception:
                        log.debug(
                            "Failed to retry soulseek download for %s",
                            full_path,
                            exc_info=True,
                        )
                time.sleep(5)
            else:
                retries_done = max_retries
            continue

        if failed and in_progress == 0 and retries_done >= max_retries:
            emit_task_event(
                task_id,
                "info",
                {
                    "message": f"{len(failed)} files failed. Searching alternate peers..."
                },
            )
            _search_alternate_peers(task_id, artist, username, failed, config)
            all_downloads = soulseek.get_downloads()
            return _select_soulseek_alternate_completions(
                all_downloads, expected_files or []
            )

    return completed_files


def _move_soulseek_completed_files(
    config: dict,
    artist: str,
    album: str,
    completed_files: list[dict],
    *,
    replace_existing_audio: bool = False,
) -> dict[str, object]:
    import re

    lib = Path(config["library_path"])
    slsk_download_dir = Path(config.get("downloads_path", "/downloads/soulseek"))
    moved = 0
    installed_audio: list[str] = []
    installed_other: list[str] = []
    replaced: list[dict[str, object]] = []
    installed_dests: set[str] = set()

    clean_album = re.sub(r"^\d{4}\s*[-–]\s*", "", album).strip()
    clean_album = re.sub(
        r"\s*[\[\(](?:FLAC|flac|MP3|320).*?[\]\)]", "", clean_album
    ).strip()
    if not clean_album:
        clean_album = album
    clean_album = _sanitize_import_name(clean_album)

    found_files: list[Path] = []
    if slsk_download_dir.is_dir():
        for download in completed_files:
            # Discography batch mode resolves each file itself (``localPath``)
            # so a same-named file of another peer is never taken; manual rows
            # never carry it.
            local = str(download.get("localPath") or "")
            found = (
                Path(local)
                if local and Path(local).is_file()
                else None
                if local
                else _locate_soulseek_download_file(slsk_download_dir, download)
            )
            if found:
                found_files.append(found)

    if found_files:
        tags = read_tags(found_files[0])
        tag_artist = (tags.get("albumartist") or tags.get("artist") or "").strip()
        if tag_artist:
            artist = tag_artist

    _, target_dir, managed_track_names = resolve_import_album_target(
        lib, artist, clean_album
    )
    target_dir.mkdir(parents=True, exist_ok=True)

    for found in found_files:
        placement = (
            resolve_managed_track_destination(
                found,
                target_dir,
                artist_name=artist,
                album_name=clean_album,
                album_entity_uid=target_dir.name,
                replace_existing_audio=replace_existing_audio,
            )
            if managed_track_names
            else ManagedTrackPlacement(target_dir / found.name)
        )
        if placement is None:
            ensure_within_roots(found, (slsk_download_dir,))
            found.unlink(missing_ok=True)
            continue
        try:
            displaced = install_managed_track(found, placement, library_root=lib)
            for original, trashed in displaced or []:
                replaced.append(
                    {
                        "dest": str(placement.dest),
                        "original": str(original),
                        "trashed": str(trashed),
                        # True when the displaced file was installed earlier by
                        # this same import (e.g. CD1/01.flac then CD2/01.flac).
                        "installed_by_import": str(original) in installed_dests,
                    }
                )
            installed_dests.add(str(placement.dest))
            moved += 1
            if placement.dest.suffix.lower() in SOULSEEK_AUDIO_EXTENSIONS:
                installed_audio.append(str(placement.dest))
            else:
                installed_other.append(str(placement.dest))
            log.info("Moved %s -> %s", found.name, placement.dest)
        except Exception as exc:
            log.warning("Failed to move %s: %s", found.name, exc)

    return {
        "artist": artist,
        "album": clean_album,
        "path": str(target_dir),
        "moved": moved,
        # Used by discography batch mode to verify and roll back an import.
        "installed_audio": installed_audio,
        "installed_other": installed_other,
        # Files this import displaced into .crate-trash; ``original`` is where
        # each one lived and where a rollback puts it back, unless
        # ``installed_by_import`` marks it as a file of this same import.
        "replaced": replaced,
    }


def _handle_soulseek_download(task_id: str, params: dict, config: dict) -> dict:
    if params.get("agent_command"):
        from crate.worker_handlers.agent_library import _handle_agent_maintenance

        return _handle_agent_maintenance(task_id, params, config)
    if params.get("discography_item_id"):
        from crate.worker_handlers.soulseek_discography_download import (
            handle_discography_soulseek_download,
        )

        return handle_discography_soulseek_download(task_id, params, config)
    from crate import soulseek

    artist = params.get("artist", "")
    album = params.get("album", "")
    file_count = params.get("file_count", 0)
    username = params.get("username", "")
    find_alternate = params.get("find_alternate", False)
    original_files = params.get("files", [])

    # Quarantine old album if this is a quality upgrade
    upgrade_album_id = _upgrade_album_id(params)
    upgrade_album_path = ""
    if upgrade_album_id:
        upgrade_album = get_library_album_by_id(upgrade_album_id)
        upgrade_album_path = str((upgrade_album or {}).get("path") or "")
        if quarantine_album(upgrade_album_id, task_id):
            emit_task_event(
                task_id,
                "info",
                {
                    "message": f"Quarantined existing album #{upgrade_album_id} for upgrade"
                },
            )

    emit_task_event(
        task_id,
        "info",
        {
            "message": f"Downloading from {username}: {artist} - {album} ({file_count} files)"
        },
    )
    _emit_acquisition_domain_event(
        "library.acquisition.started",
        task_id=task_id,
        source="soulseek",
        entity_type=str(params.get("entity_type") or "album"),
        artist=artist,
        album=album,
    )

    if find_alternate:
        emit_task_event(
            task_id,
            "info",
            {
                "message": f"Searching alternate peers for {len(original_files)} file(s)..."
            },
        )

        artist = _infer_soulseek_artist_name(artist, original_files)

        fake_failed = [
            {
                "filename": file_path.replace("\\", "/").split("/")[-1],
                "fullPath": file_path,
            }
            for file_path in original_files
        ]
        _search_alternate_peers(task_id, artist, username, fake_failed, config)

        all_downloads = soulseek.get_downloads()
        completed_files = _select_soulseek_alternate_completions(
            all_downloads, original_files
        )

    if not find_alternate:
        poll_result = _poll_soulseek_download_completion(
            task_id,
            artist,
            username,
            file_count,
            config,
            expected_files=original_files,
        )
        if isinstance(poll_result, dict):
            return poll_result
        completed_files = poll_result

    all_complete = len(completed_files) >= file_count
    moved = 0

    if not all_complete:
        emit_task_event(
            task_id,
            "info",
            {
                "message": f"Album incomplete: {len(completed_files)}/{file_count} files. Not moving to library yet."
            },
        )
        # Incomplete download — restore quarantined album
        if upgrade_album_id:
            try:
                unquarantine_album(upgrade_album_id)
            except Exception:
                log.warning(
                    "Failed to unquarantine album %s", upgrade_album_id, exc_info=True
                )
        return {
            "artist": artist,
            "album": album,
            "source": "soulseek",
            "moved": moved,
            "completed": len(completed_files),
            "incomplete": True,
            "partial": moved > 0,
        }

    if completed_files and artist:
        moved_info = _move_soulseek_completed_files(
            config,
            artist,
            album,
            completed_files,
            replace_existing_audio=bool(upgrade_album_id),
        )
        moved = int(str(moved_info.get("moved") or 0))
        artist = str(moved_info.get("artist") or artist)

        import re

        year_match = re.search(r"(\d{4})", album)
        year = year_match.group(1) if year_match else ""
        clean_album = re.sub(r"^\d{4}\s*[-–]\s*", "", album).strip()
        clean_album = re.sub(
            r"\s*[\[\(](?:FLAC|flac|MP3|320).*?[\]\)]", "", clean_album
        ).strip()
        if not clean_album:
            clean_album = album
        emit_task_event(
            task_id,
            "info",
            {
                "message": f"Moved {moved} files to {artist}/{year}/{clean_album}"
                if year
                else f"Moved {moved} files to {artist}/{clean_album}"
            },
        )

    if artist and moved > 0:
        from crate.library_sync import LibrarySync

        try:
            sync = LibrarySync(config)
            album_dir = Path(str(moved_info.get("path") or ""))
            if album_dir.is_dir():
                sync.sync_album(album_dir, artist)
        except Exception:
            log.warning(
                "Sync failed for Soulseek import %s / %s", artist, album, exc_info=True
            )

    if upgrade_album_id and moved > 0:
        _finalize_upgrade_quarantine(
            task_id=task_id,
            upgrade_album_id=upgrade_album_id,
            original_album_path=upgrade_album_path,
            moved_albums=[moved_info],
        )
    elif upgrade_album_id and moved == 0:
        # Download produced no files — restore the old album
        try:
            unquarantine_album(upgrade_album_id)
        except Exception:
            log.warning(
                "Failed to unquarantine album %s", upgrade_album_id, exc_info=True
            )

    if artist and moved > 0:
        _emit_acquisition_completed_for_albums(
            task_id=task_id,
            source="soulseek",
            entity_type=str(params.get("entity_type") or "album"),
            moved_albums=[moved_info],
        )

    return {
        "artist": artist,
        "album": album,
        "source": "soulseek",
        "moved": moved,
        "completed": len(completed_files),
    }


def _handle_cleanup_incomplete_downloads(
    task_id: str, params: dict, config: dict
) -> dict:
    import datetime as dt

    emit_task_event(
        task_id, "info", {"message": "Starting cleanup of incomplete downloads..."}
    )

    downloads_dir = Path(config.get("downloads_path", "/downloads/soulseek"))
    if not downloads_dir.exists():
        return {"cleaned": 0, "message": "Downloads dir not found"}

    cleaned = 0
    details = []

    def _inside_downloads(path: Path) -> bool:
        try:
            ensure_within_roots(path, (downloads_dir,))
        except UnsafeMutationPathError:
            log.warning("Skipping download dir outside %s: %s", downloads_dir, path)
            return False
        return True

    for user_dir in downloads_dir.iterdir():
        if not user_dir.is_dir() or not _inside_downloads(user_dir):
            continue
        for album_dir in user_dir.iterdir():
            if not album_dir.is_dir() or not _inside_downloads(album_dir):
                continue
            audio_files = [
                file_path
                for file_path in album_dir.iterdir()
                if file_path.suffix.lower()
                in (".flac", ".mp3", ".ogg", ".opus", ".m4a")
            ]
            if 0 < len(audio_files) < 3:
                age = dt.datetime.now() - dt.datetime.fromtimestamp(
                    album_dir.stat().st_mtime
                )
                if age.total_seconds() > 48 * 3600:
                    shutil.rmtree(album_dir, ignore_errors=True)
                    details.append(str(album_dir))
                    cleaned += 1
            elif len(audio_files) == 0:
                shutil.rmtree(album_dir, ignore_errors=True)
                cleaned += 1

        if user_dir.exists() and not any(user_dir.iterdir()):
            user_dir.rmdir()

    from crate.soulseek import clear_completed_downloads, clear_errored_downloads

    clear_completed_downloads()
    clear_errored_downloads()

    emit_task_event(
        task_id,
        "info",
        {"message": f"Cleanup complete: {cleaned} incomplete downloads removed"},
    )
    return {"cleaned": cleaned, "details": details}


def _handle_library_upload(task_id: str, params: dict, config: dict) -> dict:
    from crate.importer import ImportQueue
    from crate.library_sync import LibrarySync

    staging_dir = Path(params.get("staging_dir", ""))
    uploader_user_id = params.get("uploader_user_id")
    try:
        ensure_within_roots(staging_dir, (upload_staging_root(),))
    except UnsafeMutationPathError:
        return {"error": "Upload staging is outside the uploads directory"}
    if not staging_dir.exists():
        return {"error": "Upload staging not found"}

    raw_dir = staging_dir / "raw"
    extracted_dir = staging_dir / "extracted"
    grouped_dir = staging_dir / "grouped"
    extracted_dir.mkdir(parents=True, exist_ok=True)

    extensions = set(
        config.get("audio_extensions", [".flac", ".mp3", ".m4a", ".ogg", ".opus"])
    )

    emit_task_event(task_id, "info", {"message": "Preparing uploaded files"})
    p_upload = TaskProgress(phase="preparing", phase_count=3)
    emit_progress(task_id, p_upload, force=True)

    zip_count = 0
    for file_path in sorted(raw_dir.iterdir()):
        if not file_path.is_file() or file_path.suffix.lower() != ".zip":
            continue
        zip_target = extracted_dir / file_path.stem
        zip_target.mkdir(parents=True, exist_ok=True)
        _safe_extract_zip(file_path, zip_target)
        zip_count += 1

    loose_audio_count = _group_loose_audio_files(raw_dir, grouped_dir, extensions)

    candidate_roots = [path for path in [grouped_dir, extracted_dir] if path.exists()]
    album_dirs: list[Path] = []
    seen_album_dirs: set[str] = set()
    for root in candidate_roots:
        for album_dir in _find_album_dirs_recursive(root, extensions):
            key = str(album_dir.resolve())
            if key not in seen_album_dirs:
                seen_album_dirs.add(key)
                album_dirs.append(album_dir)

    if not album_dirs:
        shutil.rmtree(staging_dir, ignore_errors=True)
        return {"error": "No supported audio files found in upload"}

    queue = ImportQueue(config)
    imported_albums: list[dict] = []
    skipped_existing_uploads: list[dict] = []
    seen_upload_identities: set[tuple[str, str]] = set()

    p_upload.phase = "importing"
    p_upload.phase_index = 1
    p_upload.total = len(album_dirs)
    p_upload.done = 0
    emit_progress(task_id, p_upload, force=True)
    for index, album_dir in enumerate(album_dirs, start=1):
        if is_cancelled(task_id):
            break

        upload_artist, upload_album = _uploaded_album_identity(album_dir)
        upload_key = _uploaded_album_identity_key(upload_artist, upload_album)
        if upload_key in seen_upload_identities:
            skipped_existing_uploads.append(
                {
                    "source_path": str(album_dir),
                    "artist": upload_artist,
                    "album": upload_album,
                    "reason": "duplicate_in_upload",
                }
            )
            emit_item_event(
                task_id,
                level="info",
                message=f"Skipped duplicate upload album {upload_artist} — {upload_album}",
                artist=upload_artist,
                album=upload_album,
            )
            p_upload.done = index
            p_upload.item = entity_label(artist=upload_artist, album=upload_album)
            emit_progress(task_id, p_upload)
            continue
        seen_upload_identities.add(upload_key)

        existing_album = _uploaded_album_already_in_library(album_dir)
        if existing_album:
            skipped_existing_uploads.append(
                {
                    "source_path": str(album_dir),
                    "reason": "already_in_library",
                    **existing_album,
                }
            )
            emit_item_event(
                task_id,
                level="info",
                message=(
                    f"Skipped existing album "
                    f"{existing_album['artist']} — {existing_album['album']}"
                ),
                artist=str(existing_album["artist"]),
                album=str(existing_album["album"]),
            )
            p_upload.done = index
            p_upload.item = entity_label(
                artist=str(existing_album["artist"]),
                album=str(existing_album["album"]),
            )
            emit_progress(task_id, p_upload)
            continue

        result = queue.import_item(str(album_dir))
        if result.get("error"):
            imported_albums.append(
                {"source_path": str(album_dir), "error": result["error"]}
            )
            continue

        dest = Path(result["dest"])
        artist = str(result.get("artist") or dest.parent.name)
        album = str(result.get("album") or dest.name)
        imported_albums.append(
            {
                "source_path": str(album_dir),
                "dest": str(dest),
                "artist": artist,
                "album": album,
                "status": result.get("status", "imported"),
            }
        )
        emit_item_event(
            task_id,
            level="info",
            message=f"Imported {artist} — {album}",
            artist=artist,
            album=album,
        )
        p_upload.done = index
        p_upload.item = entity_label(artist=artist, album=album)
        emit_progress(task_id, p_upload)

    sync = LibrarySync(config)
    imported_album_targets = [
        item for item in imported_albums if item.get("artist") and item.get("dest")
    ]
    modified_artists = sorted({item["artist"] for item in imported_album_targets})
    completed_albums: list[dict[str, object]] = []

    emit_task_event(
        task_id,
        "info",
        {"message": "Syncing imported music to library", "artists": modified_artists},
    )
    p_upload.phase = "syncing"
    p_upload.phase_index = 2
    p_upload.done = 0
    p_upload.total = len(imported_album_targets)
    emit_progress(task_id, p_upload, force=True)
    for index, imported_album in enumerate(imported_album_targets, start=1):
        artist = str(imported_album.get("artist") or "").strip()
        album = str(imported_album.get("album") or "").strip()
        album_dir = Path(str(imported_album.get("dest") or ""))
        p_upload.done = index
        p_upload.item = entity_label(artist=artist, album=album)
        emit_progress(task_id, p_upload)
        if not artist or not album_dir.is_dir():
            continue
        try:
            result = sync.sync_album(album_dir, artist)
            completed_albums.append(
                {
                    "artist": artist,
                    "album": album,
                    "album_id": result.get("album_id"),
                    "path": str(album_dir),
                    "moved": len(get_audio_files(album_dir, list(extensions))),
                }
            )
        except Exception:
            log.warning(
                "Sync failed for uploaded album %s / %s", artist, album, exc_info=True
            )

    _seed_uploaded_library(uploader_user_id, imported_albums)
    contributions = _record_uploaded_library_contributions(
        user_id=uploader_user_id,
        source=str(params.get("source") or "upload"),
        source_ref=str(params.get("source_ref") or task_id),
        imported_albums=imported_albums,
    )

    upload_source = str(params.get("source") or "upload")

    if completed_albums:
        _emit_acquisition_completed_for_albums(
            task_id=task_id,
            source=upload_source,
            entity_type="album",
            moved_albums=completed_albums,
        )
        for artist_name in modified_artists:
            _broadcast_release_cache_invalidation(artist_name)

    try:
        start_scan()
    except Exception:
        log.debug("Failed to start library scan after library upload", exc_info=True)

    shutil.rmtree(staging_dir, ignore_errors=True)
    return {
        "success": True,
        "albums_imported": len([item for item in imported_albums if item.get("dest")]),
        "artists": modified_artists,
        "zip_archives": zip_count,
        "loose_audio_files": loose_audio_count,
        "imported_albums": imported_albums,
        "skipped_existing_uploads": skipped_existing_uploads,
        "contributions": contributions,
    }


def _handle_remux_m4a_dash(task_id: str, params: dict, config: dict) -> dict:
    """Fix Tidal download artifacts in the library.

    Kept under the legacy task name for compatibility, but the repair now
    covers more than ``*.m4a`` leftovers:

    - temp ``tmp*`` files and zero-byte artifacts
    - raw FLAC streams with the wrong extension
    - MP4 containers carrying real FLAC that can be remuxed losslessly
    - named AAC/ALAC containers that should be served as ``.m4a`` instead
      of pretending to be ``.flac``
    """
    from crate.m4a_fix import repair_tidal_artifacts

    lib = Path(config.get("library_path", "/music"))
    dry_run = bool(params.get("dry_run", False))

    emit_task_event(
        task_id, "info", {"message": "Scanning library for Tidal download artifacts..."}
    )

    p_remux = TaskProgress(phase="repairing", phase_count=1)

    def _remux_cleanup_progress(data):
        p_remux.phase = data.get("phase", p_remux.phase)
        p_remux.done = data.get("done", p_remux.done)
        p_remux.total = data.get("total", p_remux.total)
        p_remux.item = data.get("file", p_remux.item)
        emit_progress(task_id, p_remux)

    summary = repair_tidal_artifacts(
        lib,
        allow_lossy_rename=True,
        progress_callback=_remux_cleanup_progress,
        dry_run=dry_run,
    )

    deleted = summary["deleted"]
    bytes_freed = summary["bytes_freed"]
    recovered_lossless = summary["remuxed_to_flac"] + summary["renamed_to_flac"]
    renamed_to_m4a = summary["renamed_to_m4a"]
    failed = summary["unrecoverable"]
    mb_freed = bytes_freed / (1024 * 1024)

    emit_task_event(
        task_id,
        "info",
        {
            "message": (
                f"Tidal artifact fix complete: {deleted} temp files deleted ({mb_freed:.0f} MB freed), "
                f"{recovered_lossless} lossless files recovered, {renamed_to_m4a} files normalized to M4A, "
                f"{failed} unrecoverable"
            ),
        },
    )
    if summary["lossy_files"]:
        emit_task_event(
            task_id,
            "warn",
            {
                "message": "Some Tidal files are only available as AAC/ALAC wrappers and will be served as M4A",
                "files": summary["lossy_files"][:5],
            },
        )
    if summary["unrecoverable_files"]:
        emit_task_event(
            task_id,
            "warn",
            {
                "message": "Some Tidal artifacts could not be repaired automatically",
                "files": summary["unrecoverable_files"][:5],
            },
        )

    if (deleted > 0 or recovered_lossless > 0 or renamed_to_m4a > 0) and not dry_run:
        try:
            start_scan()
        except Exception:
            log.debug("Failed to start scan after M4A fix", exc_info=True)

    return {
        "deleted": deleted,
        "bytes_freed": bytes_freed,
        "converted": recovered_lossless,
        "failed": failed,
        "renamed_to_m4a": renamed_to_m4a,
        "lossy_files": summary["lossy_files"],
        "unrecoverable_files": summary["unrecoverable_files"],
        "m4a_only_albums": 0,
        "dry_run": dry_run,
    }


def _handle_import_queue_item(task_id: str, params: dict, config: dict) -> dict:
    from crate.db.import_queue_read_models import (
        mark_import_queue_item_imported,
        mark_import_queue_item_importing,
        mark_import_queue_item_pending,
    )
    from crate.importer import ImportQueue

    source_path = str(params.get("source_path") or "").strip()
    if not source_path:
        return {"error": "source_path is required"}

    queue = ImportQueue(config)
    artist = str(params.get("artist") or "")
    album = str(params.get("album") or "")
    if not mark_import_queue_item_importing(source_path, task_id=task_id):
        return {"status": "skipped", "reason": "not_pending"}
    emit_task_event(
        task_id, "info", {"message": f"Importing staged album from {source_path}"}
    )
    try:
        result = queue.import_item(source_path, artist, album)
    except BaseException as error:
        mark_import_queue_item_pending(
            source_path, error=str(error) or type(error).__name__
        )
        raise
    if result.get("error"):
        mark_import_queue_item_pending(source_path, error=str(result["error"]))
        emit_task_event(
            task_id, "error", {"message": result["error"], "source_path": source_path}
        )
        return result

    mark_import_queue_item_imported(source_path, result=result)
    emit_task_event(
        task_id,
        "info",
        {
            "message": f"Imported staged album to {result.get('dest')}",
            "source_path": source_path,
            "dest": result.get("dest"),
            "status": result.get("status"),
        },
    )
    start_scan()
    return result


_FEDERATION_EXT_BY_CONTENT_TYPE = {
    "audio/flac": ".flac",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/wav": ".wav",
}
_FEDERATION_ALLOWED_FORMATS = {"flac", "mp3", "m4a", "aac", "ogg", "opus", "wav"}


def _handle_import_queue_all(task_id: str, params: dict, config: dict) -> dict:
    from crate.db.import_queue_read_models import (
        list_import_queue_items,
        mark_import_queue_item_imported,
        mark_import_queue_item_importing,
        mark_import_queue_item_pending,
    )
    from crate.importer import ImportQueue

    items = list_import_queue_items(status="pending", limit=5000)
    if not items:
        emit_task_event(task_id, "info", {"message": "No pending staged imports"})
        return {"status": "noop", "imported": 0, "failed": 0, "results": []}

    queue = ImportQueue(config)
    progress = TaskProgress(phase="importing", phase_count=1, total=len(items), done=0)
    emit_progress(task_id, progress, force=True)
    results: list[dict] = []
    imported = 0
    failed = 0

    for index, item in enumerate(items, start=1):
        if is_cancelled(task_id):
            emit_task_event(task_id, "warning", {"message": "Import-all cancelled"})
            break

        item_artist = str(item.get("artist") or "")
        item_album = str(item.get("album") or "")
        source_path = item["source_path"]
        source = item.get("source")
        if not mark_import_queue_item_importing(
            source_path,
            task_id=task_id,
            source=source,
        ):
            progress.done = index
            progress.item = entity_label(artist=item_artist, album=item_album)
            emit_progress(task_id, progress)
            continue
        try:
            result = queue.import_item(source_path, item_artist, item_album)
        except Exception as error:
            mark_import_queue_item_pending(
                source_path,
                source=source,
                error=str(error),
            )
            failed += 1
            emit_task_event(
                task_id,
                "error",
                {
                    "message": str(error),
                    "source_path": source_path,
                },
            )
            progress.done = index
            progress.item = entity_label(artist=item_artist, album=item_album)
            emit_progress(task_id, progress)
            continue
        except BaseException as error:
            mark_import_queue_item_pending(
                source_path,
                source=source,
                error=str(error) or type(error).__name__,
            )
            raise
        result["source"] = source
        result["source_path"] = source_path
        results.append(result)
        if result.get("error"):
            mark_import_queue_item_pending(
                source_path,
                source=source,
                error=str(result["error"]),
            )
            failed += 1
            emit_task_event(
                task_id,
                "error",
                {
                    "message": result["error"],
                    "source_path": source_path,
                },
            )
        else:
            imported += 1
            mark_import_queue_item_imported(
                item["source_path"],
                result=result,
                source=source,
            )
            emit_item_event(
                task_id,
                level="info",
                message=f"Imported {item.get('artist') or 'Unknown Artist'} — {item.get('album') or 'Unknown Album'}",
                artist=item_artist,
                album=item_album,
            )

        progress.done = index
        progress.item = entity_label(artist=item_artist, album=item_album)
        emit_progress(task_id, progress)

    if imported > 0:
        start_scan()

    return {
        "status": "completed",
        "imported": imported,
        "failed": failed,
        "results": results,
    }


def _handle_import_queue_remove(task_id: str, params: dict, config: dict) -> dict:
    from crate.db.import_queue_read_models import remove_import_queue_item
    from crate.importer import ImportQueue

    source_path = str(params.get("source_path") or "").strip()
    if not source_path:
        return {"error": "source_path is required"}

    queue = ImportQueue(config)
    emit_task_event(
        task_id, "info", {"message": f"Removing staged source {source_path}"}
    )
    ok = queue.remove_source(source_path)
    if ok:
        remove_import_queue_item(source_path)
        emit_task_event(
            task_id,
            "info",
            {"message": "Staged source removed", "source_path": source_path},
        )
    else:
        emit_task_event(
            task_id,
            "warning",
            {"message": "Staged source not found", "source_path": source_path},
        )
    return {"removed": ok, "source_path": source_path}


ACQUISITION_TASK_HANDLERS: dict[str, TaskHandler] = {
    "tidal_download": _handle_tidal_download,
    "promote_due_releases": _handle_promote_due_releases,
    "check_new_releases": _handle_check_new_releases,
    "soulseek_download": _handle_soulseek_download,
    "cleanup_incomplete_downloads": _handle_cleanup_incomplete_downloads,
    "library_upload": _handle_library_upload,
    "import_queue_item": _handle_import_queue_item,
    "import_queue_all": _handle_import_queue_all,
    "import_queue_remove": _handle_import_queue_remove,
    "remux_m4a_dash": _handle_remux_m4a_dash,
}
