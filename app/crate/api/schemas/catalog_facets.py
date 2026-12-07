"""Admin API contract for the facets learned from the music catalog service."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from crate.api.schemas.artist_facets import ArtistFacetDimension

CatalogFacetConfidence = Literal["low", "medium", "high"]
CatalogFacetTrigger = Literal["sweep", "refresh", "enrichment"]
CatalogFacetPolicyMode = Literal["auto", "review"]
CatalogFacetReviewStatus = Literal["mismatch", "not_found", "pending", "error"]
CatalogFacetChangeAction = Literal["add", "update", "remove"]


class CatalogFacetsStatusResponse(BaseModel):
    """The artist facets' own status. Whether the catalog is configured and
    reachable, and its version, are in `GET /api/admin/brain/status`."""

    last_refresh: datetime | None = Field(
        description="When the latest daily refresh task finished, whatever its "
        "outcome; null when none has finished."
    )
    counts: dict[str, dict[str, int]] = Field(
        description="Stored catalog facets by dimension and confidence. Inactive "
        "rows (below the policy's minimum confidence) are counted too."
    )
    pending: int = Field(description="Artists whose lookup is waiting for a retry.")
    mismatches: int = Field(description="Artists the catalog found under another name.")
    not_found: int = Field(description="Artists the catalog does not know.")
    errors: int = Field(description="Artists whose lookup failed.")


class CatalogFacetPolicyResponse(BaseModel):
    min_confidence: dict[ArtistFacetDimension, CatalogFacetConfidence] = Field(
        description="Per dimension, the lowest confidence shown (active)."
    )
    modes: dict[CatalogFacetTrigger, CatalogFacetPolicyMode] = Field(
        description="Per trigger, whether changes are applied at once (auto) or "
        "left as a previewed batch (review). Only `refresh` and `enrichment` "
        "are read; `sweep` is kept for compatibility but unused: a manual "
        "sweep's mode is the one it is queued with (preview or apply)."
    )


class CatalogFacetPolicyUpdateRequest(BaseModel):
    """A partial policy: only the given dimensions and triggers change."""

    model_config = ConfigDict(extra="forbid")

    min_confidence: dict[ArtistFacetDimension, CatalogFacetConfidence] | None = None
    modes: dict[CatalogFacetTrigger, CatalogFacetPolicyMode] | None = None


class CatalogFacetPolicyChange(BaseModel):
    batch_id: int = Field(description="The policy batch that records the change.")
    turned_active: int
    turned_inactive: int


class CatalogFacetPolicyUpdateResponse(CatalogFacetPolicyResponse):
    change: CatalogFacetPolicyChange | None = Field(
        description="Present when the policy changed: the stored facets were "
        "reevaluated and one policy batch recorded. Null when nothing changed "
        "(the facets are still reevaluated, which repairs an earlier failed "
        "change). Policy batches cannot be undone; set the policy back instead."
    )


class CatalogFacetSweepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["preview", "apply"] = Field(
        description="preview leaves a batch for review; apply applies it. A full "
        "sweep against a catalog older than the last one applied always stops at "
        "review, and the task ends as `held` while such a batch awaits review."
    )


class CatalogFacetBatch(BaseModel):
    id: int
    kind: Literal["sweep", "refresh", "enrichment", "policy"]
    mode: CatalogFacetPolicyMode
    status: Literal["previewed", "applied", "undone", "failed"] = Field(
        description="`failed` with summary `reason: superseded` is a preview a "
        "newer sweep replaced (`superseded_by`, null when that sweep recorded "
        "no batch): its changes moved to the newer plan and it cannot be "
        "applied."
    )
    catalog_version: str
    created_at: datetime
    applied_at: datetime | None = None
    undone_at: datetime | None = None
    counts: dict[str, dict[str, int]] = Field(
        description="Recorded changes by dimension and action (add, update, "
        "remove). Empty for a policy batch."
    )
    summary: dict[str, Any] = Field(
        description="What applying (and undoing, under `undo`) did; empty while "
        "the batch is previewed; `reason` and `superseded_by` on a superseded "
        "preview."
    )


class CatalogFacetBatchPage(BaseModel):
    items: list[CatalogFacetBatch]
    limit: int
    offset: int
    has_more: bool


class CatalogFacetChange(BaseModel):
    artist_id: int
    artist_name: str | None = Field(description="Null when the artist was deleted.")
    dimension: ArtistFacetDimension
    slug: str
    action: CatalogFacetChangeAction
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class CatalogFacetChangePage(BaseModel):
    items: list[CatalogFacetChange]
    limit: int
    offset: int
    has_more: bool


class CatalogFacetBatchDetail(BaseModel):
    batch: CatalogFacetBatch
    changes: CatalogFacetChangePage


class CatalogFacetApplyResponse(BaseModel):
    total: int = Field(description="Changes written.")
    by_dimension: dict[str, dict[str, int]]
    active: int
    inactive: int
    skipped: int = Field(description="Dropped: the artist was deleted.")
    rejected: int = Field(description="Dropped: a person rejected the value since.")
    curated: int = Field(description="Dropped: a person approved the value since.")
    stale: int = Field(description="Dropped: another batch wrote the row since.")
    dropped_count: int = Field(
        description="All dropped changes. They are removed from the batch; its "
        "summary lists the first 50 with their reason."
    )


class CatalogFacetUndoResponse(BaseModel):
    deleted: int
    restored: int
    skipped: int = Field(description="superseded + rejected + missing_artist.")
    superseded: int = Field(description="Left alone: a later batch rewrote the row.")
    rejected: int = Field(description="Not put back: a person rejected the value.")
    missing_artist: int = Field(description="Not put back: the artist was deleted.")


class CatalogFacetReviewItem(BaseModel):
    artist_id: int
    name: str
    mbid: str | None
    status: CatalogFacetReviewStatus
    name_match: bool | None
    catalog_version: str | None
    error_code: str | None
    checked_at: datetime


class CatalogFacetReviewPage(BaseModel):
    items: list[CatalogFacetReviewItem]
    limit: int
    offset: int
    has_more: bool


class CatalogFacetRejectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artist_id: int = Field(ge=1)
    dimension: ArtistFacetDimension
    slug: str = Field(min_length=1, max_length=200)


class CatalogFacetRejectionClearResponse(BaseModel):
    cleared: bool


class CatalogFacetSuppressionRequest(BaseModel):
    """Hide a catalog value in Crate: for every artist, or below a confidence."""

    model_config = ConfigDict(extra="forbid")

    dimension: ArtistFacetDimension
    slug: str = Field(min_length=1, max_length=200, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    mode: Literal["hidden", "min_confidence"]
    min_confidence: Literal["medium", "high"] | None = None
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _mode_matches_minimum(self) -> CatalogFacetSuppressionRequest:
        if (self.mode == "hidden") != (self.min_confidence is None):
            raise ValueError("min_confidence goes with the min_confidence mode only")
        return self


class CatalogFacetSuppression(BaseModel):
    dimension: ArtistFacetDimension
    slug: str
    mode: Literal["hidden", "min_confidence"]
    min_confidence: Literal["medium", "high"] | None = None
    reason: str
    created_by: int | None = None
    created_at: datetime
    # Artists that carry the value from the catalog, whatever its confidence.
    affected_artists: int


class CatalogFacetSuppressionPage(BaseModel):
    items: list[CatalogFacetSuppression]


class CatalogFacetSuppressionChange(BaseModel):
    """The policy batch a suppression change recorded, and what it turned."""

    batch_id: int
    turned_active: int
    turned_inactive: int


__all__ = [
    "CatalogFacetApplyResponse",
    "CatalogFacetBatch",
    "CatalogFacetBatchDetail",
    "CatalogFacetBatchPage",
    "CatalogFacetChange",
    "CatalogFacetChangePage",
    "CatalogFacetConfidence",
    "CatalogFacetPolicyChange",
    "CatalogFacetPolicyMode",
    "CatalogFacetPolicyResponse",
    "CatalogFacetPolicyUpdateRequest",
    "CatalogFacetPolicyUpdateResponse",
    "CatalogFacetRejectionClearResponse",
    "CatalogFacetRejectionRequest",
    "CatalogFacetReviewItem",
    "CatalogFacetReviewPage",
    "CatalogFacetReviewStatus",
    "CatalogFacetSuppression",
    "CatalogFacetSuppressionChange",
    "CatalogFacetSuppressionPage",
    "CatalogFacetSuppressionRequest",
    "CatalogFacetSweepRequest",
    "CatalogFacetTrigger",
    "CatalogFacetsStatusResponse",
]
