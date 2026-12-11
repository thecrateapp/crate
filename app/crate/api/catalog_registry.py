"""Admin API of the registry mirror: the featured labels and scenes the music
catalog publishes (crate-brain), read from Postgres.

No route here asks the catalog anything. A sync is a background task
(`sync_catalog_registry`) that these routes only queue; the tabs read what the
last good sync stored.
"""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from crate.api.openapi_responses import (
    AUTH_ERROR_RESPONSES,
    error_response,
    merge_responses,
)
from crate.api.permissions import require_permission
from crate.api.schemas.catalog_registry import (
    RegistryEntryDetail,
    RegistryEntryPage,
    RegistryStatusResponse,
)
from crate.api.schemas.common import TaskEnqueueResponse
from crate.db.queries.catalog_registry import (
    crate_usage,
    current_version,
    entries,
    entry,
    hybrid_tags_for,
    last_sync,
)
from crate.db.queries.entities import EntityKind, get_entity
from crate.db.queries.tasks import list_tasks
from crate.db.repositories.tasks import create_task_dedup
from crate.task_dedup_keys import CATALOG_REGISTRY_SYNC_DEDUP_KEY
from crate.worker_handlers.catalog_facets import catalog_configured
from crate.worker_handlers.catalog_registry import SYNC_TASK

router = APIRouter(prefix="/api/admin/brain/registry", tags=["genres"])

MAX_PAGE = 200
# A user-facing action (AGENTS.md priorities).
SYNC_PRIORITY = 0

_VIEW = "library.view"
_CURATE = "curation.genres.write"
_ENTRY_KEY = re.compile(r"^[A-Za-z0-9-]{1,100}$")

_SYNC_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        409: error_response(
            "No catalog is configured, or a registry sync is queued or running."
        )
    },
)
_NOT_FOUND = merge_responses(
    AUTH_ERROR_RESPONSES, {404: error_response("The entry is not in the mirror.")}
)

PageLimit = Annotated[int, Query(ge=1, le=MAX_PAGE)]
PageOffset = Annotated[int, Query(ge=0)]
SearchText = Annotated[str, Query(max_length=100)]
EntryState = Annotated[str | None, Query(pattern="^(published|candidate)$")]
SceneMark = Annotated[
    str | None,
    Query(pattern="^(reviewed|draft|fixed|fixed_unreviewed|tag_only)$"),
]


def _syncing() -> bool:
    return any(
        list_tasks(status=status, task_type=SYNC_TASK, limit=1)
        for status in ("pending", "running")
    )


@router.get(
    "/status",
    response_model=RegistryStatusResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="The state of the registry mirror and its last sync",
)
def registry_status(request: Request):
    require_permission(request, _VIEW)
    state = last_sync() or {}
    return {
        "configured": catalog_configured(),
        "status": state.get("status", "never"),
        "catalog_version": state.get("catalog_version"),
        "registry_hash": state.get("registry_hash"),
        "attempted_version": state.get("attempted_version"),
        "synced_at": state.get("synced_at"),
        "error_code": state.get("error_code"),
        "counts": state.get("counts"),
        "supports_candidates": bool(state.get("registry_hash")),
        "syncing": _syncing(),
    }


@router.post(
    "/sync",
    status_code=202,
    response_model=TaskEnqueueResponse,
    responses=_SYNC_RESPONSES,
    summary="Queue a sync of the featured labels and scenes",
)
def start_registry_sync(request: Request):
    actor = require_permission(request, _CURATE)
    if not catalog_configured():
        raise HTTPException(status_code=409, detail="No catalog is configured")
    task_id = create_task_dedup(
        SYNC_TASK,
        {},
        dedup_key=CATALOG_REGISTRY_SYNC_DEDUP_KEY,
        priority=SYNC_PRIORITY,
        actor_user_id=actor.get("id"),
    )
    if task_id is None:
        raise HTTPException(status_code=409, detail="A registry sync is running")
    return {"task_id": task_id}


def _page(
    kind: str,
    *,
    q: str,
    state: str | None,
    mark: str | None,
    limit: int,
    offset: int,
) -> dict:
    version = current_version()
    if version is None:
        return {"items": [], "total": 0, "catalog_version": None}
    page = entries(
        kind,
        catalog_version=version,
        q=q,
        state=state,
        mark=mark,
        limit=limit,
        offset=offset,
    )
    usage = crate_usage(kind, [item["slug"] for item in page["items"] if item["slug"]])
    items = [{**item, "crate_usage": usage.get(item["slug"])} for item in page["items"]]
    return {"items": items, "total": page["total"], "catalog_version": version}


def _detail(kind: EntityKind, entry_key: str) -> dict:
    version = current_version()
    found = (
        entry(kind, entry_key, catalog_version=version)
        if version and _ENTRY_KEY.fullmatch(entry_key)
        else None
    )
    if found is None:
        raise HTTPException(status_code=404, detail="Entry not found")
    slug = found["slug"]
    local = get_entity(kind, slug) if slug else None
    return {
        **found,
        "crate_usage": crate_usage(kind, [slug])[slug] if slug else None,
        "hybrid_tags": hybrid_tags_for(kind, slug) if slug else [],
        "facets_href": f"/genres?view={kind}s&{kind}={local['slug']}"
        if local
        else None,
    }


@router.get(
    "/labels",
    response_model=RegistryEntryPage,
    responses=AUTH_ERROR_RESPONSES,
    summary="List the featured labels of the mirrored catalog",
)
def list_registry_labels(
    request: Request,
    q: SearchText = "",
    state: EntryState = None,
    limit: PageLimit = 50,
    offset: PageOffset = 0,
):
    require_permission(request, _VIEW)
    return _page("label", q=q, state=state, mark=None, limit=limit, offset=offset)


@router.get(
    "/labels/{entry_key}",
    response_model=RegistryEntryDetail,
    responses=_NOT_FOUND,
    summary="One featured label with its evidence and how Crate uses it",
)
def get_registry_label(request: Request, entry_key: str):
    require_permission(request, _VIEW)
    return _detail("label", entry_key)


@router.get(
    "/scenes",
    response_model=RegistryEntryPage,
    responses=AUTH_ERROR_RESPONSES,
    summary="List the scenes of the mirrored catalog",
)
def list_registry_scenes(
    request: Request,
    q: SearchText = "",
    state: EntryState = None,
    mark: SceneMark = None,
    limit: PageLimit = 50,
    offset: PageOffset = 0,
):
    require_permission(request, _VIEW)
    return _page("scene", q=q, state=state, mark=mark, limit=limit, offset=offset)


@router.get(
    "/scenes/{entry_key}",
    response_model=RegistryEntryDetail,
    responses=_NOT_FOUND,
    summary="One scene with its evidence and how Crate uses it",
)
def get_registry_scene(request: Request, entry_key: str):
    require_permission(request, _VIEW)
    return _detail("scene", entry_key)


__all__ = ["router"]
