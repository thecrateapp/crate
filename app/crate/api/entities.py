"""Authenticated local-library scene and label APIs."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, TypeVar

from fastapi import APIRouter, HTTPException, Query, Request

from crate.api import cache_events
from crate.api.openapi_responses import (
    AUTH_ERROR_RESPONSES,
    error_response,
    merge_responses,
)
from crate.api.permissions import require_permission
from crate.api.schemas.entities import (
    AliasRequest,
    AnchorRequest,
    EntityAssignmentRequest,
    EntityListOut,
    EntityMemberListOut,
    EntityMutationOut,
    LabelCreate,
    LabelOut,
    LabelUpdate,
    MergeRequest,
    SceneCreate,
    SceneKind,
    SceneOut,
    SceneUpdate,
)
from crate.db.queries.entities import (
    EntityKind,
    get_entity,
    get_entity_page,
    list_entities,
)
from crate.db.repositories import entities as repository
from crate.entities import EntityValidationError

_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        404: error_response("Entity or artist not found."),
        409: error_response("The entity change conflicts with existing data."),
        422: error_response("Invalid entity attributes or membership."),
    },
)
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


def _attributes(body: SceneCreate | SceneUpdate | LabelCreate | LabelUpdate) -> dict:
    attrs = body.model_dump(exclude_unset=True)
    if attrs.pop("ai_task_id", None):
        raise HTTPException(422, "A description task cannot be linked yet")
    if any(
        field in attrs and attrs[field] is None
        for field in ("name", "kind", "reviewed")
    ):
        raise HTTPException(422, "Name, kind and reviewed cannot be null")
    return attrs


def _router_for(entity_kind: EntityKind) -> APIRouter:
    router = APIRouter(prefix=f"/api/{entity_kind}s", tags=["genres"])
    output = SceneOut if entity_kind == "scene" else LabelOut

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
        return _entity_page_or_404(entity_kind, slug, limit, offset)

    def update(request: Request, slug: str, body: SceneUpdate | LabelUpdate):
        require_permission(request, _CURATE)
        result = _write(repository.update_entity, entity_kind, slug, _attributes(body))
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
        _invalidate(entity_kind, entity["slug"])
        return {"ok": True, "slug": entity["slug"]}

    return router


scenes_router = _router_for("scene")
labels_router = _router_for("label")
