"""Soulseek discography batches: MusicBrainz artist picker and batch lifecycle.

The API only reads, creates rows and enqueues the ``soulseek_discography`` task.
Searching, downloading and importing run in workers.
"""

import logging
import uuid

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from crate.api.acquisition import _require_acquisition_manager
from crate.api.openapi_responses import (
    AUTH_ERROR_RESPONSES,
    error_response,
    merge_responses,
)
from crate.api.schemas.acquisition_discography import (
    ArtistMbidUpdateRequest,
    ArtistMbidUpdateResponse,
    DiscographyBatchConflictResponse,
    DiscographyBatchCreateRequest,
    DiscographyBatchCreateResponse,
    DiscographyBatchListResponse,
    DiscographyBatchResponse,
    DiscographyDownloadRequest,
    DiscographyItemTransfersResponse,
    DiscographyResponse,
    MusicBrainzArtistSearchResponse,
)
from crate.api.schemas.common import TaskEnqueueResponse
from crate.db.cache_settings import get_int_setting
from crate.db.queries.soulseek_discography import (
    get_discography_batch,
    list_discography_batches,
)
from crate.db.repositories.library_artist_reads import get_library_artist_by_id
from crate.db.repositories.library_enrichment_writes import set_artist_mbid_if_missing
from crate.db.repositories.soulseek_discography import (
    ActiveDiscographyBatchExists,
    DiscographyBatchConflict,
    DiscographyBatchNotFound,
    cancel_discography_batch,
    create_discography_batch_with_task,
    resume_discography_batch,
    start_discography_downloads,
)
import musicbrainzngs

from crate.musicbrainz_client import MusicBrainzUnavailable
from crate.musicbrainz_ext import search_artists
from crate.soulseek_discography_progress import item_transfers, with_progress
from crate.soulseek_discography_view import build_discography_view

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/acquisition", tags=["acquisition"])

_MB_UNAVAILABLE_DETAIL = "MusicBrainz is not responding"

_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        404: error_response("The requested resource could not be found."),
        409: error_response("The batch is not in a state that allows this action."),
        422: error_response("The request payload failed validation."),
        503: error_response("MusicBrainz is not responding."),
    },
)

_CREATE_RESPONSES = merge_responses(
    _RESPONSES,
    {
        409: {
            "model": DiscographyBatchConflictResponse,
            "description": "An active discography batch already exists for this artist.",
        },
    },
)


def _musicbrainz_unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail=_MB_UNAVAILABLE_DETAIL)


def _actor_id(user: dict) -> int | None:
    value = user.get("id")
    return int(value) if value is not None else None


def _get_batch_or_404(batch_id: str) -> dict:
    try:
        uuid.UUID(batch_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Batch not found") from None
    batch = get_discography_batch(batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch not found")
    return batch


@router.get(
    "/musicbrainz/artists",
    response_model=MusicBrainzArtistSearchResponse,
    responses=_RESPONSES,
    summary="Search MusicBrainz artists by name",
)
def api_search_musicbrainz_artists(
    request: Request,
    q: str = Query(..., min_length=2, max_length=200),
    limit: int = Query(10, ge=1, le=25),
):
    _require_acquisition_manager(request)
    try:
        return {"items": search_artists(q.strip(), limit=limit)}
    except (MusicBrainzUnavailable, musicbrainzngs.NetworkError):
        raise _musicbrainz_unavailable() from None


@router.get(
    "/musicbrainz/artists/{mbid}/discography",
    response_model=DiscographyResponse,
    responses=_RESPONSES,
    summary="Get a MusicBrainz artist discography crossed with the library",
)
def api_musicbrainz_artist_discography(
    request: Request,
    response: Response,
    mbid: str,
    artist_name: str = Query("", max_length=300),
):
    _require_acquisition_manager(request)
    try:
        view = build_discography_view(mbid, artist_name=artist_name)
    except MusicBrainzUnavailable:
        raise _musicbrainz_unavailable() from None
    if not view["release_groups"]:
        # An empty discography may be a transient MusicBrainz miss: never cache it.
        response.headers["Cache-Control"] = "no-store"
    return {
        **view,
        "max_albums": get_int_setting("soulseek_discography_max_albums", 50),
    }


@router.put(
    "/discography/artists/{artist_id}/mbid",
    response_model=ArtistMbidUpdateResponse,
    responses=_RESPONSES,
    summary="Store a MusicBrainz id on a library artist that has none",
)
def api_set_discography_artist_mbid(
    request: Request, artist_id: int, body: ArtistMbidUpdateRequest
):
    _require_acquisition_manager(request)
    if get_library_artist_by_id(artist_id) is None:
        raise HTTPException(status_code=404, detail="Artist not found")
    saved = set_artist_mbid_if_missing(artist_id, body.mbid)
    artist = get_library_artist_by_id(artist_id) or {}
    return {"saved": saved, "mbid": artist.get("mbid") or None}


@router.post(
    "/discography",
    response_model=DiscographyBatchCreateResponse,
    responses=_CREATE_RESPONSES,
    summary="Create a Soulseek discography batch",
)
def api_create_discography_batch(request: Request, body: DiscographyBatchCreateRequest):
    user = _require_acquisition_manager(request)

    requested: dict[str, bool] = {}
    for entry in body.items:
        requested.setdefault(entry.release_group_mbid, entry.upgrade)
    max_albums = get_int_setting("soulseek_discography_max_albums", 50)
    if len(requested) > max_albums:
        raise HTTPException(
            status_code=422,
            detail=f"A batch can hold at most {max_albums} albums",
        )

    try:
        view = build_discography_view(body.artist_mbid, artist_name=body.artist_name)
    except MusicBrainzUnavailable:
        raise _musicbrainz_unavailable() from None
    groups = {group["release_group_mbid"]: group for group in view["release_groups"]}
    unknown = [mbid for mbid in requested if mbid not in groups]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"Release groups not found for this artist: {', '.join(unknown)}",
        )

    if any(
        groups[mbid].get("local_album_id") and not upgrade
        for mbid, upgrade in requested.items()
    ):
        raise HTTPException(
            status_code=422,
            detail="Albums already in the library can only be added with Search better quality.",
        )

    items = [
        {
            "release_group_mbid": mbid,
            "title": groups[mbid]["title"],
            "primary_type": groups[mbid].get("primary_type") or None,
            "secondary_types": groups[mbid].get("secondary_types") or [],
            "first_release_date": groups[mbid].get("first_release_date") or None,
            "local_album_id": groups[mbid].get("local_album_id"),
            "upgrade": upgrade,
        }
        for mbid, upgrade in requested.items()
    ]
    if not items:
        raise HTTPException(status_code=422, detail="Select at least one album")

    try:
        batch_id, task_id = create_discography_batch_with_task(
            artist_name=body.artist_name,
            artist_mbid=body.artist_mbid,
            library_artist_id=body.library_artist_id,
            created_by=_actor_id(user),
            items=items,
        )
    except ActiveDiscographyBatchExists as exc:
        return JSONResponse(
            status_code=409,
            content={
                "detail": "An active discography batch already exists for this artist",
                "batch_id": exc.batch_id,
            },
        )
    return {"batch_id": batch_id, "task_id": task_id}


@router.get(
    "/discography",
    response_model=DiscographyBatchListResponse,
    responses=_RESPONSES,
    summary="List Soulseek discography batches",
)
def api_list_discography_batches(
    request: Request, limit: int = Query(20, ge=1, le=100)
):
    _require_acquisition_manager(request)
    return {"items": list_discography_batches(limit=limit)}


@router.get(
    "/discography/{batch_id}",
    response_model=DiscographyBatchResponse,
    responses=_RESPONSES,
    summary="Get a Soulseek discography batch with its items",
)
def api_get_discography_batch(request: Request, batch_id: str):
    _require_acquisition_manager(request)
    # One slskd read for the live items; null progress when slskd is down.
    return with_progress(_get_batch_or_404(batch_id))


@router.get(
    "/discography/{batch_id}/items/{item_id}/transfers",
    response_model=DiscographyItemTransfersResponse,
    responses=_RESPONSES,
    summary="Get the live Soulseek transfers of one discography item",
)
def api_get_discography_item_transfers(request: Request, batch_id: str, item_id: int):
    _require_acquisition_manager(request)
    batch = _get_batch_or_404(batch_id)
    item = next((i for i in batch["items"] if i.get("id") == item_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return item_transfers(item)


@router.post(
    "/discography/{batch_id}/download",
    response_model=TaskEnqueueResponse,
    responses=_RESPONSES,
    summary="Start downloading the selected albums of a reviewed batch",
)
def api_start_discography_downloads(
    request: Request, batch_id: str, body: DiscographyDownloadRequest
):
    user = _require_acquisition_manager(request)
    batch = _get_batch_or_404(batch_id)
    if batch["status"] != "review":
        raise HTTPException(status_code=409, detail="The batch is not in review")
    selections = [(entry.item_id, entry.candidate_index) for entry in body.selections]
    try:
        task_id, deduplicated = start_discography_downloads(
            batch_id, selections, actor_user_id=_actor_id(user)
        )
    except DiscographyBatchConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"task_id": task_id, "status": "queued", "deduplicated": deduplicated}


@router.post(
    "/discography/{batch_id}/resume",
    response_model=TaskEnqueueResponse,
    responses=_RESPONSES,
    summary="Resume the driver task of a searching or downloading batch",
)
def api_resume_discography_batch(request: Request, batch_id: str):
    user = _require_acquisition_manager(request)
    _get_batch_or_404(batch_id)
    try:
        task_id, deduplicated = resume_discography_batch(
            batch_id, actor_user_id=_actor_id(user)
        )
    except DiscographyBatchNotFound:
        raise HTTPException(status_code=404, detail="Batch not found") from None
    except DiscographyBatchConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"task_id": task_id, "status": "queued", "deduplicated": deduplicated}


@router.post(
    "/discography/{batch_id}/cancel",
    response_model=DiscographyBatchResponse,
    responses=_RESPONSES,
    summary="Cancel a discography batch and release its items",
)
def api_cancel_discography_batch(request: Request, batch_id: str):
    user = _require_acquisition_manager(request)
    _get_batch_or_404(batch_id)
    try:
        cancel_discography_batch(batch_id, actor_user_id=_actor_id(user))
    except DiscographyBatchNotFound:
        raise HTTPException(status_code=404, detail="Batch not found") from None
    except DiscographyBatchConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return _get_batch_or_404(batch_id)
