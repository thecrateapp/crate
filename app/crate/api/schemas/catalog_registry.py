"""Admin API contract of the registry mirror: the featured labels and scenes the
music catalog publishes, with the evidence it gives and how Crate uses them."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

RegistryKind = Literal["label", "scene"]
RegistryState = Literal["published", "candidate"]
RegistryMark = Literal["reviewed", "draft", "fixed", "fixed_unreviewed", "tag_only"]
RegistrySyncStatus = Literal[
    "never", "ok", "unconfigured", "unsupported", "error", "cancelled"
]


class RegistryStatusResponse(BaseModel):
    configured: bool = Field(description="A catalog URL is configured.")
    status: RegistrySyncStatus = Field(
        description="The outcome of the last sync; `never` before the first one."
    )
    catalog_version: str | None = Field(
        description="The catalog version the tabs show (the last good sync)."
    )
    registry_hash: str | None = Field(
        description="The registry fingerprint the catalog published at that sync."
    )
    attempted_version: str | None = Field(
        description="The version the last sync looked at, when it did not end `ok`."
    )
    synced_at: datetime | None
    error_code: str | None = Field(
        description="`timeout`, `connection`, `http_status`, `too_large` or "
        "`bad_response` after a failed sync."
    )
    counts: dict[str, int] | None = Field(
        description="Labels and scenes in the mirror at the last good sync."
    )
    supports_candidates: bool = Field(
        description="The catalog publishes a registry fingerprint, so it can "
        "also publish candidates."
    )
    syncing: bool = Field(description="A sync task is queued or running.")


class RegistryUsage(BaseModel):
    catalog_active: int = Field(description="Artists whose catalog row is active.")
    catalog_inactive: int = Field(
        description="Artists whose catalog row is below the policy's minimum."
    )
    curated: dict[str, int] = Field(
        description="Artists with an approved facet, by provenance."
    )
    hybrid_tag: int = Field(description="Artists reaching the value by a Hybrid Tag.")


class RegistryEntry(BaseModel):
    kind: RegistryKind
    entry_key: str
    catalog_version: str
    state: RegistryState
    slug: str | None
    name: str
    mark: RegistryMark | None = Field(
        description="Scenes only: `reviewed` (has years), `fixed` (one of the nine "
        "names published without review) or `tag_only`."
    )
    record: dict[str, Any] = Field(description="The entry in the registry's shape.")
    evidence: dict[str, Any] = Field(
        description="What the catalog counts for it: albums by role, relations by "
        "confidence and the artists with most albums."
    )
    synced_at: datetime
    crate_usage: RegistryUsage | None = Field(
        description="How Crate uses the value; null for an entry without a slug."
    )


class RegistryEntryPage(BaseModel):
    items: list[RegistryEntry]
    total: int
    catalog_version: str | None = Field(
        description="The version the page was read from; null before the first sync."
    )


class RegistryHybridTag(BaseModel):
    slug: str
    name: str


class RegistryEntryDetail(RegistryEntry):
    hybrid_tags: list[RegistryHybridTag] = Field(
        description="Raw tags classified as Hybrid that carry this value."
    )
    facets_href: str | None = Field(
        description="Where the value's rows are in the Genres Facets tab."
    )


__all__ = [
    "RegistryEntry",
    "RegistryEntryDetail",
    "RegistryEntryPage",
    "RegistryHybridTag",
    "RegistryKind",
    "RegistryMark",
    "RegistryState",
    "RegistryStatusResponse",
    "RegistrySyncStatus",
    "RegistryUsage",
]
