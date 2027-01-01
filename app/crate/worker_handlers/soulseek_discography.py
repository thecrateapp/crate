"""Driver task for Soulseek discography batches.

Each run does one bounded action and gives its worker back with
``run_again_later``: a search phase (one Soulseek search per run, paced by a
global Redis slot) and a download phase (reconcile, then dispatch
``soulseek_download`` under the batch quota).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import musicbrainzngs

from crate import soulseek
from crate.acquisition_tasks import build_soulseek_discography_download_params
from crate.db.cache_settings import get_int_setting, get_setting
from crate.db.jobs.soulseek_discography import (
    cancel_discography_batch_by_driver,
    claim_and_enqueue_discography_download,
    get_next_search_item,
    reconcile_discography_downloads,
    set_discography_batch_state,
    update_discography_item,
)
from crate.db.queries.soulseek_discography import (
    count_active_manual_download_tasks,
    get_discography_batch,
)
from crate.db.repositories.library import get_album_quality_map
from crate.provider_rate_limits import reserve_provider_slot
from crate.soulseek_discography_matching import (
    batch_download_quota,
    build_search_queries,
    match_candidates,
    quality_rank,
    spread_candidates_across_peers,
)
from crate.task_progress import TaskProgress, emit_progress
from crate.worker_handlers import TaskHandler, is_cancelled, run_again_later

log = logging.getLogger(__name__)

SEARCH_PROVIDER = "soulseek_search"
SEARCH_POLL_SECONDS = 5
SEARCH_TIMEOUT_SECONDS = 45
MUSICBRAINZ_RETRY_SECONDS = 300
SOULSEEK_RETRY_SECONDS = 300
DISPATCH_POLL_SECONDS = 15
CONTINUE_SECONDS = 1
STALE_SLOT_MIN_GRACE_SECONDS = 60

_UNRESOLVED_SEARCH_STATUSES = ("pending", "searching")
_DOWNLOAD_ACTIVE_STATUSES = ("queued", "downloading")


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _search_progress(
    items: list[dict], title: str, *, extra_done: int = 0
) -> TaskProgress:
    resolved = sum(
        1 for item in items if item.get("status") not in _UNRESOLVED_SEARCH_STATUSES
    )
    return TaskProgress(
        phase="searching",
        done=resolved + extra_done,
        total=len(items),
        item=title,
    )


class _BatchCancelled(Exception):
    """A write was refused because the batch was cancelled or interrupted."""


def _set_batch_state(*args, **kwargs) -> None:
    if set_discography_batch_state(*args, **kwargs) is False:
        raise _BatchCancelled


def _update_item(*args, **kwargs) -> None:
    if update_discography_item(*args, **kwargs) is False:
        raise _BatchCancelled


def _wait(task_id: str, seconds: float, progress: TaskProgress) -> dict:
    emit_progress(task_id, progress, force=True)
    return run_again_later(seconds, progress=progress.to_json())


def _cancel_batch(batch_id: str, task_id: str) -> dict:
    # Same release as the cancel endpoint: pending children are cancelled, dead
    # downloads fail, unstarted items are skipped, live downloads keep going. A
    # batch already cancelled or interrupted is left as it is.
    cancel_discography_batch_by_driver(batch_id, task_id)
    return {"status": "cancelled"}


def _finish_search(batch: dict) -> dict:
    batch_id = batch["id"]
    fresh = get_discography_batch(batch_id) or batch
    items = fresh["items"]
    chosen = spread_candidates_across_peers(
        [
            {
                "id": item["id"],
                "status": item["status"],
                "candidates": item.get("candidates") or [],
            }
            for item in items
        ]
    )
    for item_id, index in chosen.items():
        _update_item(item_id, selected_candidate=index)
    # Nothing to review: a batch left in review would block the artist forever.
    has_candidates = any(item.get("candidates") for item in items)
    status = "review" if has_candidates else "done"
    _set_batch_state(batch_id, status=status)
    counts = {"found": 0, "doubtful": 0, "not_found": 0}
    for item in items:
        if item["status"] in counts:
            counts[item["status"]] += 1
    return {"status": status, **counts}


def _ensure_edition_track_counts(task_id: str, batch: dict, item: dict) -> dict | None:
    """Fetch the edition track counts; return a wait result when MusicBrainz is down.

    A network failure (including the shared cooldown) waits and retries; a
    response error (e.g. a merged or deleted release group) searches without
    edition counts.
    """
    if item.get("edition_track_counts") is not None:
        return None
    from crate.musicbrainz_ext import get_release_group_track_counts

    try:
        counts = get_release_group_track_counts(item["release_group_mbid"])
    except musicbrainzngs.NetworkError:
        progress = _search_progress(batch["items"], "Waiting for MusicBrainz")
        return _wait(task_id, MUSICBRAINZ_RETRY_SECONDS, progress)
    except musicbrainzngs.ResponseError:
        log.info(
            "MusicBrainz has no editions for release group %s",
            item["release_group_mbid"],
        )
        counts = []
    _update_item(item["id"], edition_track_counts=counts)
    item["edition_track_counts"] = counts
    return None


def _soulseek_ready() -> bool:
    """True when slskd is connected to the Soulseek server and logged in."""
    status = soulseek.get_status()
    return bool(status.get("connected")) and bool(status.get("loggedIn"))


def _start_item_search(task_id: str, batch: dict, item: dict) -> dict:
    batch_id = batch["id"]
    title = item["title"]
    progress = _search_progress(batch["items"], title)
    next_search_at = batch.get("next_search_at")
    now = datetime.now(timezone.utc)
    interval = float(get_int_setting("soulseek_discography_search_interval", 10))
    if next_search_at is not None and (
        now - _as_utc(next_search_at)
    ).total_seconds() > max(interval, STALE_SLOT_MIN_GRACE_SECONDS):
        # Booked so long ago (a crash, a late resume) that the reservation has
        # lapsed and other batches may have searched since: book a fresh slot.
        # The floor keeps a driver requeued a little late on a busy worker from
        # rebooking (and pushing the shared slot forward) on every run.
        next_search_at = None

    if next_search_at is None:
        wait = reserve_provider_slot(SEARCH_PROVIDER, interval)
        if wait > 0:
            _set_batch_state(batch_id, next_search_at=now + timedelta(seconds=wait))
            return _wait(task_id, wait, progress)
    else:
        remaining = (_as_utc(next_search_at) - now).total_seconds()
        if remaining > 0:
            return _wait(task_id, remaining, progress)
        # The slot was reserved by an earlier run: search without reserving again.

    queries = build_search_queries(batch["artist_name"], title)
    index = min(int(item.get("search_query_index") or 0), max(len(queries) - 1, 0))
    search_id = soulseek.start_search(queries[index]) if queries else None
    _set_batch_state(batch_id, next_search_at=None)
    if search_id is None:
        if not _soulseek_ready():
            # slskd is down, offline or logged out: wait instead of failing every album.
            return _wait(
                task_id,
                SOULSEEK_RETRY_SECONDS,
                _search_progress(batch["items"], "Waiting for Soulseek"),
            )
        _update_item(item["id"], status="not_found", error="soulseek unavailable")
        progress = _search_progress(batch["items"], title, extra_done=1)
        return _wait(task_id, CONTINUE_SECONDS, progress)
    _update_item(
        item["id"],
        status="searching",
        search_id=search_id,
        search_started_at=now,
    )
    return _wait(task_id, SEARCH_POLL_SECONDS, progress)


def _local_quality_rank(item: dict) -> int:
    album_id = item.get("local_album_id")
    if not album_id:
        return 0
    quality = get_album_quality_map([album_id], include_format=True).get(album_id) or {}
    return quality_rank(quality.get("format"), quality.get("bit_depth"))


def _collect_search_results(task_id: str, batch: dict, item: dict) -> dict:
    title = item["title"]
    progress = _search_progress(batch["items"], title)
    search_id = item["search_id"]
    started_at = item.get("search_started_at")
    elapsed = (
        (datetime.now(timezone.utc) - _as_utc(started_at)).total_seconds()
        if started_at
        else SEARCH_TIMEOUT_SECONDS
    )
    if elapsed < SEARCH_TIMEOUT_SECONDS:
        status = soulseek.get_search_status(search_id)
        if not status.get("isComplete"):
            return _wait(task_id, SEARCH_POLL_SECONDS, progress)

    rows = soulseek.get_search_results(
        search_id, get_setting("soulseek_quality", "flac")
    )
    result = match_candidates(
        rows,
        artist=batch["artist_name"],
        title=title,
        edition_track_counts=item.get("edition_track_counts") or [],
        min_quality_rank=_local_quality_rank(item) if item.get("upgrade") else 0,
    )
    query_index = int(item.get("search_query_index") or 0)
    if not result["candidates"] and query_index == 0:
        _update_item(item["id"], search_query_index=1, search_id=None)
        return _wait(task_id, CONTINUE_SECONDS, progress)
    _update_item(item["id"], status=result["status"], candidates=result["candidates"])
    progress = _search_progress(batch["items"], title, extra_done=1)
    return _wait(task_id, CONTINUE_SECONDS, progress)


def _search_phase(task_id: str, batch: dict) -> dict:
    item = get_next_search_item(batch["id"])
    if item is None:
        return _finish_search(batch)
    waiting = _ensure_edition_track_counts(task_id, batch, item)
    if waiting is not None:
        return waiting
    if not item.get("search_id"):
        return _start_item_search(task_id, batch, item)
    return _collect_search_results(task_id, batch, item)


def _download_phase(task_id: str, batch: dict) -> dict:
    from crate.actors import DOWNLOAD_SEM_MAX, DOWNLOAD_TASK_TYPES

    batch_id = batch["id"]
    reconcile_discography_downloads(batch_id)
    quota = batch_download_quota(
        DOWNLOAD_SEM_MAX, count_active_manual_download_tasks(DOWNLOAD_TASK_TYPES)
    )
    claim_and_enqueue_discography_download(
        batch_id,
        quota=quota,
        build_task_params=build_soulseek_discography_download_params,
    )

    items = (get_discography_batch(batch_id) or batch)["items"]
    dispatched = [
        item
        for item in items
        if item["status"] in (*_DOWNLOAD_ACTIVE_STATUSES, "completed", "failed")
    ]
    pending = [i for i in dispatched if i["status"] in _DOWNLOAD_ACTIVE_STATUSES]
    completed = sum(1 for i in dispatched if i["status"] == "completed")
    failed = sum(1 for i in dispatched if i["status"] == "failed")
    if pending:
        progress = TaskProgress(
            phase="downloading", done=completed + failed, total=len(dispatched)
        )
        return _wait(task_id, DISPATCH_POLL_SECONDS, progress)
    _set_batch_state(batch_id, status="done")
    return {"status": "done", "completed": completed, "failed": failed}


def _handle_soulseek_discography(task_id: str, params: dict, config: dict) -> dict:
    batch_id = str(params["batch_id"])
    batch = get_discography_batch(batch_id)
    if batch is None:
        return {"status": "skipped", "reason": "batch not found"}
    status = batch["status"]
    if status not in ("searching", "downloading"):
        return {"status": "skipped"}
    owner = batch.get("task_id")
    if owner and str(owner) != str(task_id):
        # A superseded driver (the batch now points at another task) must not
        # write, not even to cancel the batch.
        return {"status": "skipped"}
    if is_cancelled(task_id):
        return _cancel_batch(batch_id, task_id)
    try:
        if status == "searching":
            return _search_phase(task_id, batch)
        return _download_phase(task_id, batch)
    except _BatchCancelled:
        # The batch was cancelled while this run was working: stop without writes.
        return {"status": "cancelled"}


SOULSEEK_DISCOGRAPHY_TASK_HANDLERS: dict[str, TaskHandler] = {
    "soulseek_discography": _handle_soulseek_discography,
}
