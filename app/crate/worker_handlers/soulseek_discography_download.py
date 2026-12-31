"""Batch mode of ``soulseek_download``: one discography item per task.

The task starts its own slskd transfers, tries the saved candidates in order,
imports a complete album through the same path as a manual download and sets
an incomplete one aside in ``_discography_failed/<batch>/<item>/`` instead of
importing it.
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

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
    SOULSEEK_AUDIO_EXTENSIONS,
    _emit_acquisition_completed_for_albums,
    _emit_acquisition_domain_event,
    _finalize_upgrade_quarantine,
    _locate_soulseek_download_file,
    _move_soulseek_completed_files,
    _normalize_soulseek_path,
    _search_alternate_peers,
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
# Consecutive polls without any listed transfer before it counts as vanished:
# slskd errors and timeouts make ``get_downloads`` return an empty list.
VANISHED_POLLS = 3

_POLL_INTERVAL_SECONDS = 5
_DEFAULT_DOWNLOADS_PATH = "/downloads/soulseek"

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
    # Transfers still queued or running when the candidate was left.
    active: list[dict] = field(default_factory=list)


def _now() -> float:
    return time.monotonic()


def _basename(path: str) -> str:
    return path.replace("\\", "/").split("/")[-1]


def _is_audio(download: dict) -> bool:
    name = str(download.get("filename") or "") or _basename(
        str(download.get("fullPath") or "")
    )
    return Path(name).suffix.lower() in SOULSEEK_AUDIO_EXTENSIONS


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
    last_active: list[dict] = []  # last non-empty list, kept across empty polls
    missing_polls = 0

    while True:
        if is_cancelled(task_id):
            return CandidateOutcome("cancelled", completed, [], last_active)
        if elapsed >= max_wait_seconds:
            return CandidateOutcome("timeout", completed, [], last_active)

        time.sleep(_POLL_INTERVAL_SECONDS)
        elapsed += _POLL_INTERVAL_SECONDS

        selected = _select_soulseek_task_downloads(
            soulseek.get_downloads(), username=username, expected_files=expected
        )
        completed = [d for d in selected if _soulseek_download_completed(d)]
        failed = [d for d in selected if _soulseek_download_failed(d)]
        active = [d for d in selected if _soulseek_download_active(d)]
        if active:
            last_active = active

        progress.done = len(completed)
        progress.errors = len(failed)
        emit_progress(task_id, progress)

        if len(completed) >= total:
            return CandidateOutcome("complete", completed, [])

        if not selected:
            missing_polls += 1
            if missing_polls < VANISHED_POLLS:
                continue
            on_disk = _find_on_disk(download_root, username, files)
            if not on_disk:
                return CandidateOutcome("vanished", [], [])
            if len(on_disk) >= total:
                return CandidateOutcome("complete", on_disk, [])
            known = {str(d.get("fullPath") or "") for d in on_disk}
            missing = [
                _synthetic_download(username, f, "Completed, Errored")
                for f in files
                if str(f.get("filename") or "") not in known
            ]
            return CandidateOutcome("partial", on_disk, missing)
        missing_polls = 0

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
            return CandidateOutcome("queued_timeout", completed, [], last_active)


def _find_on_disk(
    download_root: Path | None, username: str, files: list[dict]
) -> list[dict]:
    if download_root is None or not download_root.is_dir():
        return []
    found: list[dict] = []
    for file in files:
        download = _synthetic_download(username, file, "Completed, Succeeded")
        if _locate_soulseek_download_file(download_root, download, strict=True):
            found.append(download)
    return found


def _move_aside(source: Path, target: Path) -> None:
    dest = target / source.name
    counter = 1
    while dest.exists():
        dest = target / f"{source.stem} ({counter}){source.suffix}"
        counter += 1
    try:
        os.replace(source, dest)
    except OSError:  # e.g. the library is on another filesystem
        shutil.move(str(source), str(dest))


def set_aside_incomplete_download(
    config: dict,
    completed_files: list[dict],
    *,
    batch_id: str,
    item_id: int,
    installed_paths: list[str] | None = None,
) -> str:
    """Move the files of an incomplete album out of the way.

    Downloaded files are located strictly (by remote path, never by bare name),
    so another album's file is never taken. ``installed_paths`` are files
    already installed in the library by an import that is being rolled back.
    """
    root = Path(config.get("downloads_path", _DEFAULT_DOWNLOADS_PATH))
    target = root / "_discography_failed" / Path(str(batch_id)).name / str(int(item_id))
    target.mkdir(parents=True, exist_ok=True)
    if root.is_dir():
        for download in completed_files:
            found = _locate_soulseek_download_file(root, download, strict=True)
            if found is not None:
                _move_aside(found, target)
    for installed in installed_paths or []:
        path = Path(installed)
        if path.is_file():
            _move_aside(path, target)
    return str(target)


def restore_replaced_files(replaced: list[dict], set_aside_dir: str) -> int:
    """Undo the displacements of a rolled-back import; returns how many failed.

    Call after the new files were moved aside, so the paths are free. Entries
    are undone in reverse order. A displaced file that this same import had
    installed (``installed_by_import``, e.g. ``CD1/01.flac`` overwritten by
    ``CD2/01.flac``) goes to ``set_aside_dir``; only files that were in the
    library before the import are put back.
    """
    failures = 0
    for entry in reversed(replaced):
        try:
            if entry.get("installed_by_import"):
                _move_aside(Path(entry["trashed"]), Path(set_aside_dir))
            else:
                os.replace(entry["trashed"], entry["original"])
        except Exception:
            failures += 1
            log.warning(
                "Could not restore %s from %s",
                entry.get("original"),
                entry.get("trashed"),
                exc_info=True,
            )
    return failures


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


def _transfer_key(download: dict) -> tuple[str, str]:
    return (
        str(download.get("username") or ""),
        _normalize_soulseek_path(str(download.get("fullPath") or "")),
    )


def _merge_completed(first: list[dict], extra: list[dict]) -> list[dict]:
    """Union keyed by ``(username, full path)``: CD1/01 and CD2/01 are two files."""
    seen = {_transfer_key(d) for d in first}
    merged = list(first)
    for download in extra:
        key = _transfer_key(download)
        if key not in seen:
            seen.add(key)
            merged.append(download)
    return merged


def _abandon(outcome: CandidateOutcome) -> None:
    """Cancel the transfers of a candidate that is being given up."""
    if not outcome.active:
        return
    try:
        soulseek.cancel_downloads(outcome.active)
    except Exception:
        log.warning("Failed to cancel abandoned transfers", exc_info=True)


def _restore_upgrade(upgrade_album_id: int | None) -> None:
    if not upgrade_album_id:
        return
    try:
        unquarantine_album(upgrade_album_id)
    except Exception:
        log.warning("Failed to unquarantine album %s", upgrade_album_id, exc_info=True)


class _Run:
    """State the outer guard needs to close an item whatever happens."""

    def __init__(self, item_id: int, upgrade_album_id: int | None) -> None:
        self.item_id = item_id
        self.upgrade_album_id = upgrade_album_id
        self.quarantine_attempted = False
        self.finished = False
        # (username, remote paths) of the candidate being polled, if any.
        self.current: tuple[str, list[str]] | None = None
        # Keys of the alternate-peer transfers of the candidate in progress.
        self.owned: set[tuple[str, str]] | None = None

    def finish(self, *, status: Literal["completed", "failed"], **kwargs) -> None:
        finish_discography_item(self.item_id, status=status, **kwargs)
        self.finished = True

    def _cancel_current_transfers(self) -> None:
        if self.current is None and not self.owned:
            return
        try:
            listing = soulseek.get_downloads()
            live: list[dict] = []
            if self.current is not None:
                username, expected = self.current
                live += _select_soulseek_task_downloads(
                    listing, username=username, expected_files=expected
                )
            if self.owned:
                live += [d for d in listing if _transfer_key(d) in self.owned]
            live = [d for d in live if _soulseek_download_active(d)]
            if live:
                soulseek.cancel_downloads(live)
        except BaseException:  # best-effort; the original exception propagates
            log.warning("Failed to cancel transfers on abort", exc_info=True)

    def abort(self, exc: BaseException) -> None:
        """Best-effort close after an unexpected exit; never masks ``exc``."""
        if self.quarantine_attempted:
            _restore_upgrade(self.upgrade_album_id)
        try:
            finish_discography_item(
                self.item_id,
                status="failed",
                error=f"{type(exc).__name__}: {exc}"[:300],
            )
        except Exception:
            log.warning(
                "Could not mark discography item %s as failed",
                self.item_id,
                exc_info=True,
            )
        self._cancel_current_transfers()


def handle_discography_soulseek_download(
    task_id: str, params: dict, config: dict
) -> dict:
    run: _Run | None = None
    try:
        run = _Run(int(params["discography_item_id"]), _upgrade_album_id(params))
        return _run_batch_download(task_id, params, config, run)
    except BaseException as exc:  # includes TimeLimitExceeded
        if run is not None and not run.finished:
            run.abort(exc)
        raise


def _run_batch_download(task_id: str, params: dict, config: dict, run: _Run) -> dict:
    artist = str(params.get("artist") or "")
    album = str(params.get("album") or "")
    batch_id = str(params.get("discography_batch_id") or "")
    entity_type = str(params.get("entity_type") or "album")
    candidates = _candidates_from_params(params)
    download_root = Path(config.get("downloads_path", _DEFAULT_DOWNLOADS_PATH))
    started = _now()

    upgrade_album_id = run.upgrade_album_id
    upgrade_album_path = ""
    if upgrade_album_id:
        run.quarantine_attempted = True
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

    for candidate in candidates:
        remaining = TASK_DEADLINE_SECONDS - (_now() - started)
        if remaining <= 0:
            emit_task_event(
                task_id, "info", {"message": "Task deadline reached; giving up"}
            )
            break
        if is_cancelled(task_id):
            _restore_upgrade(upgrade_album_id)
            run.finish(status="failed", error="cancelled")
            return {"status": "cancelled"}

        run.owned = None
        username = str(candidate.get("username") or "")
        files = [
            {"filename": f["filename"], "size": f.get("size", 0)}
            for f in candidate.get("files") or []
        ]
        try:
            response = soulseek.download_files(username, files)
        except Exception:
            log.warning("slskd refused the transfer from %s", username, exc_info=True)
            response = {}
        if not (response or {}).get("enqueued"):
            emit_task_event(
                task_id, "info", {"message": f"{username} rejected the transfer"}
            )
            continue

        run.current = (username, [f["filename"] for f in files])
        outcome = poll_candidate_transfer(
            task_id,
            username=username,
            files=files,
            max_wait_seconds=int(min(CANDIDATE_MAX_WAIT_SECONDS, remaining)),
            queued_timeout_seconds=CANDIDATE_QUEUED_TIMEOUT_SECONDS,
            download_root=download_root,
        )
        run.current = None
        if outcome.reason == "cancelled":
            _abandon(outcome)
            _restore_upgrade(upgrade_album_id)
            run.finish(status="failed", error="cancelled")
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
            enqueued = _search_alternate_peers(
                task_id, artist, username, outcome.failed, config
            )
            # Only transfers this task started count: the candidate's own
            # files plus what the alternate search enqueued.
            owned = {
                (username, _normalize_soulseek_path(f["filename"])) for f in files
            } | {
                (
                    str(e.get("username") or ""),
                    _normalize_soulseek_path(str(e.get("filename") or "")),
                )
                for e in enqueued or []
            }
            run.owned = owned
            listing = [d for d in soulseek.get_downloads() if _transfer_key(d) in owned]
            recovered = [d for d in listing if _soulseek_download_completed(d)]
            completed = _merge_completed(completed, recovered)
            outcome.active = [d for d in listing if _soulseek_download_active(d)]
        else:
            emit_task_event(
                task_id,
                "info",
                {"message": f"Candidate from {username}: {outcome.reason}"},
            )
            if outcome.reason != "complete":
                _abandon(outcome)

        audio_done = sum(1 for d in completed if _is_audio(d))
        if best is None or audio_done > sum(1 for d in best[1] if _is_audio(d)):
            best = (candidate, completed)
        if audio_done >= _required_tracks(candidate):
            # Pre-move gate: every required file must be located strictly
            # before anything is moved.
            if _count_on_disk_audio(download_root, completed) >= _required_tracks(
                candidate
            ):
                used = (candidate, completed)
                break
            emit_task_event(
                task_id,
                "info",
                {"message": f"Files from {username} not found on disk; next candidate"},
            )
        if outcome.reason == "partial":
            _abandon(outcome)

    run.owned = None
    if used is None:
        candidate, completed = (
            best if best else (candidates[0] if candidates else {}, [])
        )
        return _finish_incomplete(
            run,
            task_id,
            config,
            completed,
            found=_count_on_disk_audio(download_root, completed),
            required=_required_tracks(candidate) if candidate else 0,
            artist=artist,
            album=album,
            batch_id=batch_id,
            moved=0,
        )

    candidate, completed_files = used
    required = _required_tracks(candidate)
    moved_info = _move_soulseek_completed_files(
        config,
        artist,
        album,
        completed_files,
        replace_existing_audio=bool(upgrade_album_id),
    )
    moved = int(str(moved_info.get("moved") or 0))
    artist = str(moved_info.get("artist") or artist)
    installed_audio = [
        str(p) for p in cast("list[object]", moved_info.get("installed_audio") or [])
    ]
    # Two files installed to one path (e.g. CD1/01.flac and CD2/01.flac in an
    # unmanaged library) overwrite each other: count paths, not installs, and
    # treat any collision as an incomplete album.
    unique_audio = list(dict.fromkeys(installed_audio))
    collided = len(unique_audio) != len(installed_audio)
    if collided or len(unique_audio) < required:
        # Roll the import back: a partial album must not stay in the library
        # where the watcher could pick it up.
        return _finish_incomplete(
            run,
            task_id,
            config,
            completed_files,
            found=len(unique_audio),
            required=required,
            artist=artist,
            album=album,
            batch_id=batch_id,
            moved=moved,
            installed_paths=unique_audio
            + [
                str(p)
                for p in cast("list[object]", moved_info.get("installed_other") or [])
            ],
            replaced=list(cast("list[dict]", moved_info.get("replaced") or [])),
            album_dir=str(moved_info.get("path") or ""),
            duplicate_destinations=collided,
        )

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

    if upgrade_album_id:
        _finalize_upgrade_quarantine(
            task_id=task_id,
            upgrade_album_id=upgrade_album_id,
            original_album_path=upgrade_album_path,
            moved_albums=[moved_info],
        )

    if artist and moved > 0:
        _emit_acquisition_completed_for_albums(
            task_id=task_id,
            source="soulseek",
            entity_type=entity_type,
            moved_albums=[moved_info],
        )

    run.finish(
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


def _count_on_disk_audio(download_root: Path, downloads: list[dict]) -> int:
    """Distinct audio files located strictly (by remote path) under the root."""
    if not download_root.is_dir():
        return 0
    found = {
        _locate_soulseek_download_file(download_root, d, strict=True)
        for d in downloads
        if _is_audio(d)
    }
    found.discard(None)
    return len(found)


def _finish_incomplete(
    run: _Run,
    task_id: str,
    config: dict,
    completed: list[dict],
    *,
    found: int,
    required: int,
    artist: str,
    album: str,
    batch_id: str,
    moved: int,
    installed_paths: list[str] | None = None,
    replaced: list[dict] | None = None,
    album_dir: str = "",
    duplicate_destinations: bool = False,
) -> dict:
    set_aside = set_aside_incomplete_download(
        config,
        completed,
        batch_id=batch_id,
        item_id=run.item_id,
        installed_paths=installed_paths,
    )
    # The new files are out of the way; now put the displaced originals back.
    restore_failures = restore_replaced_files(replaced or [], set_aside)
    if album_dir:
        try:
            Path(album_dir).rmdir()  # only succeeds when the rollback emptied it
        except OSError:
            pass
    emit_task_event(
        task_id,
        "info",
        {
            "message": f"Album incomplete: {found}/{required} files. Set aside, not finalized."
        },
    )
    _restore_upgrade(run.upgrade_album_id)
    is_upgrade = bool(run.upgrade_album_id) and installed_paths is not None
    error = (
        f"{'incomplete upgrade' if is_upgrade else 'incomplete'}: {found}/{required}"
    )
    if duplicate_destinations:
        error += " (duplicate destinations)"
    if restore_failures:
        error += "; replaced files could not be restored"
    run.finish(status="failed", error=error, result={"set_aside": set_aside})
    outcome = {
        "status": "failed",
        "error": "incomplete",
        "artist": artist,
        "album": album,
        "source": "soulseek",
        "moved": moved,
        "completed": len(completed),
        "incomplete": True,
        "partial": moved > 0,
        "set_aside": set_aside,
        # Incomplete albums are an expected outcome (the batch shows them), so the
        # actor skips Sentry; failing to restore replaced files is not.
        "expected": not restore_failures,
    }
    if restore_failures:
        # The actor sends ``error`` to Sentry as the failure reason: say what was
        # lost (counts only, the paths stay in the worker log).
        outcome["error"] = (
            f"incomplete: {found}/{required}; {restore_failures} of "
            f"{len(replaced or [])} replaced files could not be restored"
        )
        outcome["restore_failures"] = restore_failures
    return outcome
