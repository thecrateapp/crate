"""Live slskd progress of Soulseek discography items.

The download worker reports the peer it is trying in the item's
``result.download_status`` (username, folder and the candidate's files). Here
those files are matched against slskd transfers by ``(username, full path)``.
The batch GET gets a compact summary per item from a single slskd call; the
per-file detail is read only for one item, when the admin expands its row.
Nothing here writes anywhere.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from crate import soulseek

log = logging.getLogger(__name__)

# The batch GET is polled every 5 s: a slow slskd must not hold it for long,
# but a busy one (heavy searches, long transfer history) still answers the
# worker's 10 s reads, so stay just below them rather than flag it as down.
SLSKD_TIMEOUT_SECONDS = 8.0

FileState = Literal["completed", "failed", "downloading", "queued", "pending"]


def _normalize_path(value: str) -> str:
    return value.replace("\\", "/").strip("/").casefold()


def _basename(path: str) -> str:
    return path.replace("\\", "/").split("/")[-1]


def _int(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def transfer_state(state: str) -> FileState:
    """Map an slskd transfer state to the state the admin sees.

    Same success and failure rules as the batch download worker:
    ``Completed`` without ``Succeeded`` is a failure.
    """
    if "Succeeded" in state:
        return "completed"
    if "Completed" in state or "Errored" in state or "Rejected" in state:
        return "failed"
    if "InProgress" in state or "Initializing" in state:
        return "downloading"
    if "Queued" in state or "Requested" in state:
        return "queued"
    return "pending"


def download_status(item: dict) -> dict:
    result = item.get("result")
    status = result.get("download_status") if isinstance(result, dict) else None
    return status if isinstance(status, dict) else {}


def abandoned_peers(item: dict) -> list[dict]:
    """Peers the item's download abandoned, while running or once finished.

    A running download reports them in ``download_status``; the final result
    keeps them next to its own fields.
    """
    result = item.get("result")
    status = download_status(item)
    source = status.get("abandoned")
    if source is None and isinstance(result, dict):
        source = result.get("abandoned")
    return [entry for entry in source or [] if isinstance(entry, dict)]


def is_live(item: dict) -> bool:
    """The item's download task is transferring from a known peer."""
    status = download_status(item)
    return (
        item.get("status") == "downloading"
        and status.get("phase") == "trying"
        and bool(status.get("username"))
    )


def _current_files(item: dict, status: dict) -> list[dict] | None:
    files = status.get("files")
    if isinstance(files, list) and files:
        return [f for f in files if isinstance(f, dict) and f.get("filename")]
    # A task started before the worker reported its files: the saved candidate
    # of the same peer and folder has them. Last-resort peers are not saved.
    username = status.get("username")
    folder = status.get("folder") or ""
    for candidate in item.get("candidates") or []:
        if not isinstance(candidate, dict) or candidate.get("username") != username:
            continue
        if folder and candidate.get("folder") != folder:
            continue
        saved = [
            f
            for f in candidate.get("files") or []
            if isinstance(f, dict) and f.get("filename")
        ]
        if saved:
            return saved
    return None


def _file_transfer(path: str, size: int, row: dict | None) -> dict:
    state: FileState = transfer_state(str(row.get("state") or "")) if row else "pending"
    size = size or (_int(row.get("size")) if row else 0)
    if state == "completed":
        done = size
    elif state == "downloading" and row is not None:
        done = min(_int(row.get("bytesTransferred")), size) if size else 0
    else:
        # Queued files report handshake bytes and failed ones are redone
        # elsewhere: neither counts as downloaded.
        done = 0
    return {
        "filename": _basename(path),
        "path": path,
        "size": size,
        "bytes_transferred": done,
        "percent": round(done * 100 / size, 1) if size else 0.0,
        "speed": _int(row.get("averageSpeed")) if row and state == "downloading" else 0,
        "state": state,
    }


def current_transfers(item: dict, downloads: list[dict]) -> list[dict]:
    """Per-file transfer of the peer an item is downloading from.

    ``downloads`` are ``soulseek.get_downloads`` rows. Files are matched by
    ``(username, normalised full path)``; a file slskd does not list yet is
    ``pending``. Without a known file list (a last-resort peer of a task
    started before files were reported), the peer's slskd rows under the
    reported folder are used, or all of them when no folder is known.
    """
    status = download_status(item)
    username = str(status.get("username") or "")
    rows = {
        _normalize_path(str(row.get("fullPath") or "")): row
        for row in downloads
        if row.get("username") == username
    }
    files = _current_files(item, status)
    if files is None:
        folder = _normalize_path(str(status.get("folder") or ""))
        return [
            _file_transfer(str(row.get("fullPath") or ""), 0, row)
            for path, row in rows.items()
            if not folder or path.startswith(f"{folder}/")
        ]
    return [
        _file_transfer(
            str(f["filename"]),
            _int(f.get("size")),
            rows.get(_normalize_path(str(f["filename"]))),
        )
        for f in files
    ]


def summarize(transfers: list[dict], status: dict) -> dict:
    return {
        "files_done": sum(1 for t in transfers if t["state"] == "completed"),
        "files_failed": sum(1 for t in transfers if t["state"] == "failed"),
        "files_total": len(transfers),
        "bytes_done": sum(t["bytes_transferred"] for t in transfers),
        "bytes_total": sum(t["size"] for t in transfers),
        "speed": sum(t["speed"] for t in transfers),
        "attempt": _int(status.get("attempt")) or None,
        "attempts": _int(status.get("attempts")) or None,
    }


def with_progress(batch: dict) -> dict:
    """The batch with ``progress`` on each item and ``slskd_available``.

    slskd is read once, and only when some item is live. ``slskd_available``
    is ``None`` when it was not needed; when it could not be read, it is
    ``False`` and every ``progress`` stays ``None``.
    """
    items: list[dict[str, Any]] = [
        {**item, "progress": None} for item in batch.get("items") or []
    ]
    live = [item for item in items if is_live(item)]
    available: bool | None = None
    if live:
        try:
            downloads = soulseek.fetch_downloads(timeout=SLSKD_TIMEOUT_SECONDS)
            summaries = (
                {
                    id(item): summarize(
                        current_transfers(item, downloads), download_status(item)
                    )
                    for item in live
                }
                if downloads is not None
                else None
            )
        except Exception:
            # An unexpected slskd payload must not take the batch GET down.
            log.warning("Could not read live Soulseek progress", exc_info=True)
            summaries = None
        available = summaries is not None
        for item in live:
            item["progress"] = (summaries or {}).get(id(item))
    return {**batch, "items": items, "slskd_available": available}


def item_transfers(item: dict) -> dict:
    """What the expanded row of an item shows, read from slskd if it is live."""
    status = download_status(item)
    live = is_live(item)
    payload: dict[str, Any] = {
        "item_id": item["id"],
        "item_status": str(item.get("status") or ""),
        "live": live,
        "slskd_available": None,
        "phase": status.get("phase"),
        "username": status.get("username") or None,
        "folder": status.get("folder") or None,
        "quality": status.get("quality") or None,
        "attempt": _int(status.get("attempt")) or None,
        "attempts": _int(status.get("attempts")) or None,
        "last_resort": bool(status.get("last_resort")),
        "abandoned": abandoned_peers(item),
        "files": [],
        "progress": None,
    }
    if not live:
        return payload
    try:
        downloads = soulseek.fetch_downloads(timeout=SLSKD_TIMEOUT_SECONDS)
        transfers = (
            current_transfers(item, downloads) if downloads is not None else None
        )
        progress = summarize(transfers, status) if transfers is not None else None
    except Exception:
        log.warning(
            "Could not read the Soulseek transfers of item %s",
            item.get("id"),
            exc_info=True,
        )
        transfers = progress = None
    payload["slskd_available"] = transfers is not None
    if transfers is not None:
        payload["files"] = transfers
        payload["progress"] = progress
    return payload


__all__ = [
    "SLSKD_TIMEOUT_SECONDS",
    "abandoned_peers",
    "current_transfers",
    "download_status",
    "is_live",
    "item_transfers",
    "summarize",
    "transfer_state",
    "with_progress",
]
