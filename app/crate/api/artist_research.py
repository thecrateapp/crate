from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import NamedTuple

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from crate.api.auth import _require_auth
from crate.api.openapi_responses import (
    AUTH_ERROR_RESPONSES,
    error_response,
    merge_responses,
)
from crate.api.permissions import require_permission
from crate.api.schemas.artist_facets import (
    ArtistFacetApprovalRequest,
    ArtistFacetApprovalResponse,
    ArtistFacetInferRequest,
)
from crate.api.schemas.common import TaskEnqueueResponse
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
from crate.entities import NewEntityProposal
from crate.genre_facets import ENTITY_FACET_DIMENSIONS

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
    actor: Mapping[str, object],
    artist: Mapping[str, object],
    *,
    refine: Sequence[str] | None = None,
) -> dict:
    """Queue the infer task; the catalog is read by the task, never here."""
    from crate.ai.consumers import accept_action
    from crate.artist_facet_inference import DIMENSION_ORDER

    identity = str(artist.get("entity_uid") or artist.get("id") or artist.get("name"))
    dedup_key = f"artist-facet-inference:{identity}"
    params = {
        "artist_id": artist.get("id"),
        "artist_entity_uid": artist.get("entity_uid"),
        "artist_name": artist.get("name"),
        "actor_user_id": actor.get("id"),
    }
    if refine:
        # Only a refinement calls the model, so only it needs the acceptance.
        params["ai_acceptance"] = accept_action("artists.facets.infer")
        dimensions = [dimension for dimension in DIMENSION_ORDER if dimension in refine]
        params["refine"] = dimensions
        # A refinement is not the plain inference that may be running.
        dedup_key += ":refine:" + ",".join(dimensions)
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
def infer_artist_facets_by_entity(
    request: Request,
    artist_entity_uid: str,
    body: ArtistFacetInferRequest | None = None,
):
    actor = require_permission(request, "library.metadata.write")
    artist = get_library_artist_by_entity_uid(artist_entity_uid)
    if not artist:
        raise HTTPException(status_code=404, detail="Artist not found")
    return _queue_facet_inference(actor, artist, refine=body.refine if body else None)


@router.post(
    "/api/artists/{artist_id}/facets/infer",
    response_model=TaskEnqueueResponse,
    responses=_RESPONSES,
    summary="Infer reviewable facets for an artist",
)
def infer_artist_facets_by_id(
    request: Request, artist_id: int, body: ArtistFacetInferRequest | None = None
):
    actor = require_permission(request, "library.metadata.write")
    artist = get_library_artist_by_id(artist_id)
    if not artist:
        raise HTTPException(status_code=404, detail="Artist not found")
    return _queue_facet_inference(actor, artist, refine=body.refine if body else None)


def _facet_key(facet_type: object, value: object) -> tuple[str, str]:
    from crate.genre_facets import slugify_facet

    normalized = " ".join(str(value or "").lower().split())
    return str(facet_type or "").strip().lower(), slugify_facet(normalized)


class _ReviewedProposal(NamedTuple):
    """What a completed infer task proposed: AI keys, catalog keys and their
    source, and which catalog keys were below the covering confidence."""

    ai: set[tuple[str, str]]
    model: str | None
    catalog: set[tuple[str, str]]
    catalog_version: str | None
    catalog_low: set[tuple[str, str]]
    entity_candidates: dict[tuple[str, str], dict]
    catalog_labels: dict[tuple[str, str], dict]


_NO_PROPOSAL = _ReviewedProposal(set(), None, set(), None, set(), {}, {})


def _reviewed_inference(
    task_id: str, artist: Mapping[str, object]
) -> _ReviewedProposal:
    """Return what a completed infer task about this artist proposed.

    Catalog keys come from the result's `catalog` block (only when it was
    available with a version); AI keys from its `facets` whose origin is not
    `catalog` (results from before the catalog carry no origin: all AI).
    """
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
        or task.get("type") not in ("infer_artist_facets", "infer_entity_artist")
        or task.get("status") != "completed"
        or not belongs_to_artist
    ):
        raise HTTPException(
            status_code=422,
            detail="task_id is not a completed facet proposal for this artist",
        )
    raw_result = task.get("result")
    result: dict = raw_result if isinstance(raw_result, dict) else {}
    ai = {
        _facet_key(item.get("type"), item.get("value"))
        for item in result.get("facets") or []
        if isinstance(item, dict) and item.get("origin") != "catalog"
    }
    entity_candidates = {
        _facet_key(item.get("type"), item.get("value")): item
        for item in result.get("facets") or []
        if isinstance(item, dict)
        and item.get("type") in ENTITY_FACET_DIMENSIONS
        and item.get("origin") != "catalog"
        and not item.get("unsupported")
    }
    model = result.get("model")
    raw_catalog = result.get("catalog")
    catalog_block: dict = raw_catalog if isinstance(raw_catalog, dict) else {}
    version = catalog_block.get("version")
    catalog: set[tuple[str, str]] = set()
    low: set[tuple[str, str]] = set()
    catalog_labels = {}
    if catalog_block.get("available") is True and isinstance(version, str) and version:
        for item in catalog_block.get("values") or []:
            if not isinstance(item, dict):
                continue
            key = _facet_key(item.get("dimension"), item.get("name"))
            catalog.add(key)
            if key[0] == "label" and item.get("label_mbid"):
                catalog_labels[key] = item
            if item.get("low_confidence") is True:
                low.add(key)
    return _ReviewedProposal(
        ai - catalog,
        str(model) if model else None,
        catalog,
        version if catalog else None,
        low,
        entity_candidates,
        catalog_labels,
    )


def _approve_artist_facets(
    artist: Mapping[str, object], body: ArtistFacetApprovalRequest, request: Request
):
    artist_id = artist.get("id")
    if not isinstance(artist_id, int):
        raise HTTPException(status_code=409, detail="Artist cannot store facets")
    if any(item.new_entity for item in body.facets):
        require_permission(request, "curation.genres.write")
    proposal = _NO_PROPOSAL
    if body.task_id:
        proposal = _reviewed_inference(body.task_id, artist)
    facets = []
    kept: set[tuple[str, str]] = set()
    for item in body.facets:
        key = _facet_key(item.type, item.value)
        kept.add(key)
        if (item.entity_slug or item.new_entity) and (
            item.type not in ENTITY_FACET_DIMENSIONS
            or (item.entity_slug and item.new_entity)
        ):
            raise HTTPException(
                422, "Provide one entity reference for a scene or label"
            )
        candidate = proposal.entity_candidates.get(key, {})
        if item.new_entity:
            try:
                draft = NewEntityProposal.model_validate(candidate.get("new_entity"))
            except ValueError as error:
                raise HTTPException(
                    422, "New entity must match the reviewed proposal"
                ) from error
            if draft != item.new_entity:
                raise HTTPException(422, "New entity must match the reviewed proposal")
        if item.entity_slug and key in proposal.ai:
            suggested_slug = candidate.get("entity_slug")
            if suggested_slug is not None and str(suggested_slug) != item.entity_slug:
                raise HTTPException(422, "Entity must match the reviewed proposal")
        facet = item.model_dump(exclude={"origin"})
        if key in proposal.catalog:
            if item.origin == "ai":
                raise HTTPException(
                    status_code=422,
                    detail=f"{item.type} '{item.value}' was proposed by the catalog",
                )
            facet.update(
                provenance="manual",
                provenance_model=None,
                rationale=f"catalog:{proposal.catalog_version}",
            )
            if label := proposal.catalog_labels.get(key):
                facet.update(
                    catalog_label_mbid=label["label_mbid"],
                    catalog_label_role=label.get("role"),
                )
        elif key in proposal.ai:
            if item.origin == "catalog":
                raise HTTPException(
                    status_code=422,
                    detail=f"{item.type} '{item.value}' was proposed by AI",
                )
            facet.update(provenance="ai_inference", provenance_model=proposal.model)
        else:
            if item.origin != "manual":
                raise HTTPException(
                    status_code=422,
                    detail=(
                        f"{item.type} '{item.value}' is not a {item.origin} value "
                        "of the reviewed proposal"
                    ),
                )
            facet.update(provenance="manual", provenance_model=None)
        facets.append(facet)
    from crate.db.repositories.artist_facets import approve_reviewed_artist_facets
    from crate.db.repositories.entities import EntityConflictError, EntityNotFoundError

    # A catalog value left out is rejected for good, unless it was below the
    # covering confidence: left unticked, it just stays an inactive catalog row.
    rejected = proposal.catalog - kept - proposal.catalog_low
    try:
        saved = approve_reviewed_artist_facets(
            artist_id,
            facets,
            rejected=sorted(rejected),
            entity_dimensions=body.entity_dimensions or (),
            replace_stored_facets=body.replace_stored_facets,
            reviewed_task_id=body.task_id,
        )
    except EntityConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (ValueError, EntityNotFoundError) as error:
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
    return _approve_artist_facets(artist, body, request)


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
    return _approve_artist_facets(artist, body, request)
