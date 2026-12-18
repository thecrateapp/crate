"""Schema models for personal-library and stats endpoints."""

from datetime import date as date_type, datetime
from typing import Any, Literal

from crate.api.schemas.common import TrackMediaFieldsMixin

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    field_validator,
    model_validator,
)

from crate.api.schemas.common import (
    IdentityFieldsMixin,
    OkResponse,
    SnapshotMetadataResponse,
)


from crate.api.schemas.browse import EntityTileResponse
from crate.api.schemas.playlists import PlaylistSummaryResponse


class FollowRequest(BaseModel):
    artist_name: str


class SaveAlbumRequest(BaseModel):
    album_id: int


class LikeTrackRequest(IdentityFieldsMixin):
    track_id: int | None = None
    global_track_uid: str | None = None
    track_entity_uid: str | None = None
    track_path: str | None = None


class RecordPlayRequest(IdentityFieldsMixin):
    track_id: int | None = None
    track_entity_uid: str | None = None
    track_path: str | None = None
    title: str = ""
    artist: str = ""
    album: str = ""


class NowPlayingRequest(IdentityFieldsMixin):
    playing: bool = True
    track_id: int | None = None
    track_entity_uid: str | None = None
    track_path: str | None = None
    title: str = ""
    artist: str = ""
    album: str = ""
    started_at: datetime | None = None
    device_type: str | None = None
    app_platform: str | None = None
    # Crate Decks: the deck (1-4) the track plays on and the mix session it
    # belongs to. Other clients omit both.
    deck: int | None = Field(default=None, ge=1, le=4, strict=True)
    mix_session_id: str | None = Field(default=None, max_length=128)

    @field_validator("mix_session_id", mode="before")
    @classmethod
    def _blank_mix_session_id(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip() or None
        return value


class RecommendationFeedbackRequest(BaseModel):
    surface: str = Field(min_length=1, max_length=80)
    entity_type: str = Field(min_length=1, max_length=40)
    entity_key: str = Field(min_length=1, max_length=240)
    action: str = Field(min_length=1, max_length=40)
    strength: float = Field(default=1.0, ge=0.0, le=10.0)
    reason: str | None = Field(default=None, max_length=160)
    metadata: dict[str, Any] = Field(default_factory=dict)


class RecommendationFeedbackResponse(BaseModel):
    ok: bool = True
    id: int
    surface: str
    entity_type: str
    entity_key: str
    action: str
    expires_at: datetime | None = None


class RecommendationExposureRequest(BaseModel):
    surface: str = Field(min_length=1, max_length=80)
    entity_type: str = Field(min_length=1, max_length=40)
    entity_key: str = Field(min_length=1, max_length=240)
    shown_on: date_type | None = None


class RecommendationExposureResponse(BaseModel):
    ok: bool = True
    id: int
    surface: str
    entity_type: str
    entity_key: str
    shown_on: date_type
    shown_count: int
    cooldown_created: bool = False


class RecordPlayEventRequest(IdentityFieldsMixin):
    client_event_id: str | None = None
    track_id: int | None = None
    global_track_uid: str | None = None
    track_entity_uid: str | None = None
    track_path: str | None = None
    title: str = ""
    artist: str = ""
    album: str = ""
    started_at: datetime
    ended_at: datetime
    played_seconds: float = 0
    track_duration_seconds: float | None = None
    completion_ratio: float | None = None
    was_skipped: bool = False
    was_completed: bool = False
    play_source_type: str | None = None
    play_source_id: str | None = None
    play_source_name: str | None = None
    context_artist: str | None = None
    context_album: str | None = None
    context_playlist_id: int | None = None
    device_type: str | None = None
    app_platform: str | None = None
    playback_session: str | None = Field(default=None, max_length=4096)

    @field_validator("played_seconds")
    @classmethod
    def _validate_played_seconds(cls, value: float) -> float:
        if value < 0:
            raise ValueError("played_seconds must be >= 0")
        return value

    @field_validator("track_duration_seconds")
    @classmethod
    def _validate_track_duration(cls, value: float | None) -> float | None:
        if value is not None and value <= 0:
            raise ValueError("track_duration_seconds must be > 0")
        return value

    @field_validator("completion_ratio")
    @classmethod
    def _validate_completion_ratio(cls, value: float | None) -> float | None:
        if value is not None and not 0 <= value <= 1:
            raise ValueError("completion_ratio must be between 0 and 1")
        return value

    @model_validator(mode="after")
    def _validate_consistency(self):
        if self.started_at > self.ended_at:
            raise ValueError("started_at must be <= ended_at")
        if self.was_skipped and self.was_completed:
            raise ValueError("was_skipped and was_completed cannot both be true")
        if self.track_duration_seconds and self.completion_ratio is not None:
            derived = min(
                1.0, max(0.0, self.played_seconds / self.track_duration_seconds)
            )
            if abs(derived - self.completion_ratio) > 0.15:
                raise ValueError(
                    "completion_ratio does not match played_seconds and track_duration_seconds"
                )
        return self


class ShowReminderRequest(BaseModel):
    reminder_type: str


class ListenBrainzConnectRequest(BaseModel):
    token: str


class LastfmCallbackRequest(BaseModel):
    token: str


class UpdateLocationBody(BaseModel):
    city: str | None = None
    country: str | None = None
    country_code: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    show_radius_km: int | None = None
    show_location_mode: str | None = None


class UserLibraryCountsResponse(BaseModel):
    followed_artists: int
    saved_albums: int
    liked_tracks: int
    playlists: int
    crates: int


class ShowAttendanceAddResponse(OkResponse):
    added: bool


class ShowAttendanceRemoveResponse(OkResponse):
    removed: bool


class ShowReminderCreateResponse(OkResponse):
    added: bool


class UpdateProfileRequest(BaseModel):
    name: str


class UpdateProfileResponse(OkResponse):
    name: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class ScrobbleConnectionResponse(BaseModel):
    connected: bool
    username: str | None = None


class ScrobbleStatusResponse(RootModel[dict[str, ScrobbleConnectionResponse]]):
    pass


class ListenBrainzConnectResponse(OkResponse):
    username: str


class LastfmAuthUrlResponse(BaseModel):
    api_key: str


class NativeLastfmLinkStartRequest(BaseModel):
    code_challenge: str = Field(min_length=43, max_length=43)
    state: str = Field(min_length=16, max_length=256)


class NativeLastfmLinkStartResponse(BaseModel):
    flow_id: str
    authorization_url: str


class NativeLastfmLinkCompleteRequest(BaseModel):
    flow_id: str = Field(min_length=43, max_length=43)
    state: str = Field(min_length=16, max_length=256)
    code_verifier: str = Field(min_length=43, max_length=128)


class NativeLastfmLinkCompleteResponse(OkResponse):
    username: str


class GeolocationResponse(BaseModel):
    city: str
    country: str
    country_code: str
    latitude: float
    longitude: float


class LocationPreferencesResponse(BaseModel):
    city: str | None = None
    country: str | None = None
    country_code: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    show_radius_km: int
    show_location_mode: str


class CitySearchResultResponse(BaseModel):
    city: str
    country: str
    country_code: str
    display_name: str
    latitude: float
    longitude: float


class SyncStatusResponse(BaseModel):
    services: list[Any] = Field(default_factory=list)


class FollowedPlaylistResponse(PlaylistSummaryResponse):
    follower_count: int | None = None
    is_followed: bool = True
    followed_at: datetime | str | None = None


class LibraryPlaylistsPageResponse(BaseModel):
    playlists: list[PlaylistSummaryResponse] = Field(default_factory=list)
    followed_playlists: list[FollowedPlaylistResponse] = Field(default_factory=list)
    followed_curated_playlists: list[FollowedPlaylistResponse] = Field(
        default_factory=list
    )


class FollowedArtistResponse(IdentityFieldsMixin):
    model_config = ConfigDict(extra="allow")

    artist_name: str
    created_at: datetime | str | None = None
    artist_id: int | None = None
    artist_entity_uid: str | None = None
    artist_slug: str | None = None
    album_count: int | None = None
    track_count: int | None = None
    has_photo: bool | int | None = None


class FollowMutationResponse(OkResponse):
    added: bool


class FollowingStateResponse(BaseModel):
    following: bool


class SavedAlbumResponse(IdentityFieldsMixin):
    model_config = ConfigDict(extra="allow")

    saved_at: datetime | str | None = None
    id: int | None = None
    album_entity_uid: str | None = None
    slug: str | None = None
    artist: str | None = None
    artist_id: int | None = None
    artist_entity_uid: str | None = None
    artist_slug: str | None = None
    name: str | None = None
    year: int | str | None = None
    has_cover: bool | int | None = None
    track_count: int | None = None
    total_duration: float | int | None = None


class SaveAlbumResponse(OkResponse):
    added: bool


class LikedTrackResponse(IdentityFieldsMixin, TrackMediaFieldsMixin):
    model_config = ConfigDict(extra="allow")

    track_id: int | None = None
    track_entity_uid: str | None = None
    liked_at: datetime | str | None = None
    path: str | None = None
    relative_path: str | None = None
    title: str | None = None
    artist: str | None = None
    artist_id: int | None = None
    artist_entity_uid: str | None = None
    artist_slug: str | None = None
    album: str | None = None
    album_id: int | None = None
    album_entity_uid: str | None = None
    album_slug: str | None = None
    duration: float | int | None = None
    bpm: float | None = None
    audio_key: str | None = None
    audio_scale: str | None = None
    energy: float | None = None
    danceability: float | None = None
    valence: float | None = None
    bliss_vector: list[float] | None = None


class LikeMutationResponse(OkResponse):
    added: bool


class UnlikeMutationResponse(OkResponse):
    removed: bool


class PlayHistoryEntryResponse(IdentityFieldsMixin):
    model_config = ConfigDict(extra="allow")

    track_id: int | None = None
    track_entity_uid: str | None = None
    track_path: str | None = None
    relative_path: str | None = None
    title: str | None = None
    artist: str | None = None
    artist_id: int | None = None
    artist_slug: str | None = None
    album: str | None = None
    album_id: int | None = None
    album_slug: str | None = None
    played_at: datetime | str | None = None


class PlayEventRecordedResponse(OkResponse):
    id: int


class PlayStatsArtistResponse(BaseModel):
    artist: str
    plays: int


class PlayStatsResponse(BaseModel):
    total_plays: int
    top_artists: list[PlayStatsArtistResponse] = Field(default_factory=list)


class StatsOverviewTopArtistResponse(BaseModel):
    artist_name: str
    global_artist_uid: str | None = None
    play_count: int
    minutes_listened: float | int
    artist_id: int | None = None
    artist_slug: str | None = None


class StatsOverviewPreviousResponse(BaseModel):
    start: date_type | str
    end: date_type | str
    minutes_listened: float
    play_count: int
    active_days: int
    artist_count: int


class StatsOverviewResponse(BaseModel):
    window: str
    play_count: int
    complete_play_count: int
    skip_count: int
    minutes_listened: float | int
    active_days: int
    skip_rate: float | int
    top_artist: StatsOverviewTopArtistResponse | None = None
    previous: StatsOverviewPreviousResponse | None = None


class TrendPointResponse(BaseModel):
    day: date_type | str
    play_count: int
    complete_play_count: int
    skip_count: int
    minutes_listened: float | int


class StatsTrendsResponse(BaseModel):
    window: str
    points: list[TrendPointResponse] = Field(default_factory=list)


class StatsTrackResponse(IdentityFieldsMixin, TrackMediaFieldsMixin):
    model_config = ConfigDict(extra="allow")

    track_id: int | None = None
    global_track_uid: str | None = None
    track_entity_uid: str | None = None
    track_path: str | None = None
    format: str | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    bit_depth: int | None = None
    duration: float | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    global_artist_uid: str | None = None
    global_album_uid: str | None = None
    artist_id: int | None = None
    artist_slug: str | None = None
    album_id: int | None = None
    album_slug: str | None = None
    bpm: float | None = None
    audio_key: str | None = None
    audio_scale: str | None = None
    energy: float | None = None
    danceability: float | None = None
    valence: float | None = None
    bliss_vector: list[float] | None = None
    play_count: int
    complete_play_count: int
    minutes_listened: float | int
    first_played_at: datetime | str | None = None
    last_played_at: datetime | str | None = None
    is_new: bool = False


class StatsArtistResponse(BaseModel):
    artist_name: str
    global_artist_uid: str | None = None
    artist_id: int | None = None
    artist_slug: str | None = None
    play_count: int
    complete_play_count: int
    minutes_listened: float | int
    first_played_at: datetime | str | None = None
    last_played_at: datetime | str | None = None
    is_new: bool = False


class StatsAlbumResponse(BaseModel):
    artist: str
    global_artist_uid: str | None = None
    artist_id: int | None = None
    artist_slug: str | None = None
    album: str
    global_album_uid: str | None = None
    album_id: int | None = None
    album_slug: str | None = None
    play_count: int
    complete_play_count: int
    minutes_listened: float | int
    first_played_at: datetime | str | None = None
    last_played_at: datetime | str | None = None
    is_new: bool = False


class StatsGenreResponse(BaseModel):
    genre_name: str
    slug: str | None = None
    play_count: int
    complete_play_count: int
    minutes_listened: float | int
    weight: float | None = None
    share: float | None = None
    first_played_at: datetime | str | None = None
    last_played_at: datetime | str | None = None


class TopTracksResponse(BaseModel):
    window: str
    items: list[StatsTrackResponse] = Field(default_factory=list)


class TopArtistsResponse(BaseModel):
    window: str
    items: list[StatsArtistResponse] = Field(default_factory=list)


class TopAlbumsResponse(BaseModel):
    window: str
    items: list[StatsAlbumResponse] = Field(default_factory=list)


class TopGenresResponse(BaseModel):
    window: str
    items: list[StatsGenreResponse] = Field(default_factory=list)


class ReplayMixResponse(BaseModel):
    window: str
    title: str
    subtitle: str
    title_key: str | None = None
    subtitle_key: str | None = None
    track_count: int
    minutes_listened: float | int
    items: list[StatsTrackResponse] = Field(default_factory=list)


class StatsStoryArtistSignalResponse(BaseModel):
    artist_name: str
    artist_id: int | None = None
    artist_slug: str | None = None
    play_count: int
    minutes_listened: float | int
    previous_play_count: int | None = None
    delta_play_count: int | None = None
    first_played_at: datetime | str | None = None
    last_seen_at: datetime | str | None = None


class StatsRhythmResponse(BaseModel):
    peak_hour: int | None = None
    peak_hour_label: str | None = None
    peak_weekday: str | None = None
    peak_hour_play_count: int = 0
    peak_weekday_play_count: int = 0


class StatsAudioProfileResponse(BaseModel):
    energy: float | int | None = None
    danceability: float | int | None = None
    valence: float | int | None = None
    bpm: float | int | None = None


class StatsMonthlySnapshotArtistResponse(BaseModel):
    artist_name: str
    play_count: int
    minutes_listened: float | int


class StatsMonthlySnapshotCoverResponse(BaseModel):
    track_id: int | None = None
    track_entity_uid: str | None = None
    track_path: str | None = None
    title: str
    artist: str
    artist_id: int | None = None
    artist_slug: str | None = None
    album: str
    album_id: int | None = None
    album_slug: str | None = None


class StatsMonthlySnapshotResponse(BaseModel):
    period_kind: str = "month"
    month_key: str
    month_start: date_type | str
    title: str
    subtitle: str
    play_count: int
    minutes_listened: float | int
    active_days: int
    top_artists: list[StatsMonthlySnapshotArtistResponse] = Field(default_factory=list)
    covers: list[StatsMonthlySnapshotCoverResponse] = Field(default_factory=list)


class StatsStoryResponse(BaseModel):
    window: str
    movers: list[StatsStoryArtistSignalResponse] = Field(default_factory=list)
    discoveries: list[StatsStoryArtistSignalResponse] = Field(default_factory=list)
    comebacks: list[StatsStoryArtistSignalResponse] = Field(default_factory=list)
    rhythm: StatsRhythmResponse
    audio_profile: StatsAudioProfileResponse
    audio_profile_previous: StatsAudioProfileResponse | None = None
    monthly_snapshots: list[StatsMonthlySnapshotResponse] = Field(default_factory=list)


class StatsSubjectResponse(BaseModel):
    kind: str = "user"
    user_id: int | None = None
    username: str | None = None
    display_name: str | None = None
    avatar: str | None = None


class StatsAffinityResponse(BaseModel):
    affinity_score: int
    affinity_band: str
    affinity_reasons: list[str] = Field(default_factory=list)


class StatsTodayResponse(BaseModel):
    day: str
    timezone: str
    minutes: float
    plays: int


class StatsTrackRefResponse(BaseModel):
    track_id: int | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_id: int | None = None
    album_slug: str | None = None
    global_album_uid: str | None = None
    artist_id: int | None = None
    artist_slug: str | None = None


class StatsAlbumRefResponse(BaseModel):
    album: str | None = None
    artist: str | None = None
    plays: int | None = None
    album_id: int | None = None
    album_slug: str | None = None
    global_album_uid: str | None = None


class StatsTapePointResponse(BaseModel):
    bucket: str
    minutes: float
    plays: int


class StatsTapeMoodResponse(BaseModel):
    bucket: str
    energy: float | None = None
    valence: float | None = None


class StatsTapePeakResponse(BaseModel):
    kind: str
    bucket: str
    day: str
    value: float
    track: StatsTrackRefResponse | None = None
    artist: str | None = None


class StatsTapeMonthResponse(BaseModel):
    month: str
    minutes: float
    plays: int
    top_artist: str | None = None
    top_album: StatsAlbumRefResponse | None = None


class StatsTapeResponse(BaseModel):
    granularity: str
    start: str
    end: str
    points: list[StatsTapePointResponse] = Field(default_factory=list)
    mood: list[StatsTapeMoodResponse] = Field(default_factory=list)
    peaks: list[StatsTapePeakResponse] = Field(default_factory=list)
    months: list[StatsTapeMonthResponse] = Field(default_factory=list)


class StatsStreakResponse(BaseModel):
    days: int
    start: str | None = None
    end: str | None = None


class StatsNewArtistsResponse(BaseModel):
    count: int
    share: float


class StatsSessionResponse(BaseModel):
    minutes: float
    started_at: str | None = None
    ended_at: str | None = None
    track_count: int


class StatsObsessionResponse(BaseModel):
    day: str
    plays: int
    minutes: float
    track: StatsTrackRefResponse


class StatsHighlightsResponse(BaseModel):
    artist_count: int | None = None
    longest_streak: StatsStreakResponse | None = None
    current_streak: StatsStreakResponse | None = None
    new_artists: StatsNewArtistsResponse | None = None
    longest_session: StatsSessionResponse | None = None
    obsession: StatsObsessionResponse | None = None


class StatsArtistOfPeriodResponse(BaseModel):
    artist_name: str
    listener_count: int | None = None
    listener_top_percent: int | None = None
    artist_id: int | None = None
    artist_slug: str | None = None
    global_artist_uid: str | None = None
    plays: int
    minutes: float
    active_days: int
    first_day_in_period: str | None = None
    first_ever_day: str | None = None
    top_album: StatsAlbumRefResponse | None = None


class StatsHeatmapPeakResponse(BaseModel):
    weekday: int
    hour: int


class StatsHeatmapResponse(BaseModel):
    cells: list[list[float]] = Field(default_factory=list)
    peak: StatsHeatmapPeakResponse | None = None
    # Null when the instance heatmap is hidden (PD43).
    night_share: float | None = 0
    night_hours: list[int] = Field(default_factory=list)
    listener_count: int | None = None
    # "few_listeners" when Crate Pulse has fewer than three listeners (PD43).
    hidden_reason: str | None = None


class StatsYearAlbumResponse(BaseModel):
    album: str
    artist: str | None = None
    album_id: int | None = None
    album_slug: str | None = None
    year: int


class StatsDecadeShareResponse(BaseModel):
    decade: int
    share: float
    top_album: StatsYearAlbumResponse | None = None


class StatsMusicAgeResponse(BaseModel):
    median_year: int
    decades: list[StatsDecadeShareResponse] = Field(default_factory=list)
    oldest_album: StatsYearAlbumResponse | None = None
    newest_album: StatsYearAlbumResponse | None = None
    share_this_year: float | None = None


class StatsGenreTrendResponse(BaseModel):
    genre_name: str
    slug: str | None = None
    share: float
    delta_vs_previous: float | None = None
    faller: bool = False


class StatsTopListenerResponse(BaseModel):
    user_id: int
    username: str | None = None
    display_name: str | None = None
    avatar: str | None = None
    minutes: float
    plays: int
    active_days: int


class StatsSnapshotMetaResponse(BaseModel):
    scope: str | None = None
    subject_key: str | None = None
    version: int | None = None
    # ui_snapshots stores TIMESTAMPTZ; warm and stale rows arrive as datetimes.
    built_at: datetime | str | None = None
    source_seq: int | None = None
    stale_after: datetime | str | None = None
    stale: bool = False
    pending: bool = False
    generation_ms: int | None = None


class StatsRangeArtistResponse(BaseModel):
    artist_name: str
    artist_id: int | None = None
    artist_slug: str | None = None
    minutes: float
    plays: int
    share: float


class StatsRangeAlbumResponse(StatsAlbumRefResponse):
    minutes: float


class StatsRangeTrackResponse(StatsTrackRefResponse):
    track_path: str | None = None
    track_entity_uid: str | None = None
    bpm: float | None = None
    audio_key: str | None = None
    audio_scale: str | None = None
    format: str | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    bit_depth: int | None = None
    duration: float | None = None
    plays: int
    minutes: float


class StatsRangeDiscoveryResponse(BaseModel):
    artist_name: str
    artist_id: int | None = None
    artist_slug: str | None = None
    first_day: str
    minutes: float


class StatsRangeResponse(BaseModel):
    start: str
    end: str
    available: bool = True
    hidden_reason: str | None = None
    top_artists: list[StatsRangeArtistResponse] = Field(default_factory=list)
    top_albums: list[StatsRangeAlbumResponse] = Field(default_factory=list)
    top_tracks: list[StatsRangeTrackResponse] = Field(default_factory=list)
    discoveries: list[StatsRangeDiscoveryResponse] = Field(default_factory=list)


class StatsDashboardResponse(BaseModel):
    window: str
    subject: StatsSubjectResponse | None = None
    overview: StatsOverviewResponse
    trends: StatsTrendsResponse
    top_tracks: TopTracksResponse
    top_artists: TopArtistsResponse
    top_albums: TopAlbumsResponse
    top_genres: TopGenresResponse
    replay: ReplayMixResponse
    story: StatsStoryResponse
    viewer_affinity: StatsAffinityResponse | None = None
    timezone: str | None = None
    provisional: bool | None = None
    computed_until: str | None = None
    metrics_version: str | None = None
    tape: StatsTapeResponse | None = None
    highlights: StatsHighlightsResponse | None = None
    artist_of_period: StatsArtistOfPeriodResponse | None = None
    heatmap: StatsHeatmapResponse | None = None
    music_age: StatsMusicAgeResponse | None = None
    genre_trend: list[StatsGenreTrendResponse] = Field(default_factory=list)
    top_listeners: list[StatsTopListenerResponse] = Field(default_factory=list)
    snapshot: StatsSnapshotMetaResponse | None = None


class HomeArtworkRefResponse(IdentityFieldsMixin):
    model_config = ConfigDict(extra="allow")

    artist: str | None = None
    artist_id: int | None = None
    artist_entity_uid: str | None = None
    artist_slug: str | None = None
    album: str | None = None
    album_id: int | None = None
    album_entity_uid: str | None = None
    album_slug: str | None = None
    artist_name: str | None = None


class HomeTrackResponse(IdentityFieldsMixin, TrackMediaFieldsMixin):
    model_config = ConfigDict(extra="allow")

    track_id: int | None = None
    track_entity_uid: str | None = None
    track_path: str | None = None
    title: str | None = None
    artist: str | None = None
    artist_id: int | None = None
    artist_entity_uid: str | None = None
    artist_slug: str | None = None
    album: str | None = None
    album_id: int | None = None
    album_entity_uid: str | None = None
    album_slug: str | None = None
    duration: float | int | None = None
    format: str | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    bit_depth: int | None = None


class HomeCardResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | int | None = None
    name: str | None = None
    title: str | None = None
    description: str | None = None
    subtitle: str | None = None
    badge: str | None = None
    kind: str | None = None
    track_count: int | None = None
    total_duration: float | int | None = None
    artwork_tracks: list[HomeArtworkRefResponse] = Field(default_factory=list)
    artwork_artists: list[HomeArtworkRefResponse] = Field(default_factory=list)
    tracks: list[HomeTrackResponse] = Field(default_factory=list)
    items: list[dict[str, Any]] = Field(default_factory=list)


class HomeHeroSurfaceResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    mode: Literal["canonical"]
    artists: list[dict[str, Any]] = Field(default_factory=list)


class FacetMapTileResponse(EntityTileResponse):
    """A Home "Your map" tile: a facet the user plays ("heard") or a scene next to
    those ("near"). Only the per-user Home payload carries ``reason``."""

    reason: Literal["heard", "near"] = "heard"


class HomeDiscoveryResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    snapshot: SnapshotMetadataResponse | None = None
    hero: dict[str, Any] | list[dict[str, Any]] | None = None
    hero_surfaces: (
        dict[Literal["desktop", "mobile"], HomeHeroSurfaceResponse] | None
    ) = None
    recently_played: list[dict[str, Any]] = Field(default_factory=list)
    custom_mixes: list[HomeCardResponse] = Field(default_factory=list)
    suggested_albums: list[dict[str, Any]] = Field(default_factory=list)
    upcoming_albums: list[dict[str, Any]] = Field(default_factory=list)
    recommended_tracks: list[HomeTrackResponse] = Field(default_factory=list)
    radio_stations: list[dict[str, Any]] = Field(default_factory=list)
    favorite_artists: list[dict[str, Any]] = Field(default_factory=list)
    essentials: list[HomeCardResponse] = Field(default_factory=list)
    listening_history: list[dict[str, Any]] = Field(default_factory=list)
    facet_map: list[FacetMapTileResponse] = Field(default_factory=list)


class HomeSectionResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    title: str
    subtitle: str | None = None
    items: list[dict[str, Any]] = Field(default_factory=list)


class FeedItemResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: str
    artist: str | None = None
    title: str | None = None
    date: date_type | datetime | str | None = None


class MeUpcomingInsightResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: str
    show_id: int | None = None
    artist: str | None = None
    date: date_type | datetime | str | None = None
    title: str | None = None
    subtitle: str | None = None
    message: str | None = None


class MeUpcomingSummaryResponse(BaseModel):
    followed_artists: int
    show_count: int
    release_count: int
    attending_count: int
    insight_count: int


class MeUpcomingResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    items: list[dict[str, Any]] = Field(default_factory=list)
    insights: list[MeUpcomingInsightResponse] = Field(default_factory=list)
    summary: MeUpcomingSummaryResponse


class FacetSummaryResponse(BaseModel):
    """The signed-in user's listening on a genre, scene or label page."""

    kind: Literal["genre", "scene", "label"]
    slug: str
    window: Literal["90d"]
    plays: int
    heard_artists: int
    total_artists: int
    new_artists: int
    last_played_at: str | None = None
