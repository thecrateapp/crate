"""Request and response models for Soulseek discography batches."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from crate.api.schemas.common import ApiErrorResponse

_MBID_PATTERN = (
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


class MusicBrainzArtistCandidate(BaseModel):
    mbid: str
    name: str
    disambiguation: str = ""
    country: str = ""
    begin: str = ""
    end: str = ""
    score: int = 0


class MusicBrainzArtistSearchResponse(BaseModel):
    items: list[MusicBrainzArtistCandidate]


class DiscographyLocalQuality(BaseModel):
    format: str | None = None
    bit_depth: int | None = None


class DiscographyReleaseGroup(BaseModel):
    release_group_mbid: str
    title: str
    primary_type: str = ""
    secondary_types: list[str] = Field(default_factory=list)
    first_release_date: str = ""
    year: str = ""
    in_library: bool = False
    local_album_id: int | None = None
    local_quality: DiscographyLocalQuality | None = None
    default_selected: bool = False


class DiscographyResponse(BaseModel):
    artist_mbid: str
    artist_name: str
    local_artist_name: str | None = None
    release_groups: list[DiscographyReleaseGroup]
    # Largest batch the create endpoint accepts, so the selection UI can show it.
    max_albums: int


class ArtistMbidUpdateRequest(BaseModel):
    mbid: str = Field(pattern=_MBID_PATTERN)


class ArtistMbidUpdateResponse(BaseModel):
    saved: bool
    mbid: str | None = None


class DiscographyBatchItemRequest(BaseModel):
    release_group_mbid: str = Field(min_length=1, max_length=64)
    upgrade: bool = False


class DiscographyBatchCreateRequest(BaseModel):
    artist_mbid: str = Field(pattern=_MBID_PATTERN)
    artist_name: str = Field(min_length=1, max_length=300)
    library_artist_id: int | None = None
    items: list[DiscographyBatchItemRequest] = Field(min_length=1)


class DiscographyBatchCreateResponse(BaseModel):
    batch_id: str
    task_id: str


class DiscographyBatchConflictResponse(ApiErrorResponse):
    """409 on batch create: a live batch already exists for the artist."""

    batch_id: str = Field(description="The live batch of the same artist.")


class DiscographySelection(BaseModel):
    item_id: int
    candidate_index: int = Field(ge=0)


class DiscographyDownloadRequest(BaseModel):
    selections: list[DiscographySelection] = Field(min_length=1)


def _candidate_response(candidate: dict[str, Any]) -> dict[str, Any]:
    sent = {key: field for key, field in candidate.items() if key != "files"}
    if "cannot_complete" not in sent:
        # Candidates saved before matching set the flag: same rule as
        # ``soulseek_discography_matching.cannot_complete``.
        expected = int(sent.get("expected_track_count") or 0)
        sent["cannot_complete"] = expected > 0 and expected > int(
            sent.get("audio_count") or 0
        )
    return sent


class DiscographyItemResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: int
    batch_id: str
    position: int
    release_group_mbid: str
    title: str
    primary_type: str | None = None
    secondary_types: list[str] = Field(default_factory=list)
    first_release_date: str | None = None
    local_album_id: int | None = None
    upgrade: bool = False
    status: str
    edition_track_counts: Any | None = None
    search_id: str | None = None
    search_started_at: datetime | None = None
    search_query_index: int = 0
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    selected_candidate: int | None = None
    download_task_id: str | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    updated_at: datetime | None = None

    @field_validator("candidates", mode="before")
    @classmethod
    def _drop_candidate_files(cls, value: Any) -> Any:
        # The stored file lists feed the download worker; the admin never reads them.
        if not isinstance(value, list):
            return value
        return [
            _candidate_response(candidate) if isinstance(candidate, dict) else candidate
            for candidate in value
        ]


class DiscographyBatchSummaryResponse(BaseModel):
    id: str
    artist_name: str
    artist_mbid: str
    library_artist_id: int | None = None
    status: str
    task_id: str | None = None
    created_by: int | None = None
    next_search_at: datetime | None = None
    last_dispatched_at: datetime | None = None
    error: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class DiscographyBatchListItemResponse(DiscographyBatchSummaryResponse):
    counts: dict[str, int] = Field(default_factory=dict)


class DiscographyBatchListResponse(BaseModel):
    items: list[DiscographyBatchListItemResponse]


class DiscographyBatchResponse(DiscographyBatchSummaryResponse):
    items: list[DiscographyItemResponse]
