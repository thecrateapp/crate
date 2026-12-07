"""Admin API for the artist facets learned from the music catalog service
(crate-brain), the artist facets section of the Crate Brain integration.

Sweeps run as maintenance tasks; these routes queue them, show and review the
batches they leave, and edit the policy. No route here asks the catalog
anything: its reachability and version are `GET /api/admin/brain/status`
(`brain.py`).
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from crate.api.openapi_responses import (
    AUTH_ERROR_RESPONSES,
    OpenApiResponses,
    error_response,
    merge_responses,
)
from crate.api.permissions import require_permission
from crate.api.schemas.catalog_facets import (
    CatalogFacetApplyResponse,
    CatalogFacetBatchDetail,
    CatalogFacetBatchPage,
    CatalogFacetPolicyResponse,
    CatalogFacetPolicyUpdateRequest,
    CatalogFacetPolicyUpdateResponse,
    CatalogFacetRejectionClearResponse,
    CatalogFacetRejectionRequest,
    CatalogFacetReviewPage,
    CatalogFacetReviewStatus,
    CatalogFacetsStatusResponse,
    CatalogFacetSuppressionChange,
    CatalogFacetSuppressionPage,
    CatalogFacetSuppressionRequest,
    CatalogFacetSweepRequest,
    CatalogFacetUndoResponse,
)
from crate.api.schemas.artist_facets import ArtistFacetDimension
from crate.api.schemas.common import TaskEnqueueResponse
from crate.catalog_brain.client import brain_client
from crate.catalog_brain.policy import Policy, allowed, load_policy, save_policy
from crate.db.cache_settings import get_setting
from crate.db.queries.catalog_facets import (
    batch,
    batch_change_counts,
    batch_changes,
    batches,
    facet_counts,
    states,
    status_counts,
)
from crate.db.queries.catalog_suppressions import suppressions
from crate.db.queries.tasks import list_tasks
from crate.db.repositories.catalog_facets import (
    apply_batch,
    clear_rejection,
    record_policy_change,
    reevaluate_active,
    undo_batch,
)
from crate.db.repositories.catalog_suppressions import (
    clear_suppression,
    set_suppression,
)
from crate.db.repositories.tasks import create_task_dedup
from crate.worker_handlers.catalog_facets import (
    LAST_VERSION_KEY,
    REFRESH_TASK,
    SYNC_TASK,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/brain/artist-facets", tags=["enrichment"])

# One full-library sync at a time, whatever its mode.
SWEEP_DEDUP_KEY = "catalog-facets:library"
# A user-facing action (AGENTS.md priorities).
SWEEP_PRIORITY = 0
MAX_PAGE = 200

_METADATA = "library.metadata.write"
_SETTINGS = "settings.manage"

_BATCH_NOT_FOUND: OpenApiResponses = {404: error_response("The batch does not exist.")}
_BATCH_READ_RESPONSES = merge_responses(AUTH_ERROR_RESPONSES, _BATCH_NOT_FOUND)
_BATCH_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        **_BATCH_NOT_FOUND,
        409: error_response("The batch is not in a state that allows this."),
    },
)
_SWEEP_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        409: error_response(
            "No catalog is configured, or a catalog sweep or refresh is queued "
            "or running."
        )
    },
)


PageLimit = Annotated[int, Query(ge=1, le=MAX_PAGE)]
PageOffset = Annotated[int, Query(ge=0)]


def _invalidate_artists() -> None:
    from crate.api.cache_events import (
        broadcast_invalidation,
        wait_for_cache_invalidation,
    )

    broadcast_invalidation("library", "browse:artists")
    wait_for_cache_invalidation()


# --- status ------------------------------------------------------------------


def _last_refresh():
    finished = list_tasks(status="completed", task_type=REFRESH_TASK, limit=1)
    return finished[0].get("updated_at") if finished else None


@router.get(
    "/status",
    response_model=CatalogFacetsStatusResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Get the artist facets status",
)
def catalog_facets_status(request: Request):
    require_permission(request, _METADATA)
    lookups = status_counts()["states"]
    return {
        "last_refresh": _last_refresh(),
        "counts": facet_counts(),
        "pending": lookups["pending"],
        "mismatches": lookups["mismatch"],
        "not_found": lookups["not_found"],
        "errors": lookups["error"],
    }


# --- policy ------------------------------------------------------------------


def _policy_body(policy: Policy) -> dict:
    return {
        "min_confidence": dict(policy.min_confidence),
        "modes": dict(policy.modes),
    }


@router.get(
    "/policy",
    response_model=CatalogFacetPolicyResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Get the catalog facets policy",
)
def get_catalog_facets_policy(request: Request):
    require_permission(request, _SETTINGS)
    return _policy_body(load_policy())


@router.put(
    "/policy",
    response_model=CatalogFacetPolicyUpdateResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Update the catalog facets policy",
)
def update_catalog_facets_policy(
    request: Request, body: CatalogFacetPolicyUpdateRequest
):
    require_permission(request, _SETTINGS)
    current = load_policy()
    updated = Policy(
        min_confidence={**current.min_confidence, **(body.min_confidence or {})},
        modes={**current.modes, **(body.modes or {})},
    )
    try:
        save_policy(updated)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    changed = {
        part: {"before": dict(before), "after": dict(after)}
        for part, before, after in (
            ("min_confidence", current.min_confidence, updated.min_confidence),
            ("modes", current.modes, updated.modes),
        )
        if dict(before) != dict(after)
    }
    change = None
    if changed:
        recorded = record_policy_change(
            allowed(updated),
            catalog_version=str(get_setting(LAST_VERSION_KEY) or ""),
            summary=changed,
        )
        change = {
            "batch_id": recorded["batch_id"],
            "turned_active": recorded["turned_active"],
            "turned_inactive": recorded["turned_inactive"],
        }
        turned = recorded["turned_active"] + recorded["turned_inactive"]
    else:
        # Nothing to record, but the rows may still lag a policy saved by a
        # change that failed half-way: reevaluating is idempotent and repairs it.
        turned = reevaluate_active(allowed(updated))
    if turned:
        _invalidate_artists()
    return {**_policy_body(updated), "change": change}


# --- sweeps ------------------------------------------------------------------


def _catalog_configured() -> bool:
    """Whether a usable catalog URL is configured; a malformed one is not."""
    try:
        client = brain_client()
    except Exception as error:  # noqa: BLE001 - a bad setting is "not configured"
        log.info("Catalog URL refused (%s)", type(error).__name__)
        return False
    if client is None:
        return False
    client.close()
    return True


def _refresh_queued() -> bool:
    return any(
        list_tasks(status=status, task_type=REFRESH_TASK, limit=1)
        for status in ("pending", "running")
    )


@router.post(
    "/sweeps",
    status_code=202,
    response_model=TaskEnqueueResponse,
    responses=_SWEEP_RESPONSES,
    summary="Sweep the whole library against the catalog",
)
def start_catalog_facets_sweep(request: Request, body: CatalogFacetSweepRequest):
    actor = require_permission(request, _METADATA)
    if not _catalog_configured():
        raise HTTPException(status_code=409, detail="No catalog is configured")
    if _refresh_queued():
        raise HTTPException(status_code=409, detail="A catalog refresh is running")
    task_id = create_task_dedup(
        SYNC_TASK,
        {"mode": body.mode},
        dedup_key=SWEEP_DEDUP_KEY,
        priority=SWEEP_PRIORITY,
        actor_user_id=actor.get("id"),
    )
    if task_id is None:
        raise HTTPException(status_code=409, detail="A catalog sweep is running")
    return {"task_id": task_id}


# --- batches -----------------------------------------------------------------


def _batch_item(row: dict, counts: dict[int, dict[str, dict[str, int]]]) -> dict:
    return {**row, "counts": counts.get(int(row["id"]), {})}


@router.get(
    "/batches",
    response_model=CatalogFacetBatchPage,
    responses=AUTH_ERROR_RESPONSES,
    summary="List catalog facet batches, newest first",
)
def list_catalog_facet_batches(
    request: Request, limit: PageLimit = 50, offset: PageOffset = 0
):
    require_permission(request, _METADATA)
    rows = batches(limit + 1, offset=offset)
    page = rows[:limit]
    counts = batch_change_counts([int(row["id"]) for row in page])
    return {
        "items": [_batch_item(row, counts) for row in page],
        "limit": limit,
        "offset": offset,
        "has_more": len(rows) > limit,
    }


def _existing_batch(batch_id: int) -> dict:
    found = batch(batch_id)
    if not found:
        raise HTTPException(status_code=404, detail="Batch not found")
    return found


@router.get(
    "/batches/{batch_id}",
    response_model=CatalogFacetBatchDetail,
    responses=_BATCH_READ_RESPONSES,
    summary="Get a catalog facet batch and its changes",
)
def get_catalog_facet_batch(
    request: Request,
    batch_id: int,
    limit: PageLimit = 50,
    offset: PageOffset = 0,
):
    require_permission(request, _METADATA)
    found = _existing_batch(batch_id)
    rows = batch_changes(batch_id, limit + 1, offset)
    return {
        "batch": _batch_item(found, batch_change_counts([batch_id])),
        "changes": {
            "items": rows[:limit],
            "limit": limit,
            "offset": offset,
            "has_more": len(rows) > limit,
        },
    }


@router.post(
    "/batches/{batch_id}/apply",
    response_model=CatalogFacetApplyResponse,
    responses=_BATCH_RESPONSES,
    summary="Apply a previewed catalog facet batch",
)
def apply_catalog_facet_batch(request: Request, batch_id: int):
    require_permission(request, _METADATA)
    found = _existing_batch(batch_id)
    if found["kind"] == "policy" or found["status"] != "previewed":
        raise HTTPException(
            status_code=409, detail="Only a previewed batch can be applied"
        )
    try:
        summary = apply_batch(batch_id, active_by_dimension=allowed(load_policy()))
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    _invalidate_artists()
    return summary


@router.post(
    "/batches/{batch_id}/undo",
    response_model=CatalogFacetUndoResponse,
    responses=_BATCH_RESPONSES,
    summary="Undo an applied catalog facet batch",
)
def undo_catalog_facet_batch(request: Request, batch_id: int):
    require_permission(request, _METADATA)
    found = _existing_batch(batch_id)
    if found["kind"] == "policy":
        raise HTTPException(
            status_code=409,
            detail="A policy change is undone by setting the policy back",
        )
    if found["status"] != "applied":
        raise HTTPException(
            status_code=409, detail="Only an applied batch can be undone"
        )
    try:
        # Undo restores each row's old `active` flag and the policy may have
        # changed since: reevaluated in the same transaction, so a failure
        # leaves the batch applied and a retry starts over.
        result = undo_batch(batch_id, active_by_dimension=allowed(load_policy()))
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    _invalidate_artists()
    return result


# --- review and rejections -----------------------------------------------------


@router.get(
    "/review",
    response_model=CatalogFacetReviewPage,
    responses=AUTH_ERROR_RESPONSES,
    summary="List artists whose catalog lookup needs review",
)
def list_catalog_facet_review(
    request: Request,
    status: CatalogFacetReviewStatus,
    limit: PageLimit = 50,
    offset: PageOffset = 0,
):
    require_permission(request, _METADATA)
    rows = states(status, limit + 1, offset)
    return {
        "items": rows[:limit],
        "limit": limit,
        "offset": offset,
        "has_more": len(rows) > limit,
    }


@router.delete(
    "/rejections",
    response_model=CatalogFacetRejectionClearResponse,
    responses=merge_responses(
        AUTH_ERROR_RESPONSES, {404: error_response("No such rejection.")}
    ),
    summary="Forget a rejected catalog facet value",
)
def clear_catalog_facet_rejection(request: Request, body: CatalogFacetRejectionRequest):
    require_permission(request, _METADATA)
    if not clear_rejection(body.artist_id, body.dimension, body.slug):
        raise HTTPException(status_code=404, detail="Rejection not found")
    return {"cleared": True}


# --- suppressions ----------------------------------------------------------------


def _catalog_version() -> str:
    return str(get_setting(LAST_VERSION_KEY) or "")


def _suppression_change(result: dict) -> dict:
    return {
        "batch_id": result["batch_id"],
        "turned_active": result["turned_active"],
        "turned_inactive": result["turned_inactive"],
    }


@router.get(
    "/suppressions",
    response_model=CatalogFacetSuppressionPage,
    responses=AUTH_ERROR_RESPONSES,
    summary="List the catalog values hidden in Crate",
)
def list_catalog_facet_suppressions(request: Request):
    require_permission(request, _METADATA)
    return {"items": suppressions()}


@router.put(
    "/suppressions",
    response_model=CatalogFacetSuppressionChange,
    responses=AUTH_ERROR_RESPONSES,
    summary="Hide a catalog value in Crate, for every artist or below a confidence",
)
def put_catalog_facet_suppression(
    request: Request, body: CatalogFacetSuppressionRequest
):
    user = require_permission(request, _METADATA)
    result = set_suppression(
        body.dimension,
        body.slug,
        mode=body.mode,
        min_confidence=body.min_confidence,
        reason=body.reason.strip() or body.reason,
        actor_id=user.get("id"),
        active_by_dimension=allowed(load_policy()),
        catalog_version=_catalog_version(),
    )
    if result["turned_active"] or result["turned_inactive"]:
        _invalidate_artists()
    return _suppression_change(result)


@router.delete(
    "/suppressions",
    response_model=CatalogFacetSuppressionChange,
    responses=merge_responses(
        AUTH_ERROR_RESPONSES, {404: error_response("No such suppression.")}
    ),
    summary="Show a hidden catalog value again (undo a suppression)",
)
def delete_catalog_facet_suppression(
    request: Request,
    dimension: ArtistFacetDimension,
    slug: Annotated[str, Query(min_length=1, max_length=200)],
):
    user = require_permission(request, _METADATA)
    result = clear_suppression(
        dimension,
        slug,
        actor_id=user.get("id"),
        active_by_dimension=allowed(load_policy()),
        catalog_version=_catalog_version(),
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Suppression not found")
    if result["turned_active"] or result["turned_inactive"]:
        _invalidate_artists()
    return _suppression_change(result)


__all__ = ["router"]
