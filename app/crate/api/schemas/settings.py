"""Schema models for settings and administrative configuration endpoints."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, RootModel, StrictInt, model_validator

from crate.api.schemas.common import OkResponse
from crate.smart_mix.stems import MAX_STEM_QUOTA_GIB


class WorkerSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_workers: StrictInt = Field(ge=1, le=64)
    expected_revision: StrictInt | None = Field(default=None, ge=0)


class CacheClearRequest(BaseModel):
    type: str


class ScheduleIntervalsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schedules: dict[str, StrictInt]
    expected_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="before")
    @classmethod
    def accept_legacy_intervals(cls, value):
        if isinstance(value, dict) and not (
            {"schedules", "expected_revision"} & value.keys()
        ):
            return {"schedules": value}
        return value


class EnrichmentUpdateRequest(RootModel[dict[str, bool]]):
    pass


class LibrarySettingsUpdateRequest(BaseModel):
    audio_extensions: list[str] | None = None


class ProcessingSettingsUpdateRequest(BaseModel):
    mb_auto_apply_threshold: int | None = None
    enrichment_min_age_hours: int | None = None
    max_track_popularity: int | None = None


class PathsSettingsUpdateRequest(BaseModel):
    llm_refinement_enabled: bool | None = None


class SmartMixSettingsUpdateRequest(BaseModel):
    """Only the keys sent change. ``stem_max_tracks_per_user: null`` turns that limit
    off; the per-playlist limit is always on."""

    model_config = ConfigDict(extra="forbid")

    ai_enabled: bool | None = None
    ai_send_genre: bool | None = None
    stem_uploads_enabled: bool | None = None
    stem_max_tracks_per_playlist: int | None = Field(default=None, ge=1)
    stem_max_tracks_per_user: int | None = Field(default=None, ge=1)
    stem_quota_gib: int | None = Field(default=None, ge=0, le=MAX_STEM_QUOTA_GIB)

    @model_validator(mode="after")
    def _per_playlist_limit_stays_on(self) -> "SmartMixSettingsUpdateRequest":
        if (
            "stem_max_tracks_per_playlist" in self.model_fields_set
            and self.stem_max_tracks_per_playlist is None
        ):
            raise ValueError("stem_max_tracks_per_playlist cannot be turned off")
        if "stem_quota_gib" in self.model_fields_set and self.stem_quota_gib is None:
            raise ValueError("stem_quota_gib is a size; 0 keeps no stem files")
        return self


class SoulseekSettingsUpdateRequest(BaseModel):
    url: str | None = None
    quality: str | None = None
    min_bitrate: int | None = None
    username: str | None = None
    shares_music: bool | None = None
    discography_search_interval: int | None = Field(default=None, ge=5, le=120)
    discography_max_albums: int | None = Field(default=None, ge=1, le=200)


class WorkerSettingsResponse(BaseModel):
    max_workers: int
    configured_revision: int | None = None
    effective_revision: int | None = None
    slot_semantics: str | None = None


class LibrarySettingsResponse(BaseModel):
    path: str
    storage_layout: str
    audio_extensions: list[str]


class ProcessingSettingsResponse(BaseModel):
    mb_auto_apply_threshold: int
    enrichment_min_age_hours: int
    max_track_popularity: int


class PathsSettingsResponse(BaseModel):
    llm_refinement_enabled: bool
    llm_refinement_cache_ttl_hours: int


class SmartMixSettingsResponse(BaseModel):
    # AI Assisted Mixing (SM3-D10): off by default; the genre slug goes to the
    # model only while ai_send_genre is on (SM3-D6).
    ai_enabled: bool
    ai_send_genre: bool
    # Smart Mix Stems (STEM-D8): Crate Decks users with smart_mix.stems.contribute
    # may upload stem analyses while this is on (the default).
    stem_uploads_enabled: bool
    # Smart Mix playlists (STEM-D2): distinct local tracks the server separates per
    # Smart Mix playlist (300 by default) and across a user's Smart Mix playlists
    # (null: no limit, the default).
    stem_max_tracks_per_playlist: int
    stem_max_tracks_per_user: int | None
    # Stem files kept for Crate Decks (STEM-D6): their total size in GiB, 50 by
    # default; 0 keeps none.
    stem_quota_gib: int


class ShowsActiveCityResponse(BaseModel):
    city: str
    country: str = ""


class ShowsSettingsResponse(BaseModel):
    active_cities: list[ShowsActiveCityResponse]
    upcoming_shows: int


class SoulseekSettingsResponse(BaseModel):
    url: str
    quality: str
    min_bitrate: int
    username: str
    shares_music: bool
    discography_search_interval: int
    discography_max_albums: int


class AboutInfoResponse(BaseModel):
    version: str
    git_commit: str
    python: str
    uptime_seconds: int
    artists: int
    albums: int
    tracks: int
    total_size_gb: float | int


class SettingsResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    schedules: dict[str, int]
    worker: WorkerSettingsResponse
    enrichment: dict[str, bool]
    cache_stats: Any
    db_stats: Any
    library: LibrarySettingsResponse
    processing: ProcessingSettingsResponse
    paths: PathsSettingsResponse
    smart_mix: SmartMixSettingsResponse
    shows: ShowsSettingsResponse
    soulseek: SoulseekSettingsResponse
    about: AboutInfoResponse


class CacheClearResponse(OkResponse):
    type: str


class ScheduleUpdateResponse(OkResponse):
    pass


class SettingsUpdateResponse(OkResponse):
    pass


class RuntimeSettingsUpdateResponse(OkResponse):
    configured_revision: int | str | None = None
    effective_revision: int | None = None


class RemoteScrobblingPreferenceResponse(BaseModel):
    remote_scrobbling_enabled: bool = False


class RemoteScrobblingPreferenceUpdate(BaseModel):
    remote_scrobbling_enabled: bool
