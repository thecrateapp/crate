"""Receiver-side snapshot bootstrap (FED3).

``download_block`` fetches one block of a peer's snapshot generation over a
signed request and returns its bytes only after their size and SHA-256 match
the manifest. It never writes: callers decode the bytes (``decode_block``) and
hand the items to ``apply_snapshot_block``, so a corrupt, truncated, oversized
or malformed block is rejected before any database write.

``run_snapshot_bootstrap`` drives one whole import for the catalog sync task:
fetch the manifest (polling while the owner builds it), resume at the import's
``next_block``, apply each verified block and publish. Every database call runs
in its own transaction (no ``session=``) so a ``superseded`` or ``failed`` mark
commits even when the call then raises. Block tokens and download URLs are
never logged or returned in an error.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

import httpx

from crate.federation import client as federation_client
from crate.federation.client import SignedFederationClient, get_shared_client
from crate.federation.leases import CatalogAccessRevoked
from crate.federation.snapshot_format import (
    SNAPSHOT_CONTRACT,
    SNAPSHOT_MAX_BLOCK_BYTES,
    SNAPSHOT_SCHEMA_VERSION,
    SnapshotBlockRejected,
    SnapshotPending,
    SnapshotRetired,
    SnapshotScopeChanged,
    block_digest,
    decode_block,
)

log = logging.getLogger(__name__)

SNAPSHOT_PENDING_POLL_S = 10
SNAPSHOT_PENDING_MAX_S = 300
# One catalog-sync run waits at most this long, in total across its peers,
# for owners that answer ``snapshot_pending``; later pending peers fall back to
# the manifest bootstrap at once.
SNAPSHOT_PENDING_RUN_BUDGET_S = 300
SNAPSHOT_MANIFEST_PATH = "/api/federation/v1/catalog/snapshot"
# A corrupt block is downloaded this many times before the import is failed.
_BLOCK_ATTEMPTS = 2
_UNSUPPORTED_STATUSES = frozenset({403, 404, 405})
_MANIFEST_KEYS = (
    "generation_uid",
    "scope_digest",
    "watermark",
    "total_items",
    "delta_cursor",
    "blocks",
)
# Patched by tests; the pending poll never really sleeps there.
_sleep = time.sleep
_monotonic = time.monotonic

BLOCK_TIMEOUT = httpx.Timeout(60.0, connect=10.0)
_GONE_BODY_LIMIT = 64 * 1024
_GONE_CODES: dict[str, type[RuntimeError]] = {
    "snapshot_scope_changed": SnapshotScopeChanged,
    "snapshot_retired": SnapshotRetired,
}


def _block_client(peer: dict, local_node: dict) -> SignedFederationClient:
    return SignedFederationClient(
        base_url=str(peer["api_base_url"]),
        node_id=str(local_node["node_uid"]),
        key_id=str(local_node["active_key_id"]),
        private_key_ref=str(local_node["private_key_ref"]),
        timeout=BLOCK_TIMEOUT,
        client=get_shared_client(BLOCK_TIMEOUT),
    )


def _raise_gone(response: httpx.Response) -> None:
    """Map a 410 ``{"code": ...}`` body; anything else is an HTTP error."""
    body = bytearray()
    for chunk in response.iter_bytes():
        body += chunk
        if len(body) > _GONE_BODY_LIMIT:
            break
    try:
        payload = json.loads(bytes(body[:_GONE_BODY_LIMIT]))
    except (ValueError, RecursionError):
        payload = None
    code = payload.get("code") if isinstance(payload, dict) else None
    error = _GONE_CODES.get(str(code)) if code else None
    if error is not None:
        message = payload.get("message") if isinstance(payload, dict) else None
        raise error(str(message or code))
    response.raise_for_status()


def download_block(
    peer: dict, local_node: dict, block: dict, *, generation_uid: str
) -> bytes:
    """Download one snapshot block and return it once size and digest match.

    Reading stops as soon as the body exceeds the manifest's ``bytes`` (never
    more than ``SNAPSHOT_MAX_BLOCK_BYTES``). Raises ``SnapshotBlockRejected`` on
    a size or digest mismatch, ``SnapshotScopeChanged`` / ``SnapshotRetired``
    for a 410 with that code, and ``httpx.HTTPStatusError`` for any other
    non-2xx answer (403 ``invalid_snapshot_token`` included).
    """
    expected = int(block["bytes"])
    if expected < 0 or expected > SNAPSHOT_MAX_BLOCK_BYTES:
        raise SnapshotBlockRejected(
            f"Manifest declares block {block['index']} at {expected} bytes, "
            "outside the block size limit"
        )
    # expected <= SNAPSHOT_MAX_BLOCK_BYTES, so this also caps the read there.
    limit = expected
    path = (
        "/api/federation/v1/catalog/snapshot/blocks/"
        f"{quote(str(generation_uid), safe='')}/{int(block['index'])}"
        f"?token={quote(str(block['token']), safe='')}"
    )
    data = bytearray()
    with _block_client(peer, local_node) as client, client.stream(path) as response:
        if response.status_code == 410:
            _raise_gone(response)
        response.raise_for_status()
        for chunk in response.iter_bytes():
            data += chunk
            if len(data) > limit:
                raise SnapshotBlockRejected(
                    f"Block {block['index']} is larger than the manifest declares"
                )
    if len(data) != expected:
        raise SnapshotBlockRejected(
            f"Block {block['index']} is truncated ({len(data)} of {expected} bytes)"
        )
    if block_digest(bytes(data)) != str(block["sha256"]):
        raise SnapshotBlockRejected(f"Block {block['index']} checksum mismatch")
    return bytes(data)


def _valid_manifest(payload: Any) -> bool:
    if not isinstance(payload, dict) or payload.get("contract") != SNAPSHOT_CONTRACT:
        return False
    try:
        if int(payload.get("schema_version") or 0) > SNAPSHOT_SCHEMA_VERSION:
            return False
    except (TypeError, ValueError):
        return False
    if any(payload.get(key) in (None, "") for key in _MANIFEST_KEYS):
        return False
    blocks = payload["blocks"]
    return isinstance(blocks, list) and all(
        isinstance(block, dict)
        and all(key in block for key in ("index", "items", "bytes", "sha256", "token"))
        for block in blocks
    )


def fetch_snapshot_manifest(peer: dict, local_node: dict) -> dict | None:
    """Fetch the owner's snapshot manifest for this peer.

    Returns ``None`` when the owner does not offer one to us: a 404 without
    ``snapshot_pending`` (an older owner), a 403, a 405, a newer
    ``schema_version`` or any answer that is not a snapshot manifest. The
    caller then falls back to the manifest bootstrap. A 5xx answer or a
    network error also returns ``None``: an owner whose snapshot endpoint is
    broken but whose manifest works still bootstraps. Raises
    ``SnapshotPending`` while the owner is still building it, and
    ``CatalogAccessRevoked`` on a 401: the owner no longer knows or trusts us
    (FED4). A 403 keeps its FED3 meaning; a revoked owner then refuses the
    manifest bootstrap too, which revokes.
    """
    try:
        response = federation_client.federated_get(
            base_url=peer["api_base_url"],
            path=SNAPSHOT_MANIFEST_PATH,
            node_id=local_node["node_uid"],
            key_id=local_node["active_key_id"],
            private_key_ref=local_node["private_key_ref"],
        )
    except httpx.HTTPError as exc:
        log.warning(
            "Snapshot manifest from peer %s unavailable (%s); using the manifest "
            "bootstrap",
            peer.get("node_uid"),
            type(exc).__name__,
        )
        return None
    status = int(response.status_code)
    if status == 401:
        raise CatalogAccessRevoked(status)
    if status >= 500:
        log.warning(
            "Snapshot manifest from peer %s unavailable (HTTP 5xx); using the "
            "manifest bootstrap",
            peer.get("node_uid"),
        )
        return None
    if status == 404:
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict) and payload.get("code") == "snapshot_pending":
            raise SnapshotPending(str(payload.get("message") or "snapshot_pending"))
        return None
    if status in _UNSUPPORTED_STATUSES:
        return None
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload if _valid_manifest(payload) else None


def pending_run_deadline() -> float:
    """Monotonic deadline for one catalog-sync run's shared pending budget."""
    return _monotonic() + SNAPSHOT_PENDING_RUN_BUDGET_S


def _await_manifest(
    peer: dict,
    local_node: dict,
    should_stop: Callable[[], bool],
    pending_deadline: float | None = None,
) -> tuple[str, dict | None]:
    """Return ``("ready", manifest)`` or ``("unsupported" | "pending" | "stopped", None)``.

    A pending owner is polled for at most ``SNAPSHOT_PENDING_MAX_S`` and never
    past ``pending_deadline`` (the run's shared budget, a ``_monotonic`` time).
    """
    waited = 0
    while True:
        try:
            manifest = fetch_snapshot_manifest(peer, local_node)
        except SnapshotPending:
            if should_stop():
                return "stopped", None
            if waited >= SNAPSHOT_PENDING_MAX_S or (
                pending_deadline is not None and _monotonic() >= pending_deadline
            ):
                return "pending", None
            _sleep(SNAPSHOT_PENDING_POLL_S)
            waited += SNAPSHOT_PENDING_POLL_S
            continue
        return ("ready", manifest) if manifest is not None else ("unsupported", None)


def _download_items(
    peer: dict, local_node: dict, block: dict, *, generation_uid: str
) -> list[dict]:
    """Download and decode one block, retrying a rejected one once.

    HTTP errors are re-raised without the request URL, which carries the
    block token.
    """
    for attempt in range(1, _BLOCK_ATTEMPTS + 1):
        try:
            data = download_block(
                peer, local_node, block, generation_uid=generation_uid
            )
            return decode_block(data)
        except SnapshotBlockRejected:
            if attempt >= _BLOCK_ATTEMPTS:
                raise
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(
                f"snapshot block {block['index']} download failed with HTTP "
                f"{exc.response.status_code}"
            ) from None
        except httpx.HTTPError as exc:
            raise RuntimeError(
                f"snapshot block {block['index']} download failed "
                f"({type(exc).__name__})"
            ) from None
    raise AssertionError("unreachable")  # pragma: no cover


def _import_generation(
    peer: dict,
    local_node: dict,
    manifest: dict,
    *,
    sync_generation: int,
    should_stop: Callable[[], bool],
    on_progress: Callable[[int], None] | None,
    force_full: bool,
) -> dict:
    """Import one manifest; ``SnapshotScopeChanged``/``SnapshotRetired`` propagate."""
    from crate.db.jobs.federation_snapshot_import import (
        SnapshotIncomplete,
        SnapshotOutOfOrder,
        SnapshotSuperseded,
        apply_snapshot_block,
        begin_snapshot_import,
        fail_snapshot_import,
        publish_snapshot_import,
    )

    node_uid = str(peer["node_uid"])
    generation_uid = str(manifest["generation_uid"])

    def give_up(reason: str, error: Exception) -> dict:
        fail_snapshot_import(
            node_uid, generation_uid, str(error), sync_generation=sync_generation
        )
        log.warning(
            "Snapshot import %s from peer %s failed (%s); using the manifest bootstrap",
            generation_uid,
            node_uid,
            reason,
        )
        return {"status": "unsupported", "reason": reason}

    try:
        row = begin_snapshot_import(node_uid, manifest, sync_generation=sync_generation)
    except SnapshotSuperseded:
        return {"status": "unsupported", "reason": "superseded"}
    except ValueError as exc:
        # The owner changed a generation's layout between manifests; the
        # stored import of that generation (if any) can never complete.
        return give_up("invalid_manifest", exc)

    if row["status"] == "published" and force_full:
        # An explicit repair (FED-D10) must re-verify every row: the already
        # published generation would download and tombstone nothing.
        return {"status": "unsupported", "reason": "already_published"}
    if row["status"] != "published":
        next_block = int(row["next_block"])
        applied = int(row["items_applied"] or 0)
        for block in sorted(manifest["blocks"], key=lambda b: int(b["index"])):
            index = int(block["index"])
            if index < next_block:
                continue
            if should_stop():
                return {
                    "status": "stopped",
                    "generation_uid": generation_uid,
                    "next_block": index,
                }
            try:
                items = _download_items(
                    peer, local_node, block, generation_uid=generation_uid
                )
                applied += apply_snapshot_block(
                    node_uid=node_uid,
                    generation_uid=generation_uid,
                    block_index=index,
                    items=items,
                    sync_generation=sync_generation,
                )
            except SnapshotSuperseded:
                return {"status": "unsupported", "reason": "superseded"}
            except (SnapshotBlockRejected, SnapshotOutOfOrder) as exc:
                return give_up("block_rejected", exc)
            if on_progress is not None:
                on_progress(applied)
        try:
            published = publish_snapshot_import(
                node_uid=node_uid,
                generation_uid=generation_uid,
                sync_generation=sync_generation,
            )
        except SnapshotSuperseded:
            return {"status": "unsupported", "reason": "superseded"}
        except SnapshotIncomplete as exc:
            return give_up("incomplete", exc)
    else:
        published = {
            "items": int(row["items_applied"] or 0),
            "tombstoned": 0,
            "watermark": int(row["watermark"]),
        }
    return {
        "status": "published",
        "generation_uid": generation_uid,
        "delta_cursor": str(manifest["delta_cursor"]),
        "watermark": int(published["watermark"]),
        "items": int(published["items"]),
        "tombstoned": int(published.get("tombstoned") or 0),
    }


def run_snapshot_bootstrap(
    peer: dict,
    local_node: dict,
    *,
    sync_generation: int,
    should_stop: Callable[[], bool],
    on_progress: Callable[[int], None] | None = None,
    force_full: bool = False,
    pending_deadline: float | None = None,
) -> dict:
    """Bootstrap the peer's replica from its catalogue snapshot.

    Returns a dict whose ``status`` is:

    * ``published``: the replica is the generation at ``watermark``; catch up
      with deltas from ``delta_cursor``. ``items`` counts its rows.
    * ``unsupported``: use the manifest bootstrap. The owner offers no
      snapshot, the cursor already passed its watermark (``reason``
      ``superseded``), its generation is already published and
      ``force_full`` asks for a repair (``already_published``), or a block
      was rejected, the manifest changed a generation's layout or the import
      came out incomplete (the import is marked failed first, so it is not
      retried forever). Also ``reason`` ``pending`` when the owner is still
      building it after ``SNAPSHOT_PENDING_MAX_S`` of polling every
      ``SNAPSHOT_PENDING_POLL_S``, or once ``pending_deadline`` (the run's
      shared pending budget) has passed, and ``reason`` ``retired`` when the
      generation was retired again after one restart with a new manifest
      (for example a ready generation whose files are gone).
    * ``stopped``: ``should_stop()`` asked to stop; the import stays
      ``importing`` and the next run resumes at ``next_block``.
    * ``failed``: the peer's scope changed again after one restart with a new
      manifest; ``error`` says why. The cursor is untouched.

    Network and HTTP errors propagate (without the block token) and leave
    the import resumable; ``CatalogSyncFenced`` and ``CatalogAccessRevoked``
    propagate untouched.
    """
    from crate.db.jobs.federation_snapshot_import import fail_snapshot_import

    node_uid = str(peer["node_uid"])
    restarted = False
    while True:
        state, manifest = _await_manifest(
            peer, local_node, should_stop, pending_deadline
        )
        if state == "pending":
            log.warning(
                "Snapshot from peer %s is still pending; using the manifest bootstrap",
                node_uid,
            )
            return {"status": "unsupported", "reason": "pending"}
        if manifest is None:
            return {"status": state}
        try:
            return _import_generation(
                peer,
                local_node,
                manifest,
                sync_generation=sync_generation,
                should_stop=should_stop,
                on_progress=on_progress,
                force_full=force_full,
            )
        except (SnapshotScopeChanged, SnapshotRetired) as exc:
            reason = (
                "snapshot scope changed"
                if isinstance(exc, SnapshotScopeChanged)
                else "snapshot generation retired"
            )
            fail_snapshot_import(
                node_uid,
                str(manifest["generation_uid"]),
                reason,
                sync_generation=sync_generation,
            )
            if restarted and isinstance(exc, SnapshotRetired):
                log.warning(
                    "Snapshot from peer %s was retired again after a restart; "
                    "using the manifest bootstrap",
                    node_uid,
                )
                return {"status": "unsupported", "reason": "retired"}
            if restarted:
                return {
                    "status": "failed",
                    "error": f"{reason} again after a restart with a new manifest",
                }
            restarted = True


__all__ = [
    "BLOCK_TIMEOUT",
    "SNAPSHOT_PENDING_MAX_S",
    "SNAPSHOT_PENDING_POLL_S",
    "SNAPSHOT_PENDING_RUN_BUDGET_S",
    "download_block",
    "fetch_snapshot_manifest",
    "pending_run_deadline",
    "run_snapshot_bootstrap",
]
