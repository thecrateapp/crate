"""Schema models for search, track metadata, and media-browse endpoints."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

from crate.api.schemas.common import (
    IdentityFieldsMixin,
    OkResponse,
    TaskEnqueueResponse,
    TrackMediaFieldsMixin,
)
from crate.api.schemas.decks import DecksProfileQuality
from crate.api.schemas.radio import RadioTrack


class SearchArtistResultResponse(IdentityFieldsMixin):
    model_config = ConfigDict(extra="allow")

    id: int | None = None
    entity_uid: str | None = None
    slug: str | None = None
    name: str
    album_count: int | None = None
    has_photo: bool | int | None = None


class SearchAlbumResultResponse(IdentityFieldsMixin):
    model_config = ConfigDict(extra="allow")

    id: int | None = None
    entity_uid: str | None = None
    slug: str | None = None
    artist: str
    artist_id: int | None = None
    artist_entity_uid: str | None = None
    artist_slug: str | None = None
    name: str
    year: str | int | None = None
    has_cover: bool | int | None = None


class TrackRefResponse(IdentityFieldsMixin, TrackMediaFieldsMixin):
    model_config = ConfigDict(extra="allow")

    id: int | None = None
    entity_uid: str | None = None
    slug: str | None = None
    title: str
    artist: str
    artist_id: int | None = None
    artist_entity_uid: str | None = None
    artist_slug: str | None = None
    album_id: int | None = None
    album_entity_uid: str | None = None
    album_slug: str | None = None
    album: str
    path: str | None = None
    duration: float | int | None = None
    year: str | int | None = None
    genre: str | None = None
    bpm: float | None = None
    audio_key: str | None = None
    audio_scale: str | None = None
    has_cover: bool | int | None = None
    cover_url: str | None = None
    energy: float | None = None
    danceability: float | None = None
    valence: float | None = None
    bliss_vector: list[float] | None = None
    camelot: str | None = None
    analysis_required: bool | None = None


class FederationSearchStatusResponse(BaseModel):
    complete: bool
    attempted_peers: int = 0
    completed_peers: int = 0
    failed_peer_uids: list[str] = Field(default_factory=list)
    timed_out_peer_uids: list[str] = Field(default_factory=list)


class SearchTrackResultResponse(TrackRefResponse):
    playable: bool | None = Field(
        default=None,
        description=(
            "Only in DJ search results (fields=dj, or an access-token DJ "
            "query). True when the track's audio file is present in the "
            "library, so its stream endpoints can serve it; false when the "
            "row exists but the file is missing or unreadable. Checked on "
            "every request. Omitted by the other search scopes."
        ),
    )
    source_revision: str | None = Field(
        default=None,
        description=(
            "Only in DJ search results (fields=dj, or an access-token DJ "
            "query), as on the Decks track pages: revision of the audio file "
            "on disk (same value as a current profile's source revision). "
            "Omitted when the track is not playable."
        ),
    )
    profile_quality: DecksProfileQuality | None = Field(
        default=None,
        description=(
            "Only in DJ search results (fields=dj, or an access-token DJ "
            "query), as on the Decks track pages: quality of the Smart Mix "
            "profile GET /api/tracks/by-entity/{uid}/mix-profile serves, "
            "'unavailable' when its analysis failed. Omitted when there is "
            "none."
        ),
    )


class SearchEntityResultResponse(BaseModel):
    slug: str
    name: str


class SearchResponse(BaseModel):
    artists: list[SearchArtistResultResponse] = Field(default_factory=list)
    albums: list[SearchAlbumResultResponse] = Field(default_factory=list)
    tracks: list[SearchTrackResultResponse] = Field(default_factory=list)
    scenes: list[SearchEntityResultResponse] | None = None
    labels: list[SearchEntityResultResponse] | None = None
    federation: FederationSearchStatusResponse | None = None


class FavoriteItemResponse(BaseModel):
    item_type: str
    item_id: str
    created_at: datetime | str | None = None


class FavoritesResponse(BaseModel):
    items: list[FavoriteItemResponse] = Field(default_factory=list)


class FavoriteMutationRequest(BaseModel):
    item_id: str = ""
    type: str = "song"


class TrackRatingRequest(BaseModel):
    rating: int = 0
    track_id: int | None = None
    path: str | None = None


class TrackRatingResponse(OkResponse):
    rating: int


class BlissSignatureResponse(BaseModel):
    texture: float
    motion: float
    density: float


class TrackInfoResponse(IdentityFieldsMixin):
    model_config = ConfigDict(extra="allow")

    entity_uid: str | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    genre: str | None = None
    format: str | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    bit_depth: int | None = None
    bpm: float | int | None = None
    audio_key: str | None = None
    audio_scale: str | None = None
    energy: float | None = None
    danceability: float | None = None
    valence: float | None = None
    acousticness: float | None = None
    instrumentalness: float | None = None
    loudness: float | None = None
    dynamic_range: float | None = None
    mood_json: dict[str, Any] | list[Any] | str | None = None
    lastfm_listeners: int | None = None
    lastfm_playcount: int | None = None
    popularity: float | int | None = None
    rating: int | None = None
    bliss_signature: BlissSignatureResponse | None = None


class EqFeaturesResponse(BaseModel):
    energy: float | None = None
    loudness: float | None = None
    dynamicRange: float | None = None
    brightness: float | None = None
    danceability: float | None = None
    valence: float | None = None
    acousticness: float | None = None
    instrumentalness: float | None = None


class EqCurveResponse(BaseModel):
    source: str
    gains: list[float]
    label: str = ""
    reasoning: str = ""
    genre: dict[str, Any] | None = None


class EffectiveEqResponse(BaseModel):
    trackId: int
    trackEntityUid: str | None = None
    albumId: int | None = None
    albumEntityUid: str | None = None
    gains: list[float] = Field(default_factory=list)
    source: str
    label: str
    reasoning: str = ""
    scope: str | None = None
    targetType: str | None = None
    targetEntityUid: str | None = None
    userId: int | None = None
    genre: dict[str, Any] | None = None
    inheritedFrom: dict[str, str] | None = None


class EqualizerPresetMutationRequest(BaseModel):
    gains: list[float] = Field(min_length=10, max_length=10)
    label: str = ""
    reasoning: str = ""


class EqualizerPresetMutationResponse(OkResponse):
    preset: EffectiveEqResponse | None = None


class AlbumEqualizerPresetMutationResponse(OkResponse):
    albumId: int
    albumEntityUid: str | None = None
    preset: dict[str, Any] | None = None


class GenreRefResponse(BaseModel):
    slug: str
    name: str
    canonical: bool | None = None


class GenrePresetInheritedFromResponse(BaseModel):
    slug: str
    name: str


class GenrePresetResponse(BaseModel):
    gains: list[float] = Field(default_factory=list)
    source: str
    inheritedFrom: GenrePresetInheritedFromResponse | None = None


class TrackGenreResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    primary: GenreRefResponse | None = None
    topLevel: GenreRefResponse | None = None
    source: str | None = None
    preset: GenrePresetResponse | None = None


class DiscoverCompletenessMissingAlbumResponse(BaseModel):
    title: str = ""
    type: str = ""
    year: str | int | None = None


class DiscoverCompletenessArtistResponse(IdentityFieldsMixin):
    model_config = ConfigDict(extra="allow")

    artist_id: int | None = None
    artist_entity_uid: str | None = None
    artist_slug: str | None = None
    artist: str
    has_photo: bool | int | None = None
    listeners: int | None = None
    local_count: int = 0
    mb_count: int = 0
    pct: int = 0
    missing: list[DiscoverCompletenessMissingAlbumResponse] = Field(
        default_factory=list
    )


class DiscoverCompletenessResponse(RootModel[list[DiscoverCompletenessArtistResponse]]):
    pass


class MoodPresetResponse(BaseModel):
    name: str
    track_count: int
    filters: dict[str, float | int] = Field(default_factory=dict)


class MoodPresetsResponse(RootModel[list[MoodPresetResponse]]):
    pass


class MoodTrackResponse(TrackRefResponse):
    bpm: float | int | None = None
    energy: float | None = None
    danceability: float | None = None
    valence: float | None = None


class MoodTracksResponse(BaseModel):
    mood: str
    filters: dict[str, float | int] = Field(default_factory=dict)
    tracks: list[MoodTrackResponse] = Field(default_factory=list)
    count: int


class SimilarTracksResponse(BaseModel):
    tracks: list[RadioTrack] = Field(default_factory=list)


class DiscoverCompletenessRefreshResponse(TaskEnqueueResponse):
    pass


class PlaybackQualityResponse(BaseModel):
    format: str | None = None
    codec: str | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    bit_depth: int | None = None
    bytes: int | None = None
    lossless: bool | None = None
    fallback: bool | None = None
    reason: str | None = None


class PlaybackResolutionResponse(BaseModel):
    stream_url: str
    requested_policy: str
    effective_policy: str
    source: PlaybackQualityResponse
    delivery: PlaybackQualityResponse
    transcoded: bool = False
    cache_hit: bool = False
    preparing: bool = False
    task_id: str | None = None
    variant_id: str | None = None
    variant_status: str | None = None
    playback_session: str
    content_origin: Literal["local", "remote", "imported"]
    entity_uid: str | None = None


class PlaybackPrepareTrackRequest(BaseModel):
    track_id: int | None = None
    entity_uid: str | None = None
    path: str | None = None
    global_track_uid: str | None = None


class PlaybackPrepareRequest(BaseModel):
    policy: str = "original"
    tracks: list[PlaybackPrepareTrackRequest] = Field(default_factory=list)


class PlaybackPrepareItemResponse(BaseModel):
    track_id: int | None = None
    entity_uid: str | None = None
    ok: bool = False
    preparing: bool = False
    cache_hit: bool = False
    transcoded: bool = False
    task_id: str | None = None
    variant_id: str | None = None
    variant_status: str | None = None
    error: str | None = None


class PlaybackPrepareResponse(BaseModel):
    policy: str
    items: list[PlaybackPrepareItemResponse] = Field(default_factory=list)


class PlaybackWarmupRequest(BaseModel):
    limit: int = Field(default=25, ge=1, le=100)
    max_source_bytes: int = Field(
        default=1024 * 1024 * 1024,
        ge=1,
        le=5 * 1024 * 1024 * 1024,
    )
    max_seconds: int = Field(default=60, ge=1, le=600)
    include_data_saver: bool = False


class PlaybackDeliveryStatsResponse(BaseModel):
    tracks: int = 0
    lossless_tracks: int = 0
    hires_tracks: int = 0
    variants: int = 0
    variant_tracks: int = 0
    ready: int = 0
    pending: int = 0
    pending_active: int = 0
    pending_unassigned: int = 0
    pending_stale: int = 0
    running: int = 0
    failed: int = 0
    missing: int = 0
    ready_tracks: int = 0
    cached_bytes: int = 0
    ready_source_bytes: int = 0
    estimated_saved_bytes: int = 0
    coverage_percent: float = 0
    avg_prepare_seconds: float | None = None


class PlaybackTranscodeSlotResponse(BaseModel):
    task_id: str
    started_at: float


class PlaybackTranscodeRuntimeResponse(BaseModel):
    active: int = 0
    limit: int = 1
    slots: list[PlaybackTranscodeSlotResponse] = Field(default_factory=list)


class PlaybackVariantAdminResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    cache_key: str
    track_id: int | None = None
    track_entity_uid: str | None = None
    preset: str
    status: str
    delivery_format: str
    delivery_codec: str
    delivery_bitrate: int
    delivery_sample_rate: int | None = None
    source_format: str | None = None
    source_bitrate: int | None = None
    source_sample_rate: int | None = None
    source_bit_depth: int | None = None
    source_size: int | None = None
    bytes: int | None = None
    error: str | None = None
    task_id: str | None = None
    task_status: str | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    created_at: datetime | str | None = None
    updated_at: datetime | str | None = None
    completed_at: datetime | str | None = None


class AdminPlaybackDeliveryResponse(BaseModel):
    stats: PlaybackDeliveryStatsResponse
    runtime: PlaybackTranscodeRuntimeResponse
    recent_variants: list[PlaybackVariantAdminResponse] = Field(default_factory=list)
