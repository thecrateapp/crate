"""Schema models for setup, scanner, matcher, duplicates, and batch endpoints."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from crate.api.schemas.analytics import (
    ActivityLiveResponse,
    ActivityRecentResponse,
    AnalyticsOverviewResponse,
    StatsResponse,
)
from crate.api.schemas.common import (
    IdentityFieldsMixin,
    SnapshotMetadataResponse,
    TaskEnqueueResponse,
)
from crate.api.schemas.management import AnalysisStatusResponse


class ScanRequest(BaseModel):
    only: str | None = None


class ScanStartResponse(TaskEnqueueResponse):
    status: str = "queued"
    only: str | None = None


class ScannerStatusResponse(BaseModel):
    scanning: bool
    last_scan: datetime | str | None = None
    issue_count: int
    progress: Any = None
    pending_imports: int = 0
    running_tasks: int = 0


class AdminOpsRuntimeResponse(BaseModel):
    active_users_5m: int = 0
    streams_3m: int = 0


class AdminDomainEventPreviewResponse(BaseModel):
    id: str
    event_type: str = ""
    scope: str = ""
    subject_key: str = ""


class AdminDomainEventRuntimeResponse(BaseModel):
    redis_connected: bool = False
    stream_key: str = ""
    consumer_group: str = ""
    latest_sequence: int = 0
    stream_length: int = 0
    pending: int = 0
    consumers: int = 0
    lag: int = 0
    last_delivered_id: str | None = None
    recent_events: list[AdminDomainEventPreviewResponse] = Field(default_factory=list)


class AdminCacheInvalidationRuntimeResponse(BaseModel):
    redis_connected: bool = False
    events_key: str = ""
    latest_event_id: int = 0
    retained_events: int = 0


class AdminSseSurfaceResponse(BaseModel):
    name: str
    endpoint: str | None = None
    channel: str
    mode: str
    description: str | None = None


class AdminEventingRuntimeResponse(BaseModel):
    redis_connected: bool = False
    domain_events: AdminDomainEventRuntimeResponse = Field(
        default_factory=AdminDomainEventRuntimeResponse
    )
    cache_invalidation: AdminCacheInvalidationRuntimeResponse = Field(
        default_factory=AdminCacheInvalidationRuntimeResponse
    )
    sse_surfaces: list[AdminSseSurfaceResponse] = Field(default_factory=list)


class AdminOpsOverviewSilence(BaseModel):
    until: datetime | str | None = None
    by: str | None = None


class AdminOpsOverviewProblem(BaseModel):
    key: str
    subsystem: str
    severity: str
    title: str
    detail: str = ""
    href: str | None = None
    since: datetime | str | None = None
    silenced: AdminOpsOverviewSilence | None = None
    escalated: bool = False


class AdminOpsOverviewSubsystem(BaseModel):
    id: str
    label: str
    state: str
    silenced: bool = False
    figure: str | None = None
    href: str | None = None
    reason: str | None = None


class AdminOpsOverviewScope(BaseModel):
    checked: int = 0
    no_signal: int = 0


class AdminOpsOverviewPulse(BaseModel):
    listeners_now: int | None = None
    streams_now: int | None = None
    plays_24h: int | None = None
    plays_typical: int | None = None
    imports_24h: int | None = None
    evaluated_at: datetime | str | None = None


class AdminOpsOverviewResponse(BaseModel):
    evaluated_at: datetime | str | None = None
    verdict: str
    scope: AdminOpsOverviewScope = Field(default_factory=AdminOpsOverviewScope)
    subsystems: list[AdminOpsOverviewSubsystem] = Field(default_factory=list)
    problems: list[AdminOpsOverviewProblem] = Field(default_factory=list)
    pulse: AdminOpsOverviewPulse | None = None


class AdminOpsSnapshotResponse(BaseModel):
    snapshot: SnapshotMetadataResponse
    status: ScannerStatusResponse
    stats: StatsResponse
    analytics: AnalyticsOverviewResponse
    live: ActivityLiveResponse
    recent: ActivityRecentResponse
    analysis: AnalysisStatusResponse
    health_counts: dict[str, int] = Field(default_factory=dict)
    upcoming_shows: list[dict[str, Any]] = Field(default_factory=list)
    runtime: AdminOpsRuntimeResponse = Field(default_factory=AdminOpsRuntimeResponse)
    eventing: AdminEventingRuntimeResponse = Field(
        default_factory=AdminEventingRuntimeResponse
    )
    overview: AdminOpsOverviewResponse | None = None


class WorkerLogEntryResponse(BaseModel):
    id: int
    worker_id: str
    task_id: str | None = None
    level: str
    category: str
    message: str
    metadata: dict[str, Any] | None = None
    created_at: datetime | str | None = None


class WorkerLogWorkerResponse(BaseModel):
    worker_id: str
    last_seen: datetime | str | None = None
    log_count: int = 0


class AdminLogsSnapshotResponse(BaseModel):
    snapshot: SnapshotMetadataResponse
    logs: list[WorkerLogEntryResponse] = Field(default_factory=list)
    workers: list[WorkerLogWorkerResponse] = Field(default_factory=list)


class AdminGovernorGaugeResponse(BaseModel):
    id: str
    label: str
    value: int | float | None = None
    unit: str = ""
    limit: int | float
    scale: int | float
    over: bool = False


class AdminGovernorSnapshotResponse(BaseModel):
    available: bool = False
    stale: bool = False
    sampled_at: datetime | str | None = None
    sampled_by: str | None = None
    enabled: bool | None = None
    allowed: bool | None = None
    reason: str = ""
    defer_seconds: int = 0
    snapshot: dict[str, Any] | None = None
    limits: dict[str, int | float] = Field(default_factory=dict)
    gauges: list[AdminGovernorGaugeResponse] = Field(default_factory=list)
    window: dict[str, Any] | None = None


class ScanIssueResponse(BaseModel):
    model_config = ConfigDict(extra="allow")


class FixRequest(BaseModel):
    dry_run: bool = True


class FixIssuesResponse(BaseModel):
    dry_run: bool
    threshold: int
    auto_fixable: int
    needs_review: int
    task_id: str | None = None


class MatchApplyRequest(IdentityFieldsMixin):
    album_id: int | None = None
    album_entity_uid: str | None = None
    release: dict[str, Any]


class MatchCandidateTrackResponse(BaseModel):
    disc: int | None = None
    number: str | int | None = None
    title: str | None = None
    length_sec: int | None = None
    mbid: str | None = None


class MatchCandidateResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    mbid: str | None = None
    title: str | None = None
    artist: str | None = None
    date: str | None = None
    country: str | None = None
    track_count: int | None = None
    release_group_id: str | None = None
    tracks: list[MatchCandidateTrackResponse] = Field(default_factory=list)
    match_score: int | float | None = None
    tag_preview: dict[str, Any] | None = None


class DuplicateTrackInfoResponse(BaseModel):
    filename: str
    format: str
    size_mb: float | int
    bitrate: int | None = None
    length_sec: int
    title: str
    tracknumber: str


class DuplicateAlbumCompareResponse(BaseModel):
    path: str
    name: str
    artist: str
    track_count: int
    total_size_mb: float | int
    formats: list[str]
    has_cover: bool
    tracks: list[DuplicateTrackInfoResponse]


class ResolveRequest(BaseModel):
    keep: str
    remove: list[str]


class BatchAlbumItem(BaseModel):
    artist: str
    album: str


class BatchRetagRequest(BaseModel):
    albums: list[BatchAlbumItem]


class BatchCoverItem(BaseModel):
    mbid: str | None = None
    path: str


class BatchFetchCoversRequest(BaseModel):
    albums: list[BatchCoverItem]


class BatchTaskEnqueueResponse(BaseModel):
    status: str
    task_id: str
    count: int


class ProblemSilenceRequest(BaseModel):
    duration: Literal["24h", "7d", "until_change"]
