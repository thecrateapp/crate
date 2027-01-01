"""Batch mode of ``soulseek_download``: one discography item per task.

The task starts its own slskd transfers, tries the saved candidates in order,
imports a complete album through the same path as a manual download and sets
an incomplete one aside in ``_discography_failed/<batch>/<item>/`` instead of
importing it.
"""

from __future__ import annotations

import glob
import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

from crate import soulseek
from crate.db.cache_settings import get_int_setting, get_setting
from crate.db.events import emit_task_event
from crate.db.jobs.soulseek_discography import (
    finish_discography_item,
    update_discography_item,
)
from crate.db.repositories.library import (
    get_album_quality_map,
    get_library_album_by_id,
    quarantine_album,
    unquarantine_album,
)
from crate.provider_rate_limits import reserve_provider_slot
from crate.soulseek_discography_matching import (
    build_search_queries,
    match_candidates,
    quality_rank,
)
from crate.task_progress import TaskProgress, emit_progress, entity_label
from crate.worker_handlers import is_cancelled
from crate.worker_handlers.acquisition import (
    _DISCOGRAPHY_FAILED_DIR,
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
    _upgrade_album_id,
)

log = logging.getLogger(__name__)

# A candidate that moved bytes and then stops moving them for this long is left.
CANDIDATE_STALL_SECONDS = 180
# A candidate none of whose files started transferring within this long is left.
CANDIDATE_QUEUED_TIMEOUT_SECONDS = 300
# Margin under the 7200 s time limit of ``soulseek_download``. A candidate that
# keeps moving bytes runs until this deadline: there is no per-candidate cap.
TASK_DEADLINE_SECONDS = 6000
# The last-resort search (one per item) waits at most this long for results.
LAST_RESORT_SEARCH_TIMEOUT_SECONDS = 45
# Shared with the batch driver: searches of every batch are paced together.
SEARCH_PROVIDER = "soulseek_search"
MOSTLY_FAILED_RATIO = 0.5
# Consecutive polls without any listed transfer before it counts as vanished:
# slskd errors and timeouts make ``get_downloads`` return an empty list.
VANISHED_POLLS = 3

_POLL_INTERVAL_SECONDS = 5
# slskd's incomplete directory under the downloads root (``SLSKD_INCOMPLETE_DIR``
# in the compose files): partial files there are never a finished download.
_SLSKD_INCOMPLETE_DIR = "incomplete"
_DEFAULT_DOWNLOADS_PATH = "/downloads/soulseek"

Reason = Literal[
    "complete",
    "partial",
    "mostly_failed",
    "rejected",
    "impossible",
    "stalled",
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
    # Keys of the transfers that really started moving data during the poll:
    # only those can own files on disk.
    started: set[tuple[str, str]] = field(default_factory=set)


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


def _state(download: dict) -> str:
    return str(download.get("state") or "")


def _succeeded(download: dict) -> bool:
    """slskd finished the transfer successfully (``Completed, Succeeded``)."""
    return "Succeeded" in _state(download)


def _terminal_failure(download: dict) -> bool:
    """slskd ended the transfer without success.

    Covers ``Completed, Rejected|Errored|Cancelled|TimedOut|Aborted|Failed``.
    Stricter than the shared ``_soulseek_download_completed`` of the manual
    path, which counts ``Completed, Cancelled`` and ``Completed, TimedOut`` as
    completed.
    """
    state = _state(download)
    if _succeeded(download):
        return False
    return "Completed" in state or "Errored" in state or "Rejected" in state


def _active(download: dict) -> bool:
    return not _succeeded(download) and not _terminal_failure(download)


def _bytes(download: dict) -> int:
    try:
        return int(download.get("bytesTransferred") or 0)
    except (TypeError, ValueError):
        return 0


def poll_candidate_transfer(
    task_id: str,
    *,
    username: str,
    files: list[dict],
    max_wait_seconds: int,
    queued_timeout_seconds: int = CANDIDATE_QUEUED_TIMEOUT_SECONDS,
    stall_seconds: int = CANDIDATE_STALL_SECONDS,
    required: int | None = None,
    download_root: Path | None = None,
    deadline: float | None = None,
    exclude: frozenset[Path] | None = None,
    started_keys: set[tuple[str, str]] | None = None,
) -> CandidateOutcome:
    """Follow the transfers of one candidate until they settle or give up.

    Every window is measured on the ``_now()`` monotonic clock, so the time
    slskd calls take counts too. ``max_wait_seconds`` is the time left before
    the task deadline and ``deadline`` the same limit as an absolute ``_now()``
    value: a candidate that keeps moving bytes is never cut earlier. It is left
    early when

    - nothing started transferring within ``queued_timeout_seconds``
      (``queued_timeout``; bytes are compared with the first value seen,
      because slskd reports a few KB on queued files),
    - it started but moved no bytes for ``stall_seconds`` (``stalled``),
    - failed or vanished files leave fewer than ``required`` audio files
      reachable while others are still pending (``impossible``).

    ``download_root`` lets a vanished transfer (slskd no longer lists it) be
    recognised as completed when its file is on disk; files in ``exclude``
    (on disk before the candidate started) never count. ``started_keys``
    collects, as polling goes, the transfers seen moving data, so a caller
    still knows them if polling raises.
    """
    expected = [str(f.get("filename") or "") for f in files]
    total = len(expected)
    need = required if required is not None else _required_tracks({"files": files})
    file_keys = [(username, _normalize_soulseek_path(name)) for name in expected]
    audio_keys = {k for k, f in zip(file_keys, files) if _is_audio(f)} or set(file_keys)
    progress = TaskProgress(
        phase="downloading",
        phase_count=1,
        total=total,
        item=entity_label(artist=username),
    )
    started_at = _now()
    completed: list[dict] = []
    last_active: list[dict] = []  # last non-empty list, kept across empty polls
    missing_polls = 0
    last_bytes: dict[tuple[str, str], int] = {}
    succeeded_keys: set[tuple[str, str]] = set()
    seen: set[tuple[str, str]] = set()
    missing_for: dict[tuple[str, str], int] = {}
    started = False
    last_progress = started_at
    if started_keys is None:
        started_keys = set()

    while True:
        if is_cancelled(task_id):
            return _with_started(
                CandidateOutcome("cancelled", completed, [], last_active), started_keys
            )
        now = _now()
        if now - started_at >= max_wait_seconds or (
            deadline is not None and now >= deadline
        ):
            return _with_started(
                CandidateOutcome("timeout", completed, [], last_active), started_keys
            )

        time.sleep(_POLL_INTERVAL_SECONDS)

        selected = _select_soulseek_task_downloads(
            soulseek.get_downloads(), username=username, expected_files=expected
        )
        completed = [d for d in selected if _succeeded(d)]
        failed = [d for d in selected if _terminal_failure(d)]
        active = [d for d in selected if _active(d)]
        if active:
            last_active = active

        progress.done = len(completed)
        progress.errors = len(failed)
        emit_progress(task_id, progress)

        if len(completed) >= total:
            return _with_started(
                CandidateOutcome("complete", completed, []), started_keys
            )

        if not selected:
            missing_polls += 1
            if missing_polls < VANISHED_POLLS:
                continue
            on_disk = _find_on_disk(download_root, username, files, exclude)
            started_keys.update(_transfer_key(d) for d in on_disk)
            if not on_disk:
                return _with_started(CandidateOutcome("vanished", [], []), started_keys)
            if len(on_disk) >= total:
                return _with_started(
                    CandidateOutcome("complete", on_disk, []), started_keys
                )
            known = {str(d.get("fullPath") or "") for d in on_disk}
            missing = [
                _synthetic_download(username, f, "Completed, Errored")
                for f in files
                if str(f.get("filename") or "") not in known
            ]
            return _with_started(
                CandidateOutcome("partial", on_disk, missing), started_keys
            )
        missing_polls = 0

        # Byte progress, per file against the previous poll: a retry that
        # restarts from zero counts again as soon as it grows.
        progressed = False
        for download in selected:
            key = _transfer_key(download)
            seen.add(key)
            current = _bytes(download)
            # Queued files report handshake bytes (~28 KB); they are not
            # progress, so the 300 s queue rule governs them, not the stall one.
            queued = "Queued" in _state(download)
            if key in last_bytes and current > last_bytes[key] and not queued:
                progressed = True
                started_keys.add(key)
            last_bytes[key] = current
            if _transfer_started(download):
                started_keys.add(key)
            if _succeeded(download) and key not in succeeded_keys:
                succeeded_keys.add(key)
                progressed = True
        now = _now()
        if progressed:
            started = True
            last_progress = now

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
                return _with_started(
                    CandidateOutcome("mostly_failed", completed, all_failed),
                    started_keys,
                )
            return _with_started(
                CandidateOutcome("partial", completed, all_failed), started_keys
            )

        listed_keys = {_transfer_key(d) for d in selected}
        for key in file_keys:
            if key in seen and key not in listed_keys:
                missing_for[key] = missing_for.get(key, 0) + 1
            else:
                missing_for.pop(key, None)
        dead = {_transfer_key(d) for d in failed} | {
            key for key, polls in missing_for.items() if polls >= VANISHED_POLLS
        }
        # Only a failure triggers it, and never for a folder with fewer files
        # than required from the start (``cannot_complete``): that one still
        # downloads in full and is set aside.
        if dead and len(audio_keys) >= need and len(audio_keys - dead) < need:
            return _with_started(
                CandidateOutcome("impossible", completed, failed, active), started_keys
            )

        if not started and now - started_at >= queued_timeout_seconds:
            return _with_started(
                CandidateOutcome("queued_timeout", completed, [], active), started_keys
            )
        if started and now - last_progress >= stall_seconds:
            return _with_started(
                CandidateOutcome("stalled", completed, [], active), started_keys
            )


def _with_started(
    outcome: CandidateOutcome, started_keys: set[tuple[str, str]]
) -> CandidateOutcome:
    outcome.started = set(started_keys)
    return outcome


def _transfer_started(download: dict) -> bool:
    """slskd shows the transfer moving data, so it may have a file on disk."""
    state = _state(download)
    return (
        _succeeded(download)
        or "InProgress" in state
        or "Initializing" in state
        or (_terminal_failure(download) and _bytes(download) > 0)
    )


def _find_on_disk(
    download_root: Path | None,
    username: str,
    files: list[dict],
    exclude: frozenset[Path] | None = None,
) -> list[dict]:
    if download_root is None or not download_root.is_dir():
        return []
    found: list[dict] = []
    for file in files:
        download = _synthetic_download(username, file, "Completed, Succeeded")
        path = _owned_path(download_root, download, exclude)
        if path is None:
            continue
        # slskd no longer lists the transfer: only a file of the exact expected
        # size counts as finished.
        size = int(file.get("size") or 0)
        if size > 0 and path.stat().st_size != size:
            continue
        found.append(download)
    return found


# Release-level MusicBrainz ids of the peer's files, removed on import.
_PEER_RELEASE_TAGS = ("musicbrainz_albumid", "musicbrainz_releasetrackid")


def write_canonical_album_tags(
    paths: list[Path],
    *,
    album: str,
    albumartist: str,
    release_group_mbid: str = "",
    artist_mbid: str = "",
) -> int:
    """Write the batch item's MusicBrainz identity to downloaded audio files.

    Sets ``album``, ``albumartist``, ``musicbrainz_releasegroupid`` and
    ``musicbrainz_albumartistid`` through mutagen's easy interface, the same
    keys the matcher and enrichment write (Picard-compatible frames), and
    removes the peer's release-level ids (``musicbrainz_albumid``,
    ``musicbrainz_releasetrackid``): the scan stores the album id and enrichment
    derives the release group from it, so a peer's release from another group
    would undo the canonical identity. Recording and artist ids
    (``musicbrainz_trackid``, ``musicbrainz_artistid``), track titles, numbers
    and every other tag are left alone. Empty values are not written. Returns
    how many files were updated; never raises.
    """
    import mutagen
    from mutagen.easymp4 import EasyMP4Tags

    for key, atom in (
        ("musicbrainz_releasegroupid", "MusicBrainz Release Group Id"),
        ("musicbrainz_releasetrackid", "MusicBrainz Release Track Id"),
    ):
        if key not in EasyMP4Tags.Get:
            # mutagen registers the other MusicBrainz ids for MP4 but not these;
            # same freeform atoms as Picard.
            EasyMP4Tags.RegisterFreeformKey(key, atom)
    tags = {
        key: value
        for key, value in (
            ("album", album.strip()),
            ("albumartist", albumartist.strip()),
            ("musicbrainz_releasegroupid", release_group_mbid.strip()),
            ("musicbrainz_albumartistid", artist_mbid.strip()),
        )
        if value
    }
    if not tags:
        return 0
    written = 0
    for path in paths:
        if path.suffix.lower() not in SOULSEEK_AUDIO_EXTENSIONS:
            continue
        try:
            audio = getattr(mutagen, "File")(str(path), easy=True)
            if audio is None:
                continue
            for key, value in tags.items():
                try:
                    audio[key] = value
                except (KeyError, ValueError):
                    log.debug("%s does not support the %s tag", path, key)
            for key in _PEER_RELEASE_TAGS:
                try:
                    if key in audio:
                        del audio[key]
                except (KeyError, ValueError):
                    log.debug("%s does not support the %s tag", path, key)
            audio.save()
            written += 1
        except Exception:
            log.warning("Could not write canonical tags to %s", path, exc_info=True)
    return written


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
            local = str(download.get("localPath") or "")
            found = (
                Path(local)
                if local and Path(local).is_file()
                else None
                if local
                else _locate_soulseek_download_file(root, download, strict=True)
            )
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


@dataclass
class _Attempt:
    """One candidate tried by the task, with what it left behind."""

    candidate: dict
    # Every transfer the attempt started: the candidate's files plus any
    # alternate-peer transfers, as ``get_downloads``-like rows.
    downloads: list[dict] = field(default_factory=list)
    # Per transfer key, the files on disk just before that transfer was
    # enqueued: another attempt or download owns them, so cleanup never deletes
    # them. ``None`` means the snapshot failed and nothing may be deleted.
    snapshots: dict[tuple[str, str], frozenset[Path] | None] = field(
        default_factory=dict
    )
    completed: list[dict] = field(default_factory=list)
    # Transfers seen moving data: a transfer that never left the queue owns no
    # file, so nothing matching it by name is ever deleted or moved.
    started: set[tuple[str, str]] = field(default_factory=set)
    # ``(original, stashed)`` files moved out of the way of a later candidate
    # that maps to the same local paths; put back if that candidate fails.
    stashed: list[tuple[Path, Path]] = field(default_factory=list)

    def add(self, downloads: list[dict], snapshot: frozenset[Path] | None) -> None:
        """Record transfers about to be enqueued with the disk state before them."""
        for download in downloads:
            self.downloads.append(download)
            self.snapshots.setdefault(_transfer_key(download), snapshot)

    def snapshot_for(self, download: dict) -> frozenset[Path] | None:
        return self.snapshots.get(_transfer_key(download))

    def audio_done(self) -> int:
        return sum(1 for d in self.completed if _is_audio(d))


def _disk_snapshot(download_root: Path) -> frozenset[Path] | None:
    """Every file under the downloads root (set-aside files excluded).

    Returns ``None`` when the walk fails, so callers treat ownership as unknown.
    """
    if not download_root.is_dir():
        return frozenset()
    try:
        files: set[Path] = set()
        for dirpath, dirnames, filenames in os.walk(download_root):
            dirnames[:] = [d for d in dirnames if d != _DISCOGRAPHY_FAILED_DIR]
            base = Path(dirpath)
            files.update(base / name for name in filenames)
        return frozenset(files)
    except Exception:
        log.warning("Could not scan %s", download_root, exc_info=True)
        return None


def _strict_paths(download_root: Path, download: dict) -> list[Path]:
    """Every file under the root that strictly matches a transfer's remote path.

    Same rules as the strict mode of ``_locate_soulseek_download_file`` but
    returns all matches, so the completed file and a leftover partial copy are
    both found. Set-aside files, symlinks and anything resolving outside the
    root are never returned.
    """
    if not download_root.is_dir():
        return []
    full_path = str(download.get("fullPath") or "")
    name = Path(full_path.replace("\\", "/")).name or str(
        download.get("filename") or ""
    )
    if not name:
        return []
    full_suffix = _normalize_soulseek_path(full_path)
    dir_suffix = _normalize_soulseek_path(str(download.get("directory") or ""))
    last_dir = dir_suffix.rsplit("/", 1)[-1]
    name_norm = name.casefold()
    root = download_root.resolve()
    found: list[Path] = []
    for path in download_root.rglob(glob.escape(name)):
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(download_root)
        if _DISCOGRAPHY_FAILED_DIR in relative.parts:
            continue
        if not path.resolve().is_relative_to(root):
            continue
        rel_norm = _normalize_soulseek_path(str(relative))
        if (
            (full_suffix and rel_norm.endswith(full_suffix))
            or (dir_suffix and rel_norm.endswith(f"{dir_suffix}/{name_norm}"))
            or (last_dir and rel_norm.endswith(f"/{last_dir}/{name_norm}"))
            or (last_dir and rel_norm == f"{last_dir}/{name_norm}")
        ):
            found.append(path)
    return found


def _owned_path(
    download_root: Path, download: dict, snapshot: frozenset[Path] | None
) -> Path | None:
    """The file of a transfer: a strict match that was not on disk before it.

    Files in ``snapshot`` belong to an earlier attempt or another download, even
    when they sit at the same ``<folder>/<file>`` path (two peers with
    same-named folders). Partial files in slskd's ``incomplete/`` directory
    never resolve. Prefers a full remote-path match, then the shortest
    path, like the strict locator. Without a snapshot it falls back to the
    strict locator.
    """
    if not download_root.is_dir():
        return None
    if snapshot is None:
        found = _locate_soulseek_download_file(download_root, download, strict=True)
        return None if found is None or _in_incomplete(download_root, found) else found
    full_suffix = _normalize_soulseek_path(str(download.get("fullPath") or ""))
    matches = [
        p
        for p in _strict_paths(download_root, download)
        if p not in snapshot and not _in_incomplete(download_root, p)
    ]
    if not matches:
        return None

    def rank(path: Path) -> tuple[bool, int]:
        rel = _normalize_soulseek_path(str(path.relative_to(download_root)))
        return (not (full_suffix and rel.endswith(full_suffix)), len(rel))

    return min(matches, key=rank)


def _in_incomplete(download_root: Path, path: Path) -> bool:
    """True for slskd's partial files; cleanup still deletes them."""
    parts = path.relative_to(download_root).parts
    return bool(parts) and parts[0] == _SLSKD_INCOMPLETE_DIR


def _resolved_rows(download_root: Path, attempt: _Attempt) -> list[dict]:
    """The attempt's completed rows whose own file is on disk, with ``localPath``."""
    rows: list[dict] = []
    seen: set[Path] = set()
    for download in attempt.completed:
        try:
            path = _owned_path(download_root, download, attempt.snapshot_for(download))
        except Exception:
            log.warning("Could not locate %s", download.get("fullPath"), exc_info=True)
            continue
        if path is not None and path not in seen:
            seen.add(path)
            rows.append({**download, "localPath": str(path)})
    return rows


def _located_paths(download_root: Path, attempt: _Attempt) -> set[Path]:
    """The files the attempt's completed transfers resolve to."""
    paths: set[Path] = set()
    if not download_root.is_dir():
        return paths
    for row in _resolved_rows(download_root, attempt):
        paths.add(Path(row["localPath"]))
    return paths


def _release_transfers(downloads: list[dict], *, finished_only: bool = False) -> None:
    """Cancel an attempt's slskd transfers and remove them from slskd's list.

    ``cancel_downloads`` sends ``DELETE ...?remove=true``, which slskd documents
    as cancel, then remove the tracked transfer; finished transfers are only
    removed. Never raises.
    """
    keys = {_transfer_key(d) for d in downloads}
    if not keys:
        return
    try:
        rows = [d for d in soulseek.get_downloads() if _transfer_key(d) in keys]
        if finished_only:
            rows = [d for d in rows if not _active(d)]
        if rows:
            soulseek.cancel_downloads(rows)
    except Exception:
        log.warning("Failed to cancel abandoned transfers", exc_info=True)


def _prune_empty_dirs(directory: Path, download_root: Path) -> None:
    root = download_root.resolve()
    current = directory
    while current.resolve() != root and current.resolve().is_relative_to(root):
        try:
            current.rmdir()  # only succeeds when empty
        except OSError:
            return
        current = current.parent


def _local_claim(download: dict) -> tuple[str, str] | None:
    """``(last remote folder, file name)``: where slskd saves a transfer."""
    parts = _normalize_soulseek_path(str(download.get("fullPath") or "")).split("/")
    if not parts or not parts[-1]:
        return None
    return (parts[-2] if len(parts) > 1 else "", parts[-1])


def _foreign_claims(attempt: _Attempt) -> set[tuple[str, str]] | None:
    """Local paths slskd may be writing for transfers that are not the attempt's.

    Any other download (another item, a manual download) listed by slskd claims
    its ``<folder>/<file>``; a file there is never treated as the attempt's.
    ``None`` when slskd could not be asked, so callers act on nothing.
    """
    keys = set(attempt.snapshots)
    try:
        listing = soulseek.get_downloads()
    except Exception:
        log.warning("Could not list slskd transfers", exc_info=True)
        return None
    claims = {_local_claim(d) for d in listing if _transfer_key(d) not in keys}
    claims.discard(None)
    return {c for c in claims if c is not None}


def _claimed(download_root: Path, path: Path, claims: set[tuple[str, str]]) -> bool:
    rel = _normalize_soulseek_path(str(path.relative_to(download_root)))
    return any(
        rel.endswith(f"/{folder}/{name}") or rel == f"{folder}/{name}"
        if folder
        else rel.rsplit("/", 1)[-1] == name
        for folder, name in claims
    )


def _owned_files(
    download_root: Path,
    attempt: _Attempt,
    claims: set[tuple[str, str]] | None = None,
) -> set[Path]:
    """Files on disk the attempt's own transfers wrote; never raises.

    A file qualifies only when it strictly matches a transfer of the attempt
    that was seen moving data, was not on disk before that transfer was
    enqueued, is not claimed by another slskd transfer (``claims``), and is no
    larger than the transfer's size when that is known.
    """
    owned: set[Path] = set()
    for download in attempt.downloads:
        key = _transfer_key(download)
        snapshot = attempt.snapshots.get(key)
        if snapshot is None or key not in attempt.started:
            continue  # ownership unknown or nothing was transferred
        limit = int(download.get("size") or 0)
        try:
            for path in _strict_paths(download_root, download):
                if path in snapshot:
                    continue
                if claims and _claimed(download_root, path, claims):
                    continue
                if limit > 0 and path.stat().st_size > limit:
                    continue
                owned.add(path)
        except Exception:
            log.warning("Could not scan files of %s", download.get("fullPath"))
    return owned


def _delete_attempt_files(
    download_root: Path, attempt: _Attempt, *, keep: set[Path] | None = None
) -> int:
    """Delete the partial and completed files of one attempt; never raises.

    Only files ``_owned_files`` attributes to the attempt are deleted (nothing
    when slskd cannot be listed); ``keep`` adds paths to spare.
    """
    deleted = _drop_stash(download_root, attempt)
    claims = _foreign_claims(attempt)
    if claims is None:
        return deleted
    for path in sorted(_owned_files(download_root, attempt, claims)):
        if path in (keep or ()):
            continue
        try:
            path.unlink(missing_ok=True)
            deleted += 1
            _prune_empty_dirs(path.parent, download_root)
        except Exception:
            log.warning("Could not delete %s", path, exc_info=True)
    return deleted


def _stash_collisions(
    download_root: Path, best: _Attempt | None, downloads: list[dict], stash_dir: Path
) -> None:
    """Move the best attempt's files out of the local paths of new transfers.

    slskd saves a download to ``<folder>/<file>`` and, when that file exists,
    renames the new one or overwrites the old one (``Destination.Exists``). A
    later peer with a same-named folder would then be credited with, or
    destroy, the earlier attempt's file. Never raises.
    """
    if best is None:
        return
    try:
        claims = _foreign_claims(best)
        if claims is None:
            return
        owned = _owned_files(download_root, best, claims)
        targets: set[Path] = set()
        for download in downloads:
            targets.update(_strict_paths(download_root, download))
        for path in sorted(owned & targets):
            stash_dir.mkdir(parents=True, exist_ok=True)
            dest = stash_dir / f"{uuid.uuid4().hex[:12]}_{path.name}"
            os.replace(path, dest)
            best.stashed.append((path, dest))
    except Exception:
        log.warning("Could not move earlier files out of the way", exc_info=True)


def _restore_stash(download_root: Path, attempt: _Attempt | None) -> None:
    """Put stashed files back where they were; never raises."""
    if attempt is None:
        return
    moved = [stashed for _original, stashed in attempt.stashed]
    remaining: list[tuple[Path, Path]] = []
    for original, stashed in attempt.stashed:
        try:
            if original.exists():
                log.warning("Cannot restore %s: the path is taken", original)
                remaining.append((original, stashed))  # never forget a file
                continue
            original.parent.mkdir(parents=True, exist_ok=True)
            os.replace(stashed, original)
        except Exception:
            log.warning("Could not restore %s", original, exc_info=True)
            remaining.append((original, stashed))
    attempt.stashed = remaining
    _prune_stash_dirs(download_root, moved)


def _drop_stash(download_root: Path, attempt: _Attempt) -> int:
    deleted = 0
    moved = [stashed for _original, stashed in attempt.stashed]
    for stashed in moved:
        try:
            stashed.unlink(missing_ok=True)
            deleted += 1
        except Exception:
            log.warning("Could not delete %s", stashed, exc_info=True)
    attempt.stashed = []
    _prune_stash_dirs(download_root, moved)
    return deleted


def _stash_root(download_root: Path) -> Path:
    return download_root / _DISCOGRAPHY_FAILED_DIR / ".stash"


def _prune_stash_dirs(download_root: Path, stashed: list[Path]) -> None:
    """Remove this item's emptied stash directories, never another item's."""
    stop = download_root / _DISCOGRAPHY_FAILED_DIR
    for directory in {path.parent for path in stashed}:
        current = directory
        while current != stop and stop in current.parents:
            try:
                current.rmdir()  # only succeeds when empty
            except OSError:
                break
            current = current.parent


def _discard_attempt(
    download_root: Path, attempt: _Attempt, *, keep: set[Path] | None = None
) -> None:
    _release_transfers(attempt.downloads)
    _delete_attempt_files(download_root, attempt, keep=keep)


def _report_status(run: "_Run", status: dict) -> None:
    """Expose the item's download status in its ``result`` (batch GET payload).

    ``finish_discography_item`` replaces it with the final result. Never raises.
    """
    try:
        update_discography_item(run.item_id, result={"download_status": status})
    except Exception:
        log.warning(
            "Could not update status of discography item %s", run.item_id, exc_info=True
        )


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
        # Set while candidates are being tried, so an unexpected exit cleans up
        # the attempt in progress and the best one like any other abandon.
        self.download_root: Path | None = None
        self.attempt: _Attempt | None = None
        self.candidates: _Candidates | None = None
        # Abandoned peers so far (the candidate loop's list): the final result
        # keeps them, so a failed or incomplete album still shows its history.
        self.abandoned: list[dict] = []

    def _with_history(self, result: dict | None) -> dict | None:
        if not self.abandoned:
            return result
        return {**(result or {}), "abandoned": list(self.abandoned)}

    def finish(
        self,
        *,
        status: Literal["completed", "failed"],
        result: dict | None = None,
        **kwargs,
    ) -> None:
        finish_discography_item(
            self.item_id, status=status, result=self._with_history(result), **kwargs
        )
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
                result=self._with_history(None),
                error=f"{type(exc).__name__}: {exc}"[:300],
            )
        except Exception:
            log.warning(
                "Could not mark discography item %s as failed",
                self.item_id,
                exc_info=True,
            )
        self._cancel_current_transfers()
        self._clean_up_attempts()

    def _clean_up_attempts(self) -> None:
        root = self.download_root
        if root is None:
            return
        try:
            if self.attempt is not None:
                # Live transfers were just cancelled; remove the finished ones.
                _release_transfers(self.attempt.downloads, finished_only=True)
                _delete_attempt_files(root, self.attempt)
            best = self.candidates.best if self.candidates is not None else None
            if best is not None and best is not self.attempt:
                _delete_attempt_files(root, best)
        except BaseException:  # best-effort; the original exception propagates
            log.warning("Failed to clean up files on abort", exc_info=True)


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

    state = _Candidates()
    state.stash_dir = (
        _stash_root(download_root) / Path(batch_id or "batch").name / str(run.item_id)
    )
    run.download_root = download_root
    run.candidates = state
    run.abandoned = state.abandoned
    ended = _try_candidates(
        task_id,
        run,
        candidates,
        state,
        artist=artist,
        config=config,
        download_root=download_root,
        started=started,
        first_number=1,
        attempts_total=len(candidates),
    )
    if ended == "exhausted":
        remaining = TASK_DEADLINE_SECONDS - (_now() - started)
        if remaining > LAST_RESORT_SEARCH_TIMEOUT_SECONDS:
            _report_status(
                run,
                {
                    "phase": "searching",
                    "attempts": len(candidates),
                    "previous_reason": state.previous_reason,
                    "abandoned": list(state.abandoned),
                },
            )
            fresh = _fresh_candidates(
                task_id,
                params,
                candidates,
                artist=artist,
                album=album,
                tried=state.tried,
                upgrade_album_id=upgrade_album_id,
                remaining=remaining,
            )
            if fresh:
                emit_task_event(
                    task_id,
                    "info",
                    {"message": f"Last resort: {len(fresh)} new candidate(s)"},
                )
                ended = _try_candidates(
                    task_id,
                    run,
                    fresh,
                    state,
                    artist=artist,
                    config=config,
                    download_root=download_root,
                    started=started,
                    first_number=len(candidates) + 1,
                    attempts_total=len(candidates) + len(fresh),
                    last_resort=True,
                )
            else:
                emit_task_event(
                    task_id, "info", {"message": "Last resort: no new candidates"}
                )

    run.owned = None
    # Candidates are settled: the import or the set-aside owns the files now.
    run.download_root = None
    run.candidates = None
    if ended == "cancelled":
        if state.best is not None:
            _delete_attempt_files(download_root, state.best)
        _restore_upgrade(upgrade_album_id)
        run.finish(status="failed", error="cancelled")
        return {"status": "cancelled"}

    used = state.used
    if used is None:
        best = state.best
        if best is None:
            candidate: dict = candidates[0] if candidates else {}
            completed: list[dict] = []
        else:
            # Only the attempt's own files: never one left by an earlier peer.
            candidate, completed = best.candidate, _resolved_rows(download_root, best)
        result = _finish_incomplete(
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
        if best is not None:
            # The completed files are set aside; drop the partial leftovers.
            _delete_attempt_files(download_root, best)
        return result

    if state.best is not None and state.best is not used:
        _delete_attempt_files(
            download_root,
            state.best,
            keep=_located_paths(download_root, used),
        )
    candidate, completed_files = used.candidate, used.completed
    # Rows carry ``localPath``: the import takes the attempt's own files, never
    # a same-named file an earlier peer or another download left.
    own_files = _resolved_rows(download_root, used)
    required = _required_tracks(candidate)
    # Canonical MusicBrainz tags before the import: the library album is named
    # after the ``album`` tag and the import's artist comes from ``albumartist``,
    # so the peer's "Title (96khz 24bit Vinyl)" never reaches the library.
    tagged = write_canonical_album_tags(
        [Path(row["localPath"]) for row in own_files],
        album=album,
        albumartist=artist,
        release_group_mbid=str(params.get("release_group_mbid") or ""),
        artist_mbid=str(params.get("artist_mbid") or ""),
    )
    if tagged:
        emit_task_event(
            task_id,
            "info",
            {"message": f"Wrote MusicBrainz album tags to {tagged} file(s)"},
        )
    moved_info = _move_soulseek_completed_files(
        config,
        artist,
        album,
        own_files,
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
            own_files,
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


class _Candidates:
    """What the candidate loop learned, across the saved and last-resort rounds."""

    def __init__(self) -> None:
        # The attempt with the most completed audio; its files stay on disk so
        # an incomplete album can be set aside.
        self.best: _Attempt | None = None
        self.used: _Attempt | None = None
        self.tried: set[str] = set()
        self.previous_reason: str | None = None
        # Every abandoned peer in order, for the admin's batch screen.
        self.abandoned: list[dict] = []
        self.stash_dir: Path = Path()

    def abandon(self, attempt: int, username: str, reason: str) -> None:
        self.previous_reason = reason
        self.abandoned.append(
            {"attempt": attempt, "username": username, "reason": reason}
        )


def _candidate_files(candidate: dict) -> list[dict]:
    return [
        {"filename": f["filename"], "size": f.get("size", 0)}
        for f in candidate.get("files") or []
    ]


def _try_candidates(
    task_id: str,
    run: _Run,
    candidates: list[dict],
    state: _Candidates,
    *,
    artist: str,
    config: dict,
    download_root: Path,
    started: float,
    first_number: int,
    attempts_total: int,
    last_resort: bool = False,
) -> Literal["used", "exhausted", "deadline", "cancelled"]:
    """Try candidates in order until one yields a complete album.

    Every abandoned attempt has its slskd transfers cancelled and removed and
    its files deleted, except the best one so far, whose files are kept until a
    better attempt replaces it (the final best is set aside when incomplete).
    """
    for index, candidate in enumerate(candidates):
        remaining = TASK_DEADLINE_SECONDS - (_now() - started)
        if remaining <= 0:
            emit_task_event(
                task_id, "info", {"message": "Task deadline reached; giving up"}
            )
            return "deadline"
        if is_cancelled(task_id):
            return "cancelled"

        run.owned = None
        username = str(candidate.get("username") or "")
        files = _candidate_files(candidate)
        required = _required_tracks(candidate)
        number = first_number + index
        state.tried.add(username)
        _report_status(
            run,
            {
                "phase": "trying",
                "attempt": number,
                "attempts": attempts_total,
                "username": username,
                "previous_reason": state.previous_reason,
                "last_resort": last_resort,
                "folder": str(candidate.get("folder") or ""),
                "quality": str(candidate.get("quality") or ""),
                # The API matches these against slskd for live progress and
                # strips them from the batch payload.
                "files": files,
                "abandoned": list(state.abandoned),
            },
        )
        emit_task_event(
            task_id,
            "info",
            {"message": f"Trying peer {number} of {attempts_total}: {username}"},
        )
        attempt = _Attempt(candidate)
        run.attempt = attempt
        downloads = [_synthetic_download(username, f, "") for f in files]
        _stash_collisions(download_root, state.best, downloads, state.stash_dir)
        attempt.add(downloads, _disk_snapshot(download_root))
        try:
            response = soulseek.download_files(username, files)
        except Exception:
            log.warning("slskd refused the transfer from %s", username, exc_info=True)
            response = {}
        if not (response or {}).get("enqueued"):
            emit_task_event(
                task_id, "info", {"message": f"{username} rejected the transfer"}
            )
            state.abandon(number, username, "rejected")
            _restore_stash(download_root, state.best)
            run.attempt = None
            continue

        run.current = (username, [f["filename"] for f in files])
        outcome = poll_candidate_transfer(
            task_id,
            username=username,
            files=files,
            max_wait_seconds=int(remaining),
            required=required,
            download_root=download_root,
            deadline=started + TASK_DEADLINE_SECONDS,
            exclude=attempt.snapshot_for(downloads[0]) if downloads else None,
            started_keys=attempt.started,
        )
        run.current = None
        attempt.started |= outcome.started
        if outcome.reason == "cancelled":
            _discard_attempt(download_root, attempt)
            run.attempt = None
            return "cancelled"

        completed = outcome.completed
        if outcome.reason == "partial":
            emit_task_event(
                task_id,
                "info",
                {
                    "message": f"{len(outcome.failed)} files failed. Searching alternate peers..."
                },
            )
            # Alternate transfers get their own snapshot: files that appeared
            # since the candidate started are not theirs either.
            before_alternates = _disk_snapshot(download_root)
            enqueued = _search_alternate_peers(
                task_id, artist, username, outcome.failed, config
            )
            alternates = [
                _synthetic_download(
                    str(e.get("username") or ""),
                    {"filename": str(e.get("filename") or "")},
                    "",
                )
                for e in enqueued or []
            ]
            attempt.add(alternates, before_alternates)
            # Only transfers this task started count: the candidate's own
            # files plus what the alternate search enqueued.
            owned = {_transfer_key(d) for d in attempt.downloads}
            run.owned = owned
            listing = [d for d in soulseek.get_downloads() if _transfer_key(d) in owned]
            attempt.started |= {
                _transfer_key(d) for d in listing if _transfer_started(d)
            }
            recovered = [d for d in listing if _succeeded(d)]
            completed = _merge_completed(completed, recovered)
        else:
            emit_task_event(
                task_id,
                "info",
                {"message": f"Candidate from {username}: {outcome.reason}"},
            )
        attempt.completed = completed

        reason = outcome.reason
        done_keys = {_transfer_key(d) for d in completed}
        if attempt.audio_done() >= required:
            # Pre-move gate: every required file must be located strictly
            # before anything is moved.
            if _count_on_disk_audio(download_root, completed, attempt) >= required:
                state.used = attempt
                run.attempt = None
                # Leftover transfers (extra tracks, alternates still running)
                # would land later as orphans: cancel and remove them.
                _release_transfers(
                    [d for d in attempt.downloads if _transfer_key(d) not in done_keys]
                )
                return "used"
            emit_task_event(
                task_id,
                "info",
                {"message": f"Files from {username} not found on disk; next candidate"},
            )
            reason = "missing_on_disk"

        state.abandon(number, username, reason)
        _release_transfers(attempt.downloads)
        run.owned = None
        best = state.best
        if best is None or attempt.audio_done() > best.audio_done():
            state.best = attempt
            if best is not None:
                _delete_attempt_files(
                    download_root,
                    best,
                    keep=_located_paths(download_root, attempt),
                )
        else:
            _delete_attempt_files(download_root, attempt)
            _restore_stash(download_root, best)
        run.attempt = None
    return "exhausted"


def _edition_track_counts(params: dict, candidates: list[dict]) -> list[int]:
    counts = [int(n) for n in params.get("edition_track_counts") or [] if n]
    if counts:
        return counts
    # Tasks queued before the params carried them: the saved candidates'
    # expected counts are editions MusicBrainz listed.
    return sorted(
        {
            int(c.get("expected_track_count") or 0)
            for c in candidates
            if int(c.get("expected_track_count") or 0) > 0
        }
    )


def _fresh_candidates(
    task_id: str,
    params: dict,
    candidates: list[dict],
    *,
    artist: str,
    album: str,
    tried: set[str],
    upgrade_album_id: int | None,
    remaining: float,
) -> list[dict]:
    """Run the item's one last-resort Soulseek search; never raises.

    Same query, quality filter and matching as the batch search, paced by the
    shared search slot. Peers already tried and folders that cannot complete
    the album are skipped.
    """
    try:
        queries = build_search_queries(artist, album)
        if not queries:
            return []
        min_rank = 0
        if upgrade_album_id:
            quality = (
                get_album_quality_map([upgrade_album_id], include_format=True).get(
                    upgrade_album_id
                )
                or {}
            )
            min_rank = quality_rank(quality.get("format"), quality.get("bit_depth"))
        interval = float(get_int_setting("soulseek_discography_search_interval", 10))
        wait = reserve_provider_slot(SEARCH_PROVIDER, interval)
        if wait >= remaining - LAST_RESORT_SEARCH_TIMEOUT_SECONDS:
            return []
        if wait > 0:
            time.sleep(wait)
        emit_task_event(
            task_id, "info", {"message": f"Last resort: searching {queries[0]}"}
        )
        search_id = soulseek.start_search(queries[0])
        if not search_id:
            return []
        waited = 0
        while waited < LAST_RESORT_SEARCH_TIMEOUT_SECONDS:
            time.sleep(_POLL_INTERVAL_SECONDS)
            waited += _POLL_INTERVAL_SECONDS
            if is_cancelled(task_id):
                return []
            if soulseek.get_search_status(search_id).get("isComplete"):
                break
        rows = soulseek.get_search_results(
            search_id, get_setting("soulseek_quality", "flac")
        )
        matched = match_candidates(
            rows,
            artist=artist,
            title=album,
            edition_track_counts=_edition_track_counts(params, candidates),
            min_quality_rank=min_rank,
        )
    except Exception:
        log.warning(
            "Last-resort search failed for %s - %s", artist, album, exc_info=True
        )
        return []
    fresh: list[dict] = []
    for found in matched.get("candidates") or []:
        username = str(found.get("username") or "")
        if not username or username in tried or found.get("cannot_complete"):
            continue
        files = [
            {"filename": f.get("filename", ""), "size": f.get("size", 0)}
            for f in found.get("files") or []
        ]
        fresh.append(
            {
                "username": username,
                "folder": found.get("folder", ""),
                "files": files,
                "file_count": len(files),
                "expected_track_count": int(found.get("expected_track_count") or 0),
                "quality": str(found.get("quality") or ""),
            }
        )
    return fresh


def _count_on_disk_audio(
    download_root: Path, downloads: list[dict], attempt: _Attempt | None = None
) -> int:
    """Distinct audio files of these transfers on disk under the root.

    Rows with ``localPath`` use it. Otherwise a file is located strictly (by
    remote path) and, with ``attempt``, only when it was not on disk before the
    attempt's transfer.
    """
    if not download_root.is_dir():
        return 0
    found: set[Path] = set()
    for download in downloads:
        if not _is_audio(download):
            continue
        local = str(download.get("localPath") or "")
        if local:
            path: Path | None = Path(local) if Path(local).is_file() else None
        elif attempt is not None:
            path = _owned_path(download_root, download, attempt.snapshot_for(download))
        else:
            path = _locate_soulseek_download_file(download_root, download, strict=True)
        if path is not None:
            found.add(path)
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
