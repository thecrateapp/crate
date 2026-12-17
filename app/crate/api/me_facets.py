"""Per-user listening on genre, scene and label pages."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request

from crate.api.openapi_responses import (
    AUTH_ERROR_RESPONSES,
    error_response,
    merge_responses,
)
from crate.api.permissions import require_permission
from crate.api.schemas.entities import EntityMemberOut
from crate.api.schemas.genres import GenreArtistRef
from crate.api.schemas.me import FacetSummaryResponse
from crate.db.queries.user_facet_summary import (
    get_user_facet_summary,
    list_user_facet_artists,
)

router = APIRouter(prefix="/api/me", tags=["me"])

_VIEW = "library.view"

_FACET_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        404: error_response("The genre, scene or label could not be found."),
        422: error_response("The request payload failed validation."),
    },
)


@router.get(
    "/facets/{kind}/{slug}/summary",
    response_model=FacetSummaryResponse,
    responses=_FACET_RESPONSES,
    summary="Get the signed-in user's listening on a genre, scene or label",
)
def api_me_facet_summary(
    request: Request, kind: Literal["genre", "scene", "label"], slug: str
):
    user = require_permission(request, _VIEW)
    summary = get_user_facet_summary(user["id"], kind, slug)
    if summary is None:
        raise HTTPException(status_code=404, detail="Facet not found")
    return summary


@router.get(
    "/facets/{kind}/{slug}/artists",
    response_model=list[EntityMemberOut | GenreArtistRef],
    responses=_FACET_RESPONSES,
    summary="List the artists of a facet the user has heard or never heard",
)
def api_me_facet_artists(
    request: Request,
    kind: Literal["genre", "scene", "label"],
    slug: str,
    filter: Annotated[Literal["heard", "new"], Query()],  # noqa: A002
    limit: int = Query(50, ge=1, le=200),
):
    user = require_permission(request, _VIEW)
    artists = list_user_facet_artists(user["id"], kind, slug, filter, limit=limit)
    if artists is None:
        raise HTTPException(status_code=404, detail="Facet not found")
    return artists
