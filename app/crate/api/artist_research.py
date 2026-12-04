from __future__ import annotations

from collections.abc import Mapping

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from crate.api.openapi_responses import (
    AUTH_ERROR_RESPONSES,
    error_response,
    merge_responses,
)
from crate.api.permissions import require_permission
from crate.api.auth import _require_auth
from crate.api.schemas.common import TaskEnqueueResponse
from crate.api.schemas.artist_facets import (
    ArtistFacetApprovalRequest,
    ArtistFacetApprovalResponse,
)
from crate.artist_bio_research import (
    configured_web_search_providers,
    web_search_provider_label,
)
from crate.db.repositories.library import (
    get_library_artist_by_entity_uid,
    get_library_artist_by_id,
)
from crate.db.repositories.tasks import (
    create_task_dedup,
    find_active_task_by_type_params,
)

router = APIRouter(tags=["artist-research"])


@router.get(
    "/api/facets/artists",
    responses=AUTH_ERROR_RESPONSES,
    summary="List approved artist facet values",
)
def list_approved_artist_facets(request: Request):
    _require_auth(request)
    from crate.db.queries.artist_facets import list_artist_facet_values

    return list_artist_facet_values()


_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        404: error_response("The requested artist was not found."),
        409: error_response("Research is already running."),
    },
)


class ArtistBioResearchRequest(BaseModel):
    language: str = Field(default="English", min_length=2, max_length=40)


def _queue_research(
    request: Request, artist: Mapping[str, object], body: ArtistBioResearchRequest
):
    actor = require_permission(request, "library.metadata.write")
    from crate.ai.consumers import accept_action

    identity = str(artist.get("entity_uid") or artist.get("id") or artist.get("name"))
    language = " ".join(body.language.split()) or "English"
    dedup_key = f"artist-bio-research:{identity}:{language.casefold()}"
    params = {
        "artist_id": artist.get("id"),
        "artist_entity_uid": artist.get("entity_uid"),
        "artist_name": artist.get("name"),
        "language": language,
        "actor_user_id": actor.get("id"),
        "ai_acceptance": accept_action("artists.bio.research"),
    }
    task_id = create_task_dedup("research_artist_bio", params, dedup_key=dedup_key)
    if task_id is None:
        task_id = find_active_task_by_type_params(
            "research_artist_bio", dedup_key=dedup_key
        )
    if task_id is None:
        raise HTTPException(status_code=409, detail="Research is already running")
    return {"task_id": task_id}


@router.post(
    "/api/artists/by-entity/{artist_entity_uid}/bio/research",
    response_model=TaskEnqueueResponse,
    responses=_RESPONSES,
    summary="Research an artist biography using internet sources and AI",
)
def research_artist_bio_by_entity(
    request: Request,
    artist_entity_uid: str,
    body: ArtistBioResearchRequest | None = None,
):
    artist = get_library_artist_by_entity_uid(artist_entity_uid)
    if not artist:
        raise HTTPException(status_code=404, detail="Artist not found")
    return _queue_research(request, artist, body or ArtistBioResearchRequest())


@router.post(
    "/api/artists/{artist_id}/bio/research",
    response_model=TaskEnqueueResponse,
    responses=_RESPONSES,
    summary="Research an artist biography using internet sources and AI",
)
def research_artist_bio_by_id(
    request: Request, artist_id: int, body: ArtistBioResearchRequest | None = None
):
    artist = get_library_artist_by_id(artist_id)
    if not artist:
        raise HTTPException(status_code=404, detail="Artist not found")
    return _queue_research(request, artist, body or ArtistBioResearchRequest())


@router.get(
    "/api/admin/artist-bio-research/status",
    responses=AUTH_ERROR_RESPONSES,
    summary="Check artist biography research availability",
)
def artist_bio_research_status(request: Request):
    require_permission(request, "library.metadata.write")
    from crate.ai.runtime import action_availability

    providers = configured_web_search_providers()
    return {
        "available": action_availability("artists.bio.research")["available"],
        "sources": ["MusicBrainz", "Wikipedia", "Last.fm", "official URLs"],
        "web_search_provider": web_search_provider_label() if providers else None,
        "web_search_providers": providers,
    }


def _queue_facet_inference(
    actor: Mapping[str, object], artist: Mapping[str, object]
) -> dict:
    from crate.ai.consumers import accept_action

    identity = str(artist.get("entity_uid") or artist.get("id") or artist.get("name"))
    dedup_key = f"artist-facet-inference:{identity}"
    params = {
        "artist_id": artist.get("id"),
        "artist_entity_uid": artist.get("entity_uid"),
        "artist_name": artist.get("name"),
        "actor_user_id": actor.get("id"),
        "ai_acceptance": accept_action("artists.facets.infer"),
    }
    task_id = create_task_dedup("infer_artist_facets", params, dedup_key=dedup_key)
    if task_id is None:
        task_id = find_active_task_by_type_params(
            "infer_artist_facets", dedup_key=dedup_key
        )
    if task_id is None:
        raise HTTPException(
            status_code=409, detail="Facet inference is already running"
        )
    return {"task_id": task_id}


@router.post(
    "/api/artists/by-entity/{artist_entity_uid}/facets/infer",
    response_model=TaskEnqueueResponse,
    responses=_RESPONSES,
    summary="Infer reviewable facets for an artist",
)
def infer_artist_facets_by_entity(request: Request, artist_entity_uid: str):
    actor = require_permission(request, "library.metadata.write")
    artist = get_library_artist_by_entity_uid(artist_entity_uid)
    if not artist:
        raise HTTPException(status_code=404, detail="Artist not found")
    return _queue_facet_inference(actor, artist)


@router.post(
    "/api/artists/{artist_id}/facets/infer",
    response_model=TaskEnqueueResponse,
    responses=_RESPONSES,
    summary="Infer reviewable facets for an artist",
)
def infer_artist_facets_by_id(request: Request, artist_id: int):
    actor = require_permission(request, "library.metadata.write")
    artist = get_library_artist_by_id(artist_id)
    if not artist:
        raise HTTPException(status_code=404, detail="Artist not found")
    return _queue_facet_inference(actor, artist)


def _facet_key(facet_type: object, value: object) -> tuple[str, str]:
    from crate.genre_facets import slugify_facet

    normalized = " ".join(str(value or "").lower().split())
    return str(facet_type or "").strip().lower(), slugify_facet(normalized)


def _reviewed_inference(
    task_id: str, artist: Mapping[str, object]
) -> tuple[set[tuple[str, str]], str | None]:
    """Return the proposal's facet keys and model for a task about this artist."""
    from crate.db.queries.tasks import get_task

    task = get_task(task_id)
    params = (task or {}).get("params") or {}
    belongs_to_artist = (
        params.get("artist_id") is not None
        and params.get("artist_id") == artist.get("id")
    ) or (
        params.get("artist_entity_uid") is not None
        and str(params.get("artist_entity_uid")) == str(artist.get("entity_uid"))
    )
    if (
        not task
        or task.get("type") != "infer_artist_facets"
        or task.get("status") != "completed"
        or not belongs_to_artist
    ):
        raise HTTPException(
            status_code=422,
            detail="task_id is not a completed facet proposal for this artist",
        )
    raw_result = task.get("result")
    result: dict = raw_result if isinstance(raw_result, dict) else {}
    proposed = {
        _facet_key(item.get("type"), item.get("value"))
        for item in result.get("facets") or []
        if isinstance(item, dict)
    }
    model = result.get("model")
    return proposed, str(model) if model else None


def _approve_artist_facets(
    artist: Mapping[str, object], body: ArtistFacetApprovalRequest
):
    artist_id = artist.get("id")
    if not isinstance(artist_id, int):
        raise HTTPException(status_code=409, detail="Artist cannot store facets")
    proposed: set[tuple[str, str]] = set()
    model: str | None = None
    if body.task_id:
        proposed, model = _reviewed_inference(body.task_id, artist)
    facets = []
    for item in body.facets:
        facet = item.model_dump()
        if _facet_key(item.type, item.value) in proposed:
            facet.update(provenance="ai_inference", provenance_model=model)
        else:
            facet.update(provenance="manual", provenance_model=None)
        facets.append(facet)
    from crate.db.repositories.artist_facets import replace_artist_facets

    try:
        saved = replace_artist_facets(artist_id, facets)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    from crate.api.cache_events import (
        broadcast_invalidation,
        wait_for_cache_invalidation,
    )

    broadcast_invalidation("library", "browse:artists", f"artist:{artist_id}")
    wait_for_cache_invalidation()
    return {"facets": saved}


@router.post(
    "/api/artists/by-entity/{artist_entity_uid}/facets/approve",
    response_model=ArtistFacetApprovalResponse,
    responses=_RESPONSES,
    summary="Approve, edit or clear an artist's facets",
)
def approve_artist_facets_by_entity(
    request: Request,
    artist_entity_uid: str,
    body: ArtistFacetApprovalRequest,
):
    require_permission(request, "library.metadata.write")
    artist = get_library_artist_by_entity_uid(artist_entity_uid)
    if not artist:
        raise HTTPException(status_code=404, detail="Artist not found")
    return _approve_artist_facets(artist, body)


@router.post(
    "/api/artists/{artist_id}/facets/approve",
    response_model=ArtistFacetApprovalResponse,
    responses=_RESPONSES,
    summary="Approve, edit or clear an artist's facets",
)
def approve_artist_facets_by_id(
    request: Request, artist_id: int, body: ArtistFacetApprovalRequest
):
    require_permission(request, "library.metadata.write")
    artist = get_library_artist_by_id(artist_id)
    if not artist:
        raise HTTPException(status_code=404, detail="Artist not found")
    return _approve_artist_facets(artist, body)
