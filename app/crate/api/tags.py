from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from crate.api._deps import (
    album_library_dir,
    library_path,
    library_relative_path,
    safe_path,
)
from crate.api.openapi_responses import (
    AUTH_ERROR_RESPONSES,
    error_response,
    merge_responses,
)
from crate.api.schemas.common import TaskEnqueueResponse
from crate.api.schemas.utility import (
    AlbumTagsUpdate,
    ArtistMetadataUpdate,
    TrackTagsUpdate,
)
from crate.api.permissions import require_permission
from crate.db.repositories.library import (
    get_library_album_by_entity_uid,
    get_library_album_by_id,
    get_library_artist_by_entity_uid,
    get_library_artist_by_id,
    get_track_path_by_id,
)
from crate.db.repositories.tasks import create_task

router = APIRouter(tags=["metadata"])

_TAG_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        404: error_response("The requested album or track could not be found."),
        422: error_response("The request payload failed validation."),
    },
)


def _update_artist_metadata(
    request: Request, artist: Mapping[str, Any], data: ArtistMetadataUpdate
):
    actor = require_permission(request, "library.metadata.write")
    metadata = data.model_dump(exclude_unset=True)
    if not metadata:
        raise HTTPException(status_code=422, detail="No metadata fields provided")

    task_id = create_task(
        "update_artist_metadata",
        {
            "artist_id": artist.get("id"),
            "artist_entity_uid": artist.get("entity_uid"),
            "artist_name": artist.get("name"),
            "metadata": metadata,
            "actor_user_id": actor.get("id"),
        },
    )
    return {"task_id": task_id}


@router.put(
    "/api/artists/by-entity/{artist_entity_uid}/metadata",
    response_model=TaskEnqueueResponse,
    responses=_TAG_RESPONSES,
    summary="Queue an artist-metadata update by entity UID",
)
def api_update_artist_metadata_by_entity_uid(
    request: Request, artist_entity_uid: str, data: ArtistMetadataUpdate
):
    artist = get_library_artist_by_entity_uid(artist_entity_uid)
    if not artist:
        raise HTTPException(status_code=404, detail="Not found")
    return _update_artist_metadata(request, artist, data)


@router.put(
    "/api/artists/{artist_id}/metadata",
    response_model=TaskEnqueueResponse,
    responses=_TAG_RESPONSES,
    summary="Queue an artist-metadata update",
)
def api_update_artist_metadata_by_id(
    request: Request, artist_id: int, data: ArtistMetadataUpdate
):
    artist = get_library_artist_by_id(artist_id)
    if not artist:
        raise HTTPException(status_code=404, detail="Not found")
    return _update_artist_metadata(request, artist, data)


def _update_album_tags(
    request: Request, album: Mapping[str, Any] | None, data: AlbumTagsUpdate
):
    actor = require_permission(request, "library.metadata.write")
    resolved = album_library_dir(album)
    if album is None or resolved is None:
        raise HTTPException(status_code=404, detail="Not found")
    _, album_path = resolved

    album_fields = {}
    for field in ["artist", "albumartist", "album", "date", "genre"]:
        val = getattr(data, field, None)
        if val is not None:
            album_fields[field] = val

    task_id = create_task(
        "update_album_tags",
        {
            "album_id": album.get("id"),
            "album_entity_uid": album.get("entity_uid"),
            "album_path": album_path,
            # Names from the album row: the admin task list labels the task with
            # them and the worker re-syncs the album under this artist.
            "artist_folder": album.get("artist"),
            "album_folder": album.get("name"),
            "album_fields": album_fields,
            "track_tags": data.tracks,
            "actor_user_id": actor.get("id"),
        },
    )
    return {"task_id": task_id}


@router.put(
    "/api/albums/{album_id}/tags",
    response_model=TaskEnqueueResponse,
    responses=_TAG_RESPONSES,
    summary="Queue an album-tag update",
)
def api_update_tags_by_id(request: Request, album_id: int, data: AlbumTagsUpdate):
    return _update_album_tags(request, get_library_album_by_id(album_id), data)


@router.put(
    "/api/albums/by-entity/{album_entity_uid}/tags",
    response_model=TaskEnqueueResponse,
    responses=_TAG_RESPONSES,
    summary="Queue an album-tag update by entity UID",
)
def api_update_tags_by_entity_uid(
    request: Request, album_entity_uid: str, data: AlbumTagsUpdate
):
    return _update_album_tags(
        request, get_library_album_by_entity_uid(album_entity_uid), data
    )


def _update_track_tags(
    request: Request,
    filepath: str,
    data: TrackTagsUpdate,
    *,
    track_id: int | None = None,
):
    actor = require_permission(request, "library.metadata.write")
    lib = library_path()
    track_path = safe_path(lib, filepath)
    if not track_path or not track_path.is_file():
        raise HTTPException(status_code=404, detail="Not found")

    params: dict[str, Any] = {
        "filepath": filepath,
        "tags": data.model_dump(),
        "actor_user_id": actor.get("id"),
    }
    if track_id is not None:
        params["track_id"] = track_id
    task_id = create_task("update_track_tags", params)
    return {"task_id": task_id}


@router.put(
    "/api/tracks/{track_id}/tags",
    response_model=TaskEnqueueResponse,
    responses=_TAG_RESPONSES,
    summary="Queue a track-tag update",
)
def api_update_track_tags_by_id(request: Request, track_id: int, data: TrackTagsUpdate):
    filepath = get_track_path_by_id(track_id)
    if not filepath:
        raise HTTPException(status_code=404, detail="Not found")
    filepath = library_relative_path(filepath, library_path())
    return _update_track_tags(request, filepath, data, track_id=track_id)
