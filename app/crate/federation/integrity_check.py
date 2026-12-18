"""Receiver integrity check of a peer replica against the owner's digests (FED7).

The receiver fetches the owner's digest set, digests its own live replica at
the same prefix lengths and repairs only the buckets that differ. Integrity
routes never revoke a lease (H2), repair never moves the sync cursor (H3) and
massive divergence goes to a full bootstrap instead (H5).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from crate.db.repositories.federation_catalog_fence import CatalogSyncFenced
from crate.db.repositories.federation_integrity import (
    IntegrityRepairStale,
    apply_integrity_bucket_repair,
    local_bucket_digests,
    record_integrity_result,
)
from crate.db.repositories.tasks import create_task_dedup
from crate.federation.catalog import get_cursor
from crate.federation.client import federated_get
from crate.federation.integrity import (
    INTEGRITY_BUCKETS_PER_REQUEST,
    INTEGRITY_CHECK_INTERVAL,
    INTEGRITY_CONTRACT,
    INTEGRITY_MAX_REPAIR_BUCKETS,
    INTEGRITY_OVERCAP_ESCALATION,
    INTEGRITY_RETRY_FAILED,
    INTEGRITY_RETRY_SOON,
    MAX_PREFIX_LEN,
    parse_bucket_id,
)

log = logging.getLogger(__name__)

INTEGRITY_PATH = "/api/federation/v1/catalog/integrity"
INTEGRITY_BUCKETS_PATH = "/api/federation/v1/catalog/integrity/buckets"

# 401 and 403 mean "unsupported" here, never a revocation (H2).
_UNSUPPORTED_STATUSES = frozenset({401, 403, 404, 405})

_NEXT_DELAY: dict[str, timedelta] = {
    "completed": INTEGRITY_CHECK_INTERVAL,
    "unsupported": INTEGRITY_CHECK_INTERVAL,
    "full_repair_queued": INTEGRITY_CHECK_INTERVAL,
    "pending": INTEGRITY_RETRY_SOON,
    "behind": INTEGRITY_RETRY_SOON,
    "scope_changed": INTEGRITY_RETRY_SOON,
    "stale": INTEGRITY_RETRY_SOON,
    "failed": INTEGRITY_RETRY_FAILED,
}


class _Stop(Exception):
    """Ends the check early with ``status`` already set on the result."""


# Ruling P8 state kept in ``integrity_json``: how many over-cap ``pending``
# results in a row were seen on different set watermarks, and the last one.
_OVERCAP_COUNT = "overcap_pending"
_OVERCAP_WATERMARK = "overcap_watermark"


def _overcap_state(previous: Any) -> dict[str, int]:
    """The P8 counter of the last recorded result, or {} when there is none."""
    if not isinstance(previous, dict):
        return {}
    try:
        count = int(previous.get(_OVERCAP_COUNT) or 0)
        watermark = int(previous[_OVERCAP_WATERMARK])
    except (KeyError, TypeError, ValueError):
        return {}
    if count <= 0:
        return {}
    return {_OVERCAP_COUNT: count, _OVERCAP_WATERMARK: watermark}


def _valid_prefix_lens(raw: Any) -> dict[str, int] | None:
    """The owner's prefix lengths, or None when any is outside 1..MAX_PREFIX_LEN."""
    if not isinstance(raw, dict):
        return None
    lens: dict[str, int] = {}
    for entity_type, value in raw.items():
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 1 <= value <= MAX_PREFIX_LEN
        ):
            return None
        lens[str(entity_type)] = value
    return lens


def _get(peer: dict, local_node: dict, path: str):
    return federated_get(
        base_url=peer["api_base_url"],
        path=path,
        node_id=local_node["node_uid"],
        key_id=local_node["active_key_id"],
        private_key_ref=local_node["private_key_ref"],
    )


def _error_code(response) -> str:
    try:
        body = response.json()
    except Exception:
        return ""
    return str(body.get("code") or "") if isinstance(body, dict) else ""


def _non_ok_status(response, *, set_route: bool) -> tuple[str, str] | None:
    """(status, error) for a non-200 answer, None for 200."""
    code = int(response.status_code)
    if code == 200:
        return None
    if set_route and code == 404 and _error_code(response) == "integrity_pending":
        return "pending", ""
    if not set_route and code == 410:
        return "scope_changed", ""
    if code in _UNSUPPORTED_STATUSES:
        return "unsupported", f"http_{code}"
    # 400 invalid_bucket_ids, 413 bucket_response_too_large, 5xx and the rest.
    return "failed", f"http_{code}"


def bucket_request_path(scope_digest: str, ids: list[str]) -> str:
    """The signed path-with-query of one bucket request.

    ``:`` and ``,`` stay literal: the owner verifies the signature over the
    query exactly as it arrives.
    """
    return (
        f"{INTEGRITY_BUCKETS_PATH}?scope_digest={quote(scope_digest, safe='')}"
        f"&ids={quote(','.join(ids), safe=',:')}"
    )


def _chunks(values: list[str], size: int) -> list[list[str]]:
    return [values[start : start + size] for start in range(0, len(values), size)]


def _fetchable(bucket: str) -> bool:
    try:
        parse_bucket_id(bucket)
    except ValueError:
        return False
    return True


def _check(
    result: dict[str, Any],
    progress: dict[str, Any],
    *,
    peer: dict,
    local_node: dict,
    node_uid: str,
    sync_generation: int,
    should_stop: Callable[[], bool],
) -> None:
    """Run the check, filling ``result``.

    ``progress`` receives the previous P8 counter (``overcap``) once the
    cursor is read and ``compared`` once digests were compared.
    """

    def stop(status: str, error: str = "") -> _Stop:
        result["status"] = status
        if error:
            result["error"] = error
        return _Stop()

    cursor = get_cursor(node_uid) or {}
    previous = _overcap_state(cursor.get("integrity_json"))
    progress["overcap"] = previous

    response = _get(peer, local_node, INTEGRITY_PATH)
    outcome = _non_ok_status(response, set_route=True)
    if outcome is not None:
        raise stop(*outcome)
    data = response.json()
    if not isinstance(data, dict) or data.get("contract") != INTEGRITY_CONTRACT:
        raise stop("unsupported", "unknown_contract")
    watermark = int(data["watermark"])
    scope_digest = str(data["scope_digest"])
    prefix_lens = _valid_prefix_lens(data.get("prefix_lens"))
    if prefix_lens is None:
        # A broken owner answer: never repair or bootstrap from it.
        raise stop("failed", "invalid_prefix_lens")
    owner = {str(k): str(v) for k, v in dict(data["buckets"]).items()}
    # Additive in the unreleased contract (Ruling P9); older owners omit it.
    owner_outbox_pending = data.get("outbox_pending") is True
    result["watermark"] = watermark

    applied_through = int(cursor.get("last_applied_cursor") or 0)
    if applied_through < watermark:
        raise stop("behind")

    local = local_bucket_digests(node_uid, prefix_lens)
    compared = set(owner) | set(local)
    mismatched = sorted(b for b in compared if owner.get(b) != local.get(b))
    progress["compared"] = True
    result["compared"] = len(compared)
    result["mismatched"] = len(mismatched)
    if len(mismatched) > INTEGRITY_MAX_REPAIR_BUCKETS:
        # Ruling P7: a replica ahead of the set sees owner changes after W as
        # mismatches. Ruling P9: a stalled owner publisher digested changes
        # beyond W that no delta carries yet. Either way wait for a fresher
        # set instead of bootstrapping a replica that may be in sync.
        wait_reason = (
            "ahead_of_digest_set"
            if applied_through > watermark
            else "owner_outbox_pending"
            if owner_outbox_pending
            else ""
        )
        if wait_reason:
            # Ruling P8: count the waits on different set watermarks; the
            # same set seen again does not advance the counter.
            count = int(previous.get(_OVERCAP_COUNT) or 0)
            if previous.get(_OVERCAP_WATERMARK) != watermark:
                count += 1
            if count < INTEGRITY_OVERCAP_ESCALATION:
                result[_OVERCAP_COUNT] = count
                result[_OVERCAP_WATERMARK] = watermark
                raise stop("pending", wait_reason)
            # A replica that stays over the cap across fresh sets is
            # probably broken: bootstrap it anyway.
            result["escalated"] = True
        create_task_dedup(
            "federation_sync_catalog",
            {"node_uid": node_uid, "force_full": True, "reason": "integrity"},
            dedup_key=f"federation_sync_catalog:integrity:{node_uid}",
        )
        raise stop("full_repair_queued")

    # A replica row whose uid cannot form a bucket id cannot be fetched.
    result["unrepaired"] = [b for b in mismatched if not _fetchable(b)]
    fetch = [b for b in mismatched if _fetchable(b)]
    for index, chunk in enumerate(_chunks(fetch, INTEGRITY_BUCKETS_PER_REQUEST)):
        if index and should_stop():
            result["stopped"] = True
            raise stop("pending")
        response = _get(peer, local_node, bucket_request_path(scope_digest, chunk))
        outcome = _non_ok_status(response, set_route=False)
        if outcome is not None:
            raise stop(*outcome)
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError("bucket response is not an object")
        served = body.get("buckets")
        if (
            body.get("contract") != INTEGRITY_CONTRACT
            or str(body.get("scope_digest")) != scope_digest
            or not isinstance(served, dict)
            or set(served) != set(chunk)
        ):
            raise ValueError("bucket response does not answer the request")
        try:
            repaired = apply_integrity_bucket_repair(
                node_uid=node_uid,
                buckets={bucket: served[bucket] for bucket in chunk},
                owner_watermark=int(body["watermark"]),
                sync_generation=sync_generation,
            )
        except IntegrityRepairStale:
            raise stop("stale") from None
        result["upserted"] += int(repaired["upserted"])
        result["tombstoned"] += int(repaired["tombstoned"])
        result["unrepaired"].extend(repaired["unrepaired"])
        result["repaired"] += len(chunk) - len(repaired["unrepaired"])
    result["status"] = "completed"


def run_integrity_check(
    *,
    peer: dict,
    local_node: dict,
    sync_generation: int,
    should_stop: Callable[[], bool] = lambda: False,
    now: datetime | None = None,
) -> dict:
    """Check one peer replica, repair the differing buckets and record it.

    Every outcome is recorded with its next due time, except a fenced session:
    ``CatalogSyncFenced`` propagates and nothing is recorded. The recorded
    result carries the Ruling P8 over-cap counter: set by an over-cap
    ``pending``, kept by a check that compared nothing, dropped by any other.
    """
    checked_at = now or datetime.now(UTC)
    node_uid = str(peer["node_uid"])
    progress: dict[str, Any] = {"overcap": {}, "compared": False}
    result: dict[str, Any] = {
        "status": "failed",
        "watermark": None,
        "compared": 0,
        "mismatched": 0,
        "repaired": 0,
        "unrepaired": [],
        "upserted": 0,
        "tombstoned": 0,
        "checked_at": checked_at.isoformat(),
    }
    try:
        _check(
            result,
            progress,
            peer=peer,
            local_node=local_node,
            node_uid=node_uid,
            sync_generation=sync_generation,
            should_stop=should_stop,
        )
    except _Stop:
        pass
    except CatalogSyncFenced:
        raise
    except Exception as exc:
        # Network errors and malformed answers: retry later, never crash the
        # sync session that runs the check. Only the class name is kept.
        result["status"] = "failed"
        result["error"] = type(exc).__name__
        log.warning(
            "Catalog integrity check of peer %s failed (%s)",
            node_uid,
            type(exc).__name__,
        )
    if not progress["compared"] and progress["overcap"]:
        # Ruling P8: a check that never compared digests (the next set is
        # still building, the replica is behind, a transport error) neither
        # advances nor resets the counter, so it survives set turnover.
        result.update(progress["overcap"])
    record_integrity_result(
        node_uid,
        result=result,
        next_at=checked_at + _NEXT_DELAY[result["status"]],
        sync_generation=sync_generation,
    )
    return result


__all__ = ["bucket_request_path", "run_integrity_check"]
