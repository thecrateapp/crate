"""Catalog facet tasks: ask crate-brain about the library's artists.

`sync_catalog_artist_facets` sweeps the whole library, or the artists in
`artist_ids`, once: `preview` leaves a batch for review and `apply` applies it.
`refresh_catalog_facets` runs daily while a catalog URL is configured. It sweeps
the whole library when the catalog changed version, only the artists whose
lookups are still `pending` or `error` when the version is the same, and nothing
otherwise. Enrichment queues a one-artist sync, never inline.

`catalog_facets:last_version` is the catalog version the whole library was last
swept against. It advances to the sweep's version only when all of these hold:

- the sweep covered the whole library (no `artist_ids`);
- it was a sync in `apply` mode or a refresh (in either policy mode: in `review`
  the previewed batch, or its absence, is the follow-up);
- it was not stopped;
- every block answered with one and the same version, the one `health()` gave;
- every artist found came with facet data (a catalog published without its
  facet tables answers without it; those artists are marked `error` with
  `no_facet_data`, nothing of theirs is removed, and the next daily refresh
  sweeps the whole library again until the facets are back);
- that version does not sort lower than `last_version` (a rolled-back catalog;
  `last_version` never moves backwards).

A catalog whose version sorts lower than `last_version` is never applied
automatically: an artist found without facets loses its catalog rows, so a
rolled-back catalog would otherwise empty them all. The sweep then runs in
`review` mode and `last_version` stays where it was; its preview never
supersedes previews of newer catalogs. While a batch of that older
version is still waiting for review, a full sweep against it is held: it would
only preview the same changes again.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from typing import Any

import httpx

from crate.catalog_brain.client import (
    MAX_BATCH_ITEMS,
    BrainClient,
    BrainError,
    brain_client,
)
from crate.catalog_brain.engine import run_sweep
from crate.catalog_brain.metrics import record_state_metrics, record_sweep_metrics
from crate.catalog_brain.policy import load_policy
from crate.db.cache_settings import get_setting, set_setting
from crate.db.queries.catalog_facets import (
    artists_by_ids,
    artists_for_sweep,
    previewed_batch_exists,
    states,
    status_counts,
)
from crate.db.queries.tasks import get_task, list_tasks
from crate.db.repositories.catalog_facets import set_state
from crate.task_progress import TaskProgress, emit_progress
from crate.utils import to_datetime
from crate.worker_handlers import TaskHandler, is_cancelled, run_again_later

log = logging.getLogger(__name__)

SYNC_TASK = "sync_catalog_artist_facets"
REFRESH_TASK = "refresh_catalog_facets"
LAST_VERSION_KEY = "catalog_facets:last_version"
# `mode` param of a sync -> sweep mode.
SYNC_MODES: dict[str, str] = {"preview": "review", "apply": "auto"}
# Policy mode of the enrichment trigger -> `mode` param of the queued sync.
ENRICHMENT_SYNC_MODES: dict[str, str] = {"auto": "apply", "review": "preview"}
# Batch kinds a sync may be queued with (`refresh` belongs to the refresh task).
SYNC_KINDS: tuple[str, ...] = ("sweep", "enrichment")
# How long a sweep waits for an older one to finish before trying again.
WAIT_SECONDS = 60.0
_ARTIST_PAGE = 1000
# Lookup states the refresh retries.
_OUTSTANDING_STATES = ("pending", "error")
# A sync queued by enrichment is a follow-up (AGENTS.md priorities).
ENRICHMENT_SYNC_PRIORITY = 1
_SWEEP_TASKS = (SYNC_TASK, REFRESH_TASK)
_TRANSIENT_CODES = frozenset({"timeout", "connection"})


def _version_key(version: str) -> tuple[tuple[int, int, str], ...]:
    # Numeric parts compare as numbers, any other part as text after them.
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part)
        for part in version.split("-")
    )


def version_sorts_lower(new: str, old: str) -> bool:
    """Whether catalog version `new` is older than `old`.

    Versions are dates with an optional suffix (`2026-12-04-2`): split on `-`,
    numeric parts compare as numbers (so `-10` follows `-2`) and a version that
    is a prefix of the other sorts first.
    """
    return _version_key(new) < _version_key(old)


def _usable_client() -> BrainClient | None:
    """The configured client, or None when no URL is set or the client cannot
    be built from it (a malformed setting counts as not configured)."""
    try:
        return brain_client()
    except (httpx.InvalidURL, ValueError) as error:
        log.warning("Catalog URL cannot be used (%s)", type(error).__name__)
        return None


def catalog_configured() -> bool:
    """Whether a usable catalog URL is configured."""
    client = _usable_client()
    if client is None:
        return False
    client.close()
    return True


def queue_artist_sync(artist_id: int) -> str | None:
    """Queue a one-artist sync with the enrichment policy's mode.

    Deduplicated per artist (`catalog-facets:<artist_id>`). Returns the new task
    id, or None when an identical sync is already waiting or running.
    """
    from crate.db.repositories.tasks import create_task_dedup

    mode = ENRICHMENT_SYNC_MODES[load_policy().modes["enrichment"]]
    return create_task_dedup(
        SYNC_TASK,
        {"mode": mode, "artist_ids": [artist_id], "kind": "enrichment"},
        dedup_key=f"catalog-facets:{artist_id}",
        priority=ENRICHMENT_SYNC_PRIORITY,
    )


def _created(task: dict[str, Any]) -> tuple[Any, str]:
    return (to_datetime(task.get("created_at")), str(task.get("id")))


def _older_sweep_running(task_id: str) -> bool:
    """Whether another catalog sweep created before this task is running.

    Two sweeps at once would plan the same changes twice. The older one goes
    first, so two tasks that start together never wait for each other. This is
    best effort: a task created earlier that starts after a newer one is already
    running does not wait (`started_at` is kept across re-runs, so it cannot
    order them either). The maintenance queue runs one process by default.
    """
    own = get_task(task_id)
    if own is None or own.get("created_at") is None:
        return False
    mine = _created(own)
    for task_type in _SWEEP_TASKS:
        for task in list_tasks(status="running", task_type=task_type, limit=50):
            if str(task.get("id")) == task_id or task.get("created_at") is None:
                continue
            if _created(task) < mine:
                return True
    return False


def _waiting() -> dict:
    progress = TaskProgress(phase="waiting", item="Another catalog sweep is running")
    return run_again_later(WAIT_SECONDS, progress=progress.to_json())


def _library_artists() -> list[dict[str, Any]]:
    """Every library artist (`id`, `name`, `mbid`), read in pages."""
    artists: list[dict[str, Any]] = []
    after_id = 0
    while True:
        page = artists_for_sweep(after_id, _ARTIST_PAGE)
        artists.extend(page)
        if len(page) < _ARTIST_PAGE:
            return artists
        after_id = int(page[-1]["id"])


def _outstanding_artists() -> list[dict[str, Any]]:
    """The artists whose last lookup is `pending` or `error`, read in pages."""
    ids: list[int] = []
    for status in _OUTSTANDING_STATES:
        offset = 0
        while True:
            page = states(status, _ARTIST_PAGE, offset)
            ids.extend(int(row["artist_id"]) for row in page)
            if len(page) < _ARTIST_PAGE:
                break
            offset += _ARTIST_PAGE
    return artists_by_ids(ids)


def _is_transient(error: BrainError) -> bool:
    if error.code in _TRANSIENT_CODES:
        return True
    return error.code == "http_status" and (
        error.status == 429 or (error.status or 0) >= 500
    )


def _record_sweep(summary: dict[str, Any], version: str) -> None:
    """The sweep's metrics; what cannot be recorded never fails the sweep."""
    try:
        record_sweep_metrics(summary, status_counts()["states"], version=version)
    except Exception:
        log.debug("Cannot record the sweep metrics", exc_info=True)


def _sweep(
    task_id: str,
    client: BrainClient,
    artists: Sequence[dict[str, Any]],
    *,
    version: str,
    kind: str,
    mode: str,
    may_advance: bool,
    full_library: bool,
) -> dict[str, Any]:
    """One `run_sweep` over `artists`, guarded against a rolled-back catalog,
    then the `last_version` bookkeeping described in the module docstring.

    A full-library sweep against an older catalog is held (no call) while a
    batch of that version is still waiting for review."""
    last_version = get_setting(LAST_VERSION_KEY)
    older = bool(last_version) and version_sorts_lower(version, str(last_version))
    if older and full_library and previewed_batch_exists(version):
        log.info(
            "Catalog version %s is older than %s and already awaits review; held",
            version,
            last_version,
        )
        return {
            "status": "held",
            "catalog_version": version,
            "last_version": last_version,
        }
    downgraded = older and mode == "auto"
    if downgraded:
        log.warning(
            "Catalog version %s is older than %s; sweeping in review mode",
            version,
            last_version,
        )
        mode = "review"

    progress = TaskProgress(
        phase="sweep",
        total=math.ceil(len(artists) / MAX_BATCH_ITEMS),
        item=f"Catalog {version}",
    )
    emit_progress(task_id, progress, force=True)
    blocks_started = 0

    def should_stop() -> bool:
        # Called before each block: report the blocks done, then poll.
        nonlocal blocks_started
        progress.done = blocks_started
        emit_progress(task_id, progress)
        blocks_started += 1
        return is_cancelled(task_id)

    # A rolled-back catalog's preview must not close the newer one's.
    summary = run_sweep(
        artists,
        client,
        kind=kind,
        mode=mode,
        should_stop=should_stop,
        supersede=not older,
    )
    versions = summary["catalog_versions"]
    advanced: str | None = None
    if (
        may_advance
        and not older
        and not summary["stopped"]
        and versions == [version]
        and not summary["no_facet_data"]
    ):
        set_setting(LAST_VERSION_KEY, version)
        advanced = version

    progress.done = progress.total
    progress.errors = summary["pending"] + summary["error"]
    emit_progress(task_id, progress, force=True)
    _record_sweep(summary, version)
    return {
        "status": "cancelled" if summary["stopped"] else "completed",
        "kind": kind,
        "mode": mode,
        "downgraded": downgraded,
        "catalog_version": version,
        "advanced_version": advanced,
        # Nested: its per-artist `error` count must not read as a failed task.
        "sweep": summary,
    }


def _invalid(message: str) -> dict:
    return {"status": "failed", "error": message}


def _artist_ids(raw: Any) -> list[int] | None:
    """The `artist_ids` param as ints, or None when it is malformed."""
    if not isinstance(raw, list) or not raw:
        return None
    if not all(type(value) is int and value > 0 for value in raw):
        return None
    return list(dict.fromkeys(raw))


def _handle_sync_catalog_artist_facets(
    task_id: str, params: dict, config: dict
) -> dict:
    """Sweep the library (or `artist_ids`) once, in `preview` or `apply` mode."""
    del config
    requested = params.get("mode")
    if requested not in SYNC_MODES:
        return _invalid("mode must be preview or apply")
    kind = params.get("kind", "sweep")
    if kind not in SYNC_KINDS:
        return _invalid("kind must be sweep or enrichment")
    ids: list[int] | None = None
    if "artist_ids" in params and params["artist_ids"] is not None:
        ids = _artist_ids(params["artist_ids"])
        if ids is None:
            return _invalid("artist_ids must be a non-empty list of artist ids")

    if is_cancelled(task_id):
        return {"status": "cancelled"}
    if _older_sweep_running(task_id):
        return _waiting()
    client = _usable_client()
    if client is None:
        return {"status": "skipped", "reason": "not_configured"}
    with client:
        try:
            version = client.health()
        except BrainError as error:
            log.warning("Catalog unavailable for a facet sync (%s)", error.code)
            if ids is not None:
                # The refresh retries lookups left pending or failed.
                state = "pending" if _is_transient(error) else "error"
                for artist in artists_by_ids(ids):
                    if artist.get("mbid"):
                        set_state(
                            int(artist["id"]),
                            state,
                            catalog_version=None,
                            name_match=None,
                            error_code=error.code,
                        )
            return {"status": "unavailable", "reason": error.code}
        artists = artists_by_ids(ids) if ids is not None else _library_artists()
        return _sweep(
            task_id,
            client,
            artists,
            version=version,
            kind=kind,
            mode=SYNC_MODES[requested],
            may_advance=ids is None and requested == "apply",
            full_library=ids is None,
        )


def _queue_registry_sync(version: str) -> None:
    """Queue the registry mirror sync when the mirror is not at `version`.

    Deduplicated, and never a reason for the refresh to fail: the mirror feeds
    the Scenes and Labels tabs, nothing else.
    """
    try:
        from crate.db.queries.catalog_registry import current_version
        from crate.db.repositories.tasks import create_task_dedup
        from crate.task_dedup_keys import CATALOG_REGISTRY_SYNC_DEDUP_KEY

        if current_version() == version:
            return
        create_task_dedup(
            "sync_catalog_registry",
            {},
            dedup_key=CATALOG_REGISTRY_SYNC_DEDUP_KEY,
        )
    except Exception as error:  # noqa: BLE001 - best effort, see above
        log.warning("Could not queue the registry sync (%s)", type(error).__name__)


def _handle_refresh_catalog_facets(task_id: str, params: dict, config: dict) -> dict:
    """With the mode of the `refresh` policy: sweep the library when the catalog
    changed version, or only the artists left `pending` or `error` when it did
    not. Such a partial sweep never moves `last_version`."""
    del params, config
    if is_cancelled(task_id):
        return {"status": "cancelled"}
    if _older_sweep_running(task_id):
        return _waiting()
    client = _usable_client()
    if client is None:
        return {"status": "skipped", "reason": "not_configured"}
    with client:
        try:
            version = client.health()
        except BrainError as error:
            log.warning("Catalog unavailable for the facet refresh (%s)", error.code)
            return {"status": "unavailable", "reason": error.code}
        mode = load_policy().modes["refresh"]
        _queue_registry_sync(version)
        if version != get_setting(LAST_VERSION_KEY):
            return _sweep(
                task_id,
                client,
                _library_artists(),
                version=version,
                kind="refresh",
                mode=mode,
                may_advance=True,
                full_library=True,
            )
        counts = status_counts()["states"]
        if not any(counts[status] for status in _OUTSTANDING_STATES):
            try:
                record_state_metrics(counts, version=version)
            except Exception:
                log.debug("Cannot record the state metrics", exc_info=True)
            return {"status": "unchanged", "catalog_version": version}
        return _sweep(
            task_id,
            client,
            _outstanding_artists(),
            version=version,
            kind="refresh",
            mode=mode,
            may_advance=False,
            full_library=False,
        )


CATALOG_FACETS_TASK_HANDLERS: dict[str, TaskHandler] = {
    SYNC_TASK: _handle_sync_catalog_artist_facets,
    REFRESH_TASK: _handle_refresh_catalog_facets,
}


__all__ = [
    "CATALOG_FACETS_TASK_HANDLERS",
    "LAST_VERSION_KEY",
    "REFRESH_TASK",
    "SYNC_TASK",
    "catalog_configured",
    "queue_artist_sync",
    "version_sorts_lower",
]
