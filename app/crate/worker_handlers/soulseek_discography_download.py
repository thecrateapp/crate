"""Batch mode of ``soulseek_download``: one discography item per task.

The task starts its own slskd transfers, tries the saved candidates in order,
imports a complete album through the same path as a manual download and sets
an incomplete one aside in ``_discography_failed/<batch>/<item>/`` instead of
importing it.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from crate import soulseek
from crate.db.events import emit_task_event
from crate.db.jobs.soulseek_discography import finish_discography_item
from crate.db.repositories.library import (
    get_library_album_by_id,
    quarantine_album,
    unquarantine_album,
)
from crate.task_progress import TaskProgress, emit_progress, entity_label
from crate.worker_handlers import is_cancelled
from crate.worker_handlers.acquisition import (
    _emit_acquisition_completed_for_albums,
    _emit_acquisition_domain_event,
    _finalize_upgrade_quarantine,
    _locate_soulseek_download_file,
    _move_soulseek_completed_files,
    _search_alternate_peers,
    _select_soulseek_alternate_completions,
    _select_soulseek_task_downloads,
    _soulseek_download_active,
    _soulseek_download_completed,
    _soulseek_download_failed,
    _upgrade_album_id,
)

log = logging.getLogger(__name__)

CANDIDATE_MAX_WAIT_SECONDS = 1200
CANDIDATE_QUEUED_TIMEOUT_SECONDS = 600
# Margin under the 7200 s time limit of ``soulseek_download``.
TASK_DEADLINE_SECONDS = 6000
MOSTLY_FAILED_RATIO = 0.5

_POLL_INTERVAL_SECONDS = 5
_DEFAULT_DOWNLOADS_PATH = "/downloads/soulseek"
_AUDIO_EXTENSIONS = {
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

Reason = Literal[
    "complete",
    "partial",
    "mostly_failed",
    "rejected",
    "queued_timeout",
    "vanished",
    "cancelled",
    "timeout",
]


@dataclass
class CandidateOutcome:
    reason: Reason
    completed: list[dict] = field(default_factory=list)
    failed: list[dict] = field(default_factory=list)


def _now() -> float:
    return time.monotonic()


def _basename(path: str) -> str:
    return path.replace("\\", "/").split("/")[-1]


def _is_audio(download: dict) -> bool:
    name = str(download.get("filename") or "") or _basename(
        str(download.get("fullPath") or "")
    )
    return Path(name).suffix.lower() in _AUDIO_EXTENSIONS


def _synthetic_download(username: str, file: dict, state: str) -> dict:
    full_path = str(file.get("filename") or "")
    directory = "\\".join(full_path.replace("\\", "/").split("/")[:-1])
    return {
        "username": username,
        "directory": directory,
        "filename": _basename(full_path),
        "fullPath": full_path,
        "size": file.get("size", 0),
        "state": state,
        "source": "soulseek",
    }


def poll_candidate_transfer(
    task_id: str,
    *,
    username: str,
    files: list[dict],
    max_wait_seconds: int,
    queued_timeout_seconds: int,
    download_root: Path | None = None,
) -> CandidateOutcome:
    """Follow the transfers of one candidate until they settle or give up.

    ``download_root`` lets a vanished transfer (slskd no longer lists it) be
    recognised as completed when its file is on disk.
    """
    expected = [str(f.get("filename") or "") for f in files]
    total = len(expected)
    progress = TaskProgress(
        phase="downloading",
        phase_count=1,
        total=total,
        item=entity_label(artist=username),
    )
    elapsed = 0
    completed: list[dict] = []

    while True:
        if is_cancelled(task_id):
            return CandidateOutcome("cancelled", completed, [])
        if elapsed >= max_wait_seconds:
            return CandidateOutcome("timeout", completed, [])

        time.sleep(_POLL_INTERVAL_SECONDS)
        elapsed += _POLL_INTERVAL_SECONDS

        selected = _select_soulseek_task_downloads(
            soulseek.get_downloads(), username=username, expected_files=expected
        )
        completed = [d for d in selected if _soulseek_download_completed(d)]
        failed = [d for d in selected if _soulseek_download_failed(d)]
        active = [d for d in selected if _soulseek_download_active(d)]

        progress.done = len(completed)
        progress.errors = len(failed)
        emit_progress(task_id, progress)

        if len(completed) >= total:
            return CandidateOutcome("complete", completed, [])

        if not selected:
            on_disk = _find_on_disk(download_root, username, files)
            if not on_disk:
                return CandidateOutcome("vanished", [], [])
            completed = on_disk
            if len(completed) >= total:
                return CandidateOutcome("complete", completed, [])
            known = {_basename(str(d.get("fullPath") or "")) for d in completed}
            missing = [
                _synthetic_download(username, f, "Completed, Errored")
                for f in files
                if _basename(str(f.get("filename") or "")) not in known
            ]
            return CandidateOutcome("partial", completed, missing)

        if not active:
            # Everything left is settled; whatever is not completed failed or
            # disappeared from slskd.
            listed = {str(d.get("fullPath") or "") for d in selected}
            vanished = [
                _synthetic_download(username, f, "Completed, Errored")
                for f in files
                if str(f.get("filename") or "") not in listed
            ]
            all_failed = failed + vanished
            if len(all_failed) / total > MOSTLY_FAILED_RATIO:
                return CandidateOutcome("mostly_failed", completed, all_failed)
            return CandidateOutcome("partial", completed, all_failed)

        if (
            elapsed >= queued_timeout_seconds
            and len(selected) >= total
            and all("Queued" in str(d.get("state") or "") for d in selected)
        ):
            return CandidateOutcome("queued_timeout", completed, [])


def _find_on_disk(
    download_root: Path | None, username: str, files: list[dict]
) -> list[dict]:
    if download_root is None or not download_root.is_dir():
        return []
    found: list[dict] = []
    for file in files:
        download = _synthetic_download(username, file, "Completed, Succeeded")
        if _locate_soulseek_download_file(download_root, download):
            found.append(download)
    return found


def set_aside_incomplete_download(
    config: dict, completed_files: list[dict], *, batch_id: str, item_id: int
) -> str:
    """Move the downloaded files of an incomplete album out of the way."""
    root = Path(config.get("downloads_path", _DEFAULT_DOWNLOADS_PATH))
    target = root / "_discography_failed" / Path(str(batch_id)).name / str(int(item_id))
    target.mkdir(parents=True, exist_ok=True)
    if not root.is_dir():
        return str(target)
    for download in completed_files:
        found = _locate_soulseek_download_file(root, download)
        if found is None or target in found.parents:
            continue
        dest = target / found.name
        counter = 1
        while dest.exists():
            dest = target / f"{found.stem} ({counter}){found.suffix}"
            counter += 1
        os.replace(found, dest)
    return str(target)


def _candidates_from_params(params: dict) -> list[dict]:
    candidates = [c for c in (params.get("candidates") or []) if c.get("files")]
    if candidates:
        return candidates
    files = [{"filename": str(f), "size": 0} for f in params.get("files") or []]
    if not files:
        return []
    return [
        {
            "username": params.get("username", ""),
            "folder": "",
            "files": files,
            "file_count": len(files),
            "expected_track_count": int(params.get("file_count") or len(files)),
        }
    ]


def _required_tracks(candidate: dict) -> int:
    expected = int(candidate.get("expected_track_count") or 0)
    if expected > 0:
        return expected
    return sum(1 for f in candidate.get("files") or [] if _is_audio(f)) or len(
        candidate.get("files") or []
    )


def _merge_completed(first: list[dict], extra: list[dict]) -> list[dict]:
    seen = {str(d.get("filename") or "").casefold() for d in first}
    merged = list(first)
    for download in extra:
        key = str(download.get("filename") or "").casefold()
        if key not in seen:
            seen.add(key)
            merged.append(download)
    return merged


def _restore_upgrade(upgrade_album_id: int | None) -> None:
    if not upgrade_album_id:
        return
    try:
        unquarantine_album(upgrade_album_id)
    except Exception:
        log.warning("Failed to unquarantine album %s", upgrade_album_id, exc_info=True)


def _fail_item(item_id: int, *, error: str, result: dict | None = None) -> None:
    finish_discography_item(item_id, status="failed", error=error, result=result)


def handle_discography_soulseek_download(
    task_id: str, params: dict, config: dict
) -> dict:
    artist = str(params.get("artist") or "")
    album = str(params.get("album") or "")
    item_id = int(params["discography_item_id"])
    batch_id = str(params.get("discography_batch_id") or "")
    entity_type = str(params.get("entity_type") or "album")
    candidates = _candidates_from_params(params)
    download_root = Path(config.get("downloads_path", _DEFAULT_DOWNLOADS_PATH))
    started = _now()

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
        {"message": f"Downloading {artist} - {album}: {len(candidates)} candidate(s)"},
    )
    _emit_acquisition_domain_event(
        "library.acquisition.started",
        task_id=task_id,
        source="soulseek",
        entity_type=entity_type,
        artist=artist,
        album=album,
    )

    best: tuple[dict, list[dict]] | None = None  # (candidate, completed)
    used: tuple[dict, list[dict]] | None = None

    try:
        for candidate in candidates:
            remaining = TASK_DEADLINE_SECONDS - (_now() - started)
            if remaining <= 0:
                emit_task_event(
                    task_id, "info", {"message": "Task deadline reached; giving up"}
                )
                break
            if is_cancelled(task_id):
                _restore_upgrade(upgrade_album_id)
                _fail_item(item_id, error="cancelled")
                return {"status": "cancelled"}

            username = str(candidate.get("username") or "")
            files = [
                {"filename": f["filename"], "size": f.get("size", 0)}
                for f in candidate.get("files") or []
            ]
            try:
                response = soulseek.download_files(username, files)
            except Exception:
                log.warning(
                    "slskd refused the transfer from %s", username, exc_info=True
                )
                response = {}
            if not (response or {}).get("enqueued"):
                emit_task_event(
                    task_id, "info", {"message": f"{username} rejected the transfer"}
                )
                continue

            outcome = poll_candidate_transfer(
                task_id,
                username=username,
                files=files,
                max_wait_seconds=int(min(CANDIDATE_MAX_WAIT_SECONDS, remaining)),
                queued_timeout_seconds=CANDIDATE_QUEUED_TIMEOUT_SECONDS,
                download_root=download_root,
            )
            if outcome.reason == "cancelled":
                _restore_upgrade(upgrade_album_id)
                _fail_item(item_id, error="cancelled")
                return {"status": "cancelled"}

            completed = outcome.completed
            if outcome.reason == "partial":
                emit_task_event(
                    task_id,
                    "info",
                    {
                        "message": f"{len(outcome.failed)} files failed. Searching alternate peers..."
                    },
                )
                _search_alternate_peers(
                    task_id, artist, username, outcome.failed, config
                )
                recovered = _select_soulseek_alternate_completions(
                    soulseek.get_downloads(), [f["filename"] for f in files]
                )
                completed = _merge_completed(completed, recovered)
            else:
                emit_task_event(
                    task_id,
                    "info",
                    {"message": f"Candidate from {username}: {outcome.reason}"},
                )

            audio_done = sum(1 for d in completed if _is_audio(d))
            if best is None or audio_done > sum(1 for d in best[1] if _is_audio(d)):
                best = (candidate, completed)
            if audio_done >= _required_tracks(candidate):
                used = (candidate, completed)
                break
    except Exception:
        _restore_upgrade(upgrade_album_id)
        raise

    if used is None:
        return _finish_incomplete(
            task_id,
            config,
            best,
            artist=artist,
            album=album,
            batch_id=batch_id,
            item_id=item_id,
            upgrade_album_id=upgrade_album_id,
        )

    candidate, completed_files = used
    moved_info = _move_soulseek_completed_files(
        config,
        artist,
        album,
        completed_files,
        replace_existing_audio=bool(upgrade_album_id),
    )
    moved = int(str(moved_info.get("moved") or 0))
    artist = str(moved_info.get("artist") or artist)

    if artist and moved > 0:
        from crate.library_sync import LibrarySync

        try:
            album_dir = Path(str(moved_info.get("path") or ""))
            if album_dir.is_dir():
                LibrarySync(config).sync_album(album_dir, artist)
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
    elif upgrade_album_id:
        _restore_upgrade(upgrade_album_id)

    if artist and moved > 0:
        _emit_acquisition_completed_for_albums(
            task_id=task_id,
            source="soulseek",
            entity_type=entity_type,
            moved_albums=[moved_info],
        )

    finish_discography_item(
        item_id,
        status="completed",
        result={
            "moved": moved,
            "username": str(candidate.get("username") or ""),
            "folder": str(candidate.get("folder") or ""),
        },
    )
    return {
        "artist": artist,
        "album": album,
        "source": "soulseek",
        "moved": moved,
        "completed": len(completed_files),
    }


def _finish_incomplete(
    task_id: str,
    config: dict,
    best: tuple[dict, list[dict]] | None,
    *,
    artist: str,
    album: str,
    batch_id: str,
    item_id: int,
    upgrade_album_id: int | None,
) -> dict:
    candidate, completed = best if best else ({}, [])
    audio_done = sum(1 for d in completed if _is_audio(d))
    required = _required_tracks(candidate) if candidate else 0
    set_aside = set_aside_incomplete_download(
        config, completed, batch_id=batch_id, item_id=item_id
    )
    emit_task_event(
        task_id,
        "info",
        {
            "message": f"Album incomplete: {audio_done}/{required} files. Set aside, not imported."
        },
    )
    _restore_upgrade(upgrade_album_id)
    _fail_item(
        item_id,
        error=f"incomplete: {audio_done}/{required}",
        result={"set_aside": set_aside},
    )
    return {
        "status": "failed",
        "error": "incomplete",
        "artist": artist,
        "album": album,
        "source": "soulseek",
        "moved": 0,
        "completed": len(completed),
        "incomplete": True,
        "set_aside": set_aside,
    }
