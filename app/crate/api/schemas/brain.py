"""Admin API contract of the Crate Brain integration (the crate-brain catalog):
status, connection and connection test. The artist facets section has its own
contract in `catalog_facets.py`."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

BrainSource = Literal["environment", "setting"]
BrainCapabilityState = Literal["active", "not_configured", "not_integrated"]


class BrainCoverage(BaseModel):
    """What the catalog counts. A count the catalog does not send is null
    (catalogs published before albums and tracks do not count them)."""

    artists: int | None
    with_genres: int | None = Field(description="Artists with at least one genre.")
    albums: int | None
    tracks: int | None


class BrainCapability(BaseModel):
    key: str = Field(description="Stable key, such as `artist_facets`.")
    label: str
    state: BrainCapabilityState = Field(
        description="`active`: Crate uses it. `not_configured`: Crate can use "
        "it once a catalog URL is set. `not_integrated`: the catalog has it but "
        "Crate does not read it yet."
    )
    detail: str


class BrainStatusResponse(BaseModel):
    configured: bool = Field(description="A catalog URL is configured.")
    reachable: bool = Field(
        description="The catalog answered its health check just now. Always "
        "false when no URL is configured: the catalog is not asked then."
    )
    catalog_version: str | None = Field(
        description="The version the catalog serves, when it answered."
    )
    coverage: BrainCoverage | None = Field(
        description="What the catalog counts, when it answered with counts."
    )
    source: BrainSource | None = Field(
        description="Where the URL comes from; the environment wins over the "
        "setting. Null when none is configured."
    )
    capabilities: list[BrainCapability]


class BrainConnectionResponse(BaseModel):
    url: str | None = Field(
        description="The catalog URL, without any user name, password, query or "
        "fragment. The access token is never returned."
    )
    timeout_seconds: float = Field(description="The request timeout in effect.")
    source: BrainSource | None = Field(description="Where the URL comes from.")
    timeout_source: BrainSource | None = Field(
        description="Where the timeout comes from; null means the 15 s default."
    )
    editable: bool = Field(
        description="False when CRATE_BRAIN_URL is set: the environment wins "
        "and the setting cannot be changed from here."
    )


class BrainConnectionUpdateRequest(BaseModel):
    """Only the given fields change; null or an empty URL clears the setting."""

    model_config = ConfigDict(extra="forbid")

    url: str | None = Field(
        default=None,
        description="http or https, with a host; no user name, password, query "
        "or fragment; at most 2048 characters. Stored without a trailing slash.",
    )
    timeout_seconds: float | None = Field(
        default=None, description="Between 1 and 60 seconds."
    )


class BrainConnectionTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str | None = Field(
        default=None,
        description="The URL to test, validated like a save; the configured one "
        "when omitted. Testing saves nothing.",
    )


class BrainConnectionTestResponse(BaseModel):
    reachable: bool
    catalog_version: str | None
    coverage: BrainCoverage | None
    error_code: (
        Literal["timeout", "connection", "http_status", "too_large", "bad_response"]
        | None
    ) = Field(
        description="Why the catalog could not be used; redirects are not "
        "followed and count as `http_status`. The answer itself is never shown."
    )
    latency_ms: int = Field(description="How long the health check took.")
