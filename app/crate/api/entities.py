"""Authenticated local-library scene and label APIs."""

from __future__ import annotations

import base64
import logging
from collections.abc import Callable
from typing import Annotated, TypeVar

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response

from crate.ai.contracts import AIConfigurationError
from crate.api import cache_events
from crate.api.openapi_responses import (
    AUTH_ERROR_RESPONSES,
    error_response,
    merge_responses,
)
from crate.api.artwork_delivery import deliver_artwork
from crate.api.permissions import require_permission
from crate.api.schemas.common import TaskEnqueueResponse
from crate.api.schemas.entity_refinement import (
    EntityRefinementApprovalOut,
    EntityRefinementApprovalRequest,
)
from crate.api.schemas.entities import (
    AliasRequest,
    AnchorRequest,
    EntityCoverUpdateOut,
    EntityAssignmentRequest,
    EntityListOut,
    EntityMemberListOut,
    EntityMutationOut,
    EntityPlayTracksOut,
    EntitySweepRequest,
    LabelCreate,
    LabelOut,
    LabelUpdate,
    MergeRequest,
    RawTagLinksRequest,
    SceneCreate,
    SceneKind,
    SceneOut,
    SceneUpdate,
)
from crate.db.queries.entities import (
    RELATED_ENTITY_FIELDS,
    EntityKind,
    get_entity,
    get_entity_page,
    list_entities,
)
from crate.artwork_variants import ArtworkAsset
from crate.db.queries.entity_play_tracks import (
    PLAY_TRACKS_LIMIT,
    list_entity_play_tracks,
)
from crate.db.queries.entity_refinement import (
    entity_refinement_dedup_key,
    latest_entity_refinement_task_id,
)
from crate.db.repositories import entities as repository
from crate.db.repositories.entity_refinement import apply_entity_refinement
from crate.db.repositories.tasks import create_task
from crate.entity_covers import (
    delete_entity_cover,
    entity_cover_abspath,
    entity_cover_public_url,
)
from crate.entities import EntityValidationError
from crate.entity_refinement import (
    EntityRefinementResult,
    RefinementSelectionError,
    parse_refinement_result,
    reviewed_refinement_plan,
)
from crate.llm.prompts.entity_description import ENTITY_DESCRIPTION_ACTIONS
from crate.llm.prompts.entity_refinement import ENTITY_REFINEMENT_ACTIONS
from crate.worker_handlers.entities import ARTIST_ACTION

_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        404: error_response("Entity or artist not found."),
        409: error_response("The entity change conflicts with existing data."),
        422: error_response("Invalid entity attributes or membership."),
    },
)
log = logging.getLogger(__name__)
_IMAGE_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        200: {
            "description": "Binary image response.",
            "content": {"image/jpeg": {}, "image/png": {}, "image/webp": {}},
        },
        404: error_response("The entity or its cover could not be found."),
    },
)
_COVER_RESPONSES = merge_responses(
    _RESPONSES,
    {400: error_response("The uploaded cover image is empty or too large.")},
)
_MAX_COVER_BYTES = 20 * 1024 * 1024
_T = TypeVar("_T")
_ViewLimit = Annotated[int, Query(ge=1, le=200)]
_ViewOffset = Annotated[int, Query(ge=0)]
_CURATE = "curation.genres.write"
_ASSIGN = "library.metadata.write"
_VIEW = "library.view"


def _entity_or_404(kind: EntityKind, slug: str) -> dict:
    entity = get_entity(kind, slug)
    if entity is None:
        raise HTTPException(404, f"Unknown {kind}: {slug}")
    return entity


def _entity_page_or_404(kind: EntityKind, slug: str, limit: int, offset: int) -> dict:
    entity = get_entity_page(kind, slug, limit=limit, offset=offset)
    if entity is None:
        raise HTTPException(404, f"Unknown {kind}: {slug}")
    return entity


def _related_cover_urls(kind: EntityKind, entity: dict) -> dict:
    """Turn each related entity's stored cover path into its public cover URL."""
    for field, related_kind in RELATED_ENTITY_FIELDS[kind].items():
        value = entity.get(field)
        items = value if isinstance(value, list) else [value] if value else []
        for item in items:
            item["cover_url"] = (
                entity_cover_public_url(related_kind, item["slug"])
                if item.get("cover_path")
                else None
            )
    return entity


def _write(operation: Callable[..., _T], *args, **kwargs) -> _T:
    try:
        return operation(*args, **kwargs)
    except repository.EntityNotFoundError as error:
        raise HTTPException(404, str(error)) from error
    except repository.EntityConflictError as error:
        raise HTTPException(409, str(error)) from error
    except EntityValidationError as error:
        raise HTTPException(422, str(error)) from error


def _invalidate(kind: EntityKind, *slugs: str, artist_id: int | None = None) -> None:
    artist = (f"artist:{artist_id}",) if artist_id is not None else ()
    cache_events.broadcast_invalidation(
        "library", "browse:artists", *artist, *(f"{kind}:{slug}" for slug in slugs)
    )
    cache_events.wait_for_cache_invalidation()


def _remove_cover_file(cover_path: str | None) -> None:
    try:
        delete_entity_cover(cover_path)
    except OSError:
        log.warning("Could not remove entity cover file %s", cover_path, exc_info=True)


def _attributes(
    body: SceneCreate | SceneUpdate | LabelCreate | LabelUpdate,
    *,
    entity_kind: EntityKind | None = None,
    entity: dict | None = None,
) -> dict:
    attrs = body.model_dump(exclude_unset=True)
    if task_id := attrs.pop("ai_task_id", None):
        if entity is None:
            raise HTTPException(422, "A description draft requires an existing entity")
        attrs.update(
            _description_metadata(
                task_id, entity_kind, entity, attrs.get("description")
            )
        )
    if any(
        field in attrs and attrs[field] is None
        for field in ("name", "kind", "reviewed")
    ):
        raise HTTPException(422, "Name, kind and reviewed cannot be null")
    return attrs


def _description_metadata(
    task_id: str, kind: EntityKind | None, entity: dict, description: str | None
) -> dict:
    from crate.db.queries.tasks import get_task

    task = get_task(task_id) or {}
    params = task.get("params") or {}
    result = task.get("result") or {}
    if (
        task.get("type") != "generate_entity_description"
        or task.get("status") != "completed"
        or params.get("kind") != kind
        or params.get("slug") != entity["slug"]
        or (
            params.get("entity_uid")
            and params["entity_uid"] != str(entity["entity_uid"])
        )
        or not description
        or result.get("description") != description
        or not result.get("model")
    ):
        raise HTTPException(
            422, "Description must match a completed draft for this entity"
        )
    return {"description_source": "ai", "description_model": result["model"]}


def _queue_enrichment(
    task_type: str, action: str, actor: dict, params: dict, dedup_key: str
) -> dict:
    from crate.ai.consumers import accept_action
    from crate.db.repositories.tasks import (
        create_task_dedup,
        find_active_task_by_type_params,
    )

    try:
        acceptance = accept_action(action)
    except AIConfigurationError as error:
        raise HTTPException(
            422, detail={"code": error.code, "message": error.message}
        ) from error
    payload = {**params, "actor_user_id": actor.get("id"), "ai_acceptance": acceptance}
    task_id = create_task_dedup(task_type, payload, dedup_key=dedup_key)
    if task_id is None:
        task_id = find_active_task_by_type_params(task_type, dedup_key=dedup_key)
    if task_id is None:
        raise HTTPException(409, "Entity enrichment is already running")
    return {"task_id": task_id}


_REFINE_APPROVE_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        404: error_response("Entity not found."),
        409: error_response(
            "The refinement has not completed, a newer one exists, or the "
            "change conflicts with existing data."
        ),
        422: error_response(
            "The task is not a refinement of this entity, or the selection is "
            "not in its proposal or does not validate."
        ),
    },
)


def _reviewed_refinement(
    kind: EntityKind, entity: dict, task_id: str
) -> EntityRefinementResult:
    """The proposal of a completed refinement task about this entity.

    422 when the task is not a refinement of this entity (another entity,
    another kind, another task type); 409 when it has not completed or a newer
    completed refinement of the entity exists.
    """
    from crate.db.queries.tasks import get_task

    entity_uid = str(entity["entity_uid"])
    task = get_task(task_id) or {}
    params = task.get("params") or {}
    if (
        task.get("type") != "refine_entity"
        or params.get("kind") != kind
        or str(params.get("entity_uid") or "") != entity_uid
    ):
        raise HTTPException(422, f"task_id is not a refinement of this {kind}")
    if task.get("status") != "completed":
        raise HTTPException(409, "The refinement has not completed")
    if latest_entity_refinement_task_id(kind, entity_uid) != task_id:
        raise HTTPException(409, f"A newer refinement of this {kind} exists")
    try:
        result = parse_refinement_result(task.get("result"))
    except RefinementSelectionError as error:
        raise HTTPException(422, str(error)) from error
    if result.entity.kind != kind or result.entity.entity_uid != entity_uid:
        raise HTTPException(422, f"task_id is not a refinement of this {kind}")
    return result


def _router_for(entity_kind: EntityKind) -> APIRouter:
    router = APIRouter(prefix=f"/api/{entity_kind}s", tags=["genres"])
    output = SceneOut if entity_kind == "scene" else LabelOut

    if entity_kind == "scene":

        @router.post(
            "/enrichment/sweep",
            response_model=TaskEnqueueResponse,
            responses=_RESPONSES,
            summary="Queue an artist entity enrichment sweep",
        )
        def sweep(request: Request, body: EntitySweepRequest):
            actor = require_permission(request, _ASSIGN)
            return _queue_enrichment(
                "sweep_entity_artists",
                ARTIST_ACTION,
                actor,
                {"limit": body.limit},
                "artist-entities-sweep",
            )

    @router.post(
        "/{slug}/description/generate",
        response_model=TaskEnqueueResponse,
        responses=_RESPONSES,
        summary=f"Queue a draft {entity_kind} description",
    )
    def generate_description(request: Request, slug: str):
        actor = require_permission(request, _CURATE)
        entity = _entity_or_404(entity_kind, slug)
        return _queue_enrichment(
            "generate_entity_description",
            ENTITY_DESCRIPTION_ACTIONS[entity_kind],
            actor,
            {
                "kind": entity_kind,
                "slug": entity["slug"],
                "entity_uid": str(entity["entity_uid"]),
            },
            f"entity-description:{entity_kind}:{entity['entity_uid']}",
        )

    @router.post(
        "/{slug}/refine",
        response_model=TaskEnqueueResponse,
        responses=_RESPONSES,
        summary=f"Queue an AI refinement proposal for a {entity_kind}",
    )
    def refine(request: Request, slug: str):
        actor = require_permission(request, _ASSIGN)
        entity = _entity_or_404(entity_kind, slug)
        entity_uid = str(entity["entity_uid"])
        return _queue_enrichment(
            "refine_entity",
            ENTITY_REFINEMENT_ACTIONS[entity_kind],
            actor,
            {"kind": entity_kind, "slug": entity["slug"], "entity_uid": entity_uid},
            entity_refinement_dedup_key(entity_kind, entity_uid),
        )

    @router.post(
        "/{slug}/refine/approve",
        response_model=EntityRefinementApprovalOut,
        responses=_REFINE_APPROVE_RESPONSES,
        summary=f"Apply selected items of a {entity_kind} refinement proposal",
    )
    def approve_refinement(
        request: Request, slug: str, body: EntityRefinementApprovalRequest
    ):
        # Each part needs its own capability, checked before anything is read
        # or written: a caller without one gets 403 and nothing is applied.
        members = bool(body.remove_artist_ids or body.add_artist_ids)
        curation = bool(body.metadata_fields or body.aliases)
        if members or not curation:
            require_permission(request, _ASSIGN)
        if curation:
            require_permission(request, _CURATE)
        entity = _entity_or_404(entity_kind, slug)
        result = _reviewed_refinement(entity_kind, entity, body.task_id)
        try:
            plan = reviewed_refinement_plan(
                result,
                remove_artist_ids=body.remove_artist_ids,
                add_artist_ids=body.add_artist_ids,
                metadata_fields=body.metadata_fields,
                aliases=body.aliases,
            )
        except RefinementSelectionError as error:
            raise HTTPException(422, str(error)) from error
        summary = _write(
            apply_entity_refinement, entity_kind, str(entity["entity_uid"]), plan
        )
        artists = sorted({*summary["removed"], *summary["added"]})
        cache_events.broadcast_invalidation(
            "library",
            "browse:artists",
            *(f"artist:{artist_id}" for artist_id in artists),
            f"{entity_kind}:{summary['slug']}",
            *summary["touched"],
        )
        cache_events.wait_for_cache_invalidation()
        return summary

    @router.get(
        "",
        response_model=EntityListOut,
        responses=_RESPONSES,
        summary=f"List {entity_kind}s",
    )
    def list_route(
        request: Request,
        q: Annotated[str | None, Query(max_length=200)] = None,
        kind: SceneKind | None = None,
        reviewed: bool | None = None,
        limit: _ViewLimit = 50,
        offset: _ViewOffset = 0,
    ):
        require_permission(request, _VIEW)
        if entity_kind == "label" and kind is not None:
            raise HTTPException(422, "Kind is a scene filter")
        items, total = list_entities(
            entity_kind,
            q=q,
            scene_kind=kind,
            reviewed=reviewed,
            limit=limit,
            offset=offset,
        )
        return {"items": items, "total": total}

    def create_route(request: Request, body: SceneCreate | LabelCreate):
        require_permission(request, _CURATE)
        result = _write(
            repository.create_entity, entity_kind, _attributes(body), source="manual"
        )
        _invalidate(entity_kind, result["slug"])
        return result

    create_route.__annotations__["body"] = (
        SceneCreate if entity_kind == "scene" else LabelCreate
    )
    router.add_api_route(
        "",
        create_route,
        methods=["POST"],
        response_model=output,
        responses=_RESPONSES,
        summary=f"Create a {entity_kind}",
    )

    @router.get(
        "/{slug}/artists",
        response_model=EntityMemberListOut,
        responses=_RESPONSES,
        summary=f"List artists in a {entity_kind}",
    )
    def members(
        request: Request, slug: str, limit: _ViewLimit = 50, offset: _ViewOffset = 0
    ):
        require_permission(request, _VIEW)
        entity = _entity_page_or_404(entity_kind, slug, limit, offset)
        return {"items": entity["members"], "total": entity["artist_count"]}

    @router.get(
        "/{slug}/tracks",
        response_model=EntityPlayTracksOut,
        responses=_RESPONSES,
        summary=f"List the tracks Play queues for a {entity_kind}",
    )
    def play_tracks(
        request: Request,
        slug: str,
        limit: Annotated[int, Query(ge=1, le=PLAY_TRACKS_LIMIT)] = PLAY_TRACKS_LIMIT,
    ):
        require_permission(request, _VIEW)
        entity = _entity_or_404(entity_kind, slug)
        return {
            "items": list_entity_play_tracks(entity_kind, entity["slug"], limit=limit)
        }

    @router.put(
        "/{slug}/artists/{artist_id}",
        response_model=EntityMutationOut,
        responses=_RESPONSES,
        summary=f"Assign an artist to a {entity_kind}",
    )
    def assign(
        request: Request,
        slug: str,
        artist_id: int,
        body: EntityAssignmentRequest | None = None,
    ):
        require_permission(request, _ASSIGN)
        entity = _entity_or_404(entity_kind, slug)
        options = body.model_dump() if body is not None else {}
        _write(
            repository.assign_artist,
            entity_kind,
            artist_id,
            entity["slug"],
            source="manual",
            **options,
        )
        _invalidate(entity_kind, entity["slug"], artist_id=artist_id)
        return {"ok": True, "slug": entity["slug"]}

    @router.delete(
        "/{slug}/artists/{artist_id}",
        response_model=EntityMutationOut,
        responses=_RESPONSES,
        summary=f"Remove an artist from a {entity_kind}",
    )
    def unassign(request: Request, slug: str, artist_id: int):
        require_permission(request, _ASSIGN)
        entity = _entity_or_404(entity_kind, slug)
        _write(repository.unassign_artist, entity_kind, artist_id, entity["slug"])
        _invalidate(entity_kind, entity["slug"], artist_id=artist_id)
        return {"ok": True, "slug": entity["slug"]}

    @router.put(
        "/{slug}/raw-tags",
        response_model=output,
        responses=_RESPONSES,
        summary=f"Replace hybrid raw tag links for a {entity_kind}",
    )
    def set_raw_tags(request: Request, slug: str, body: RawTagLinksRequest):
        require_permission(request, _CURATE)
        result = _write(
            repository.set_raw_tag_links, entity_kind, slug, body.genre_slugs
        )
        _invalidate(entity_kind, result["slug"])
        return result

    @router.post(
        "/{slug}/aliases",
        response_model=output,
        responses=_RESPONSES,
        summary=f"Add a {entity_kind} alias",
    )
    def add_alias(request: Request, slug: str, body: AliasRequest):
        require_permission(request, _CURATE)
        result = _write(repository.add_alias, entity_kind, slug, body.alias)
        _invalidate(entity_kind, result["slug"])
        return result

    @router.delete(
        "/{slug}/aliases/{alias_slug}",
        response_model=output,
        responses=_RESPONSES,
        summary=f"Remove a {entity_kind} alias",
    )
    def remove_alias(request: Request, slug: str, alias_slug: str):
        require_permission(request, _CURATE)
        result = _write(repository.remove_alias, entity_kind, slug, alias_slug)
        _invalidate(entity_kind, result["slug"])
        return result

    @router.post(
        "/{slug}/merge",
        response_model=output,
        responses=_RESPONSES,
        summary=f"Merge a {entity_kind} into another",
    )
    def merge(request: Request, slug: str, body: MergeRequest):
        require_permission(request, _CURATE)
        source = _entity_or_404(entity_kind, slug)
        result = _write(
            repository.merge_entities, entity_kind, source["slug"], body.into
        )
        _invalidate(entity_kind, source["slug"], result["slug"])
        return result

    if entity_kind == "scene":

        @router.put(
            "/{slug}/anchors",
            response_model=SceneOut,
            responses=_RESPONSES,
            summary="Set a scene's anchor labels",
        )
        def set_anchors(request: Request, slug: str, body: AnchorRequest):
            require_permission(request, _CURATE)
            result = _write(repository.set_anchors, slug, body.label_slugs)
            _invalidate("scene", result["slug"])
            return result

    @router.get(
        "/{slug}",
        response_model=output,
        responses=_RESPONSES,
        summary=f"Get {entity_kind} details",
    )
    def detail(
        request: Request, slug: str, limit: _ViewLimit = 50, offset: _ViewOffset = 0
    ):
        require_permission(request, _VIEW)
        entity = get_entity_page(
            entity_kind, slug, limit=limit, offset=offset, with_related=True
        )
        if entity is None:
            raise HTTPException(404, f"Unknown {entity_kind}: {slug}")
        return _related_cover_urls(entity_kind, entity)

    def update(request: Request, slug: str, body: SceneUpdate | LabelUpdate):
        require_permission(request, _CURATE)
        entity = _entity_or_404(entity_kind, slug) if body.ai_task_id else None
        result = _write(
            repository.update_entity,
            entity_kind,
            slug,
            _attributes(body, entity_kind=entity_kind, entity=entity),
        )
        _invalidate(entity_kind, result["slug"])
        return result

    update.__annotations__["body"] = (
        SceneUpdate if entity_kind == "scene" else LabelUpdate
    )
    router.add_api_route(
        "/{slug}",
        update,
        methods=["PATCH"],
        response_model=output,
        responses=_RESPONSES,
        summary=f"Edit a {entity_kind}",
    )

    @router.delete(
        "/{slug}",
        response_model=EntityMutationOut,
        responses=_RESPONSES,
        summary=f"Delete a {entity_kind} without members",
    )
    def delete(request: Request, slug: str):
        require_permission(request, _CURATE)
        entity = _entity_or_404(entity_kind, slug)
        _write(repository.delete_entity, entity_kind, entity["slug"])
        _remove_cover_file(entity.get("cover_path"))
        _invalidate(entity_kind, entity["slug"])
        return {"ok": True, "slug": entity["slug"]}

    @router.post(
        "/{slug}/cover",
        response_model=EntityCoverUpdateOut,
        responses=_COVER_RESPONSES,
        summary=f"Upload a cover image for a {entity_kind}",
    )
    async def upload_cover(request: Request, slug: str, file: UploadFile = File(...)):
        require_permission(request, _CURATE)
        entity = _entity_or_404(entity_kind, slug)
        payload = await file.read()
        if not payload or len(payload) > _MAX_COVER_BYTES:
            raise HTTPException(400, "Invalid cover image")
        task_id = create_task(
            "upload_image",
            {
                "type": "entity_cover",
                "kind": entity_kind,
                "slug": entity["slug"],
                "filename": file.filename or "",
                "content_type": file.content_type,
                "data_b64": base64.b64encode(payload).decode(),
            },
        )
        return {
            "ok": True,
            "slug": entity["slug"],
            "cover_url": entity_cover_public_url(entity_kind, entity["slug"]),
            "task_id": task_id,
        }

    @router.delete(
        "/{slug}/cover",
        response_model=output,
        responses=_RESPONSES,
        summary=f"Remove the cover image of a {entity_kind}",
    )
    def delete_cover(request: Request, slug: str):
        require_permission(request, _CURATE)
        entity = _entity_or_404(entity_kind, slug)
        result = _write(repository.set_cover_path, entity_kind, entity["slug"], None)
        _remove_cover_file(entity.get("cover_path"))
        _invalidate(entity_kind, entity["slug"])
        return result

    @router.get(
        "/{slug}/cover",
        responses=_IMAGE_RESPONSES,
        summary=f"Get the cover image of a {entity_kind}",
    )
    def get_cover(
        request: Request,
        slug: str,
        size: int | None = Query(None, ge=32, le=2048),
        image_format: str | None = Query(None, alias="format", pattern="^webp$"),
    ):
        require_permission(request, _VIEW)
        del image_format
        entity = _entity_or_404(entity_kind, slug)
        cover_path = entity.get("cover_path")
        if not cover_path:
            return Response(status_code=404)
        absolute = entity_cover_abspath(cover_path)
        return deliver_artwork(
            ArtworkAsset(f"{entity_kind}-cover", str(entity["entity_uid"])),  # type: ignore[arg-type]
            requested_size=size,
            local_original=absolute if absolute and absolute.is_file() else None,
            missing_response=Response(status_code=404),
        )

    return router


scenes_router = _router_for("scene")
labels_router = _router_for("label")
