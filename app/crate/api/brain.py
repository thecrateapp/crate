"""Admin API of the Crate Brain integration (the crate-brain music catalog).

Integration-level routes: the status (reachability, version, coverage and what
Crate uses of the catalog), and the connection settings with their test. The
artist facets section lives under `/api/admin/brain/artist-facets`
(`catalog_facets.py`).

Request-time catalog calls (rulings P7 and P12) are only `GET /v1/health`,
never raising: the status probe, and the explicit "Test connection" admin
action. Each uses the configured timeout capped at `PROBE_TIMEOUT_SECONDS`,
per phase and as a total deadline checked when headers arrive and after each
chunk (a dripping body overruns it by at most one read; dripped headers are
bounded only per read), and reads at most 64 KiB (`BrainClient.health_info`). See `crate.catalog_brain.connection` for the
URL validation and the SSRF bounds.
"""

from __future__ import annotations

import logging
import time
from typing import NamedTuple

from fastapi import APIRouter, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from crate.api.openapi_responses import (
    AUTH_ERROR_RESPONSES,
    OpenApiResponses,
    error_response,
    merge_responses,
)
from crate.api.permissions import require_permission
from crate.api.schemas.brain import (
    BrainConnectionResponse,
    BrainConnectionTestRequest,
    BrainConnectionTestResponse,
    BrainConnectionUpdateRequest,
    BrainStatusResponse,
)
from crate.catalog_brain.client import (
    BrainClient,
    BrainError,
    CatalogHealth,
    ConnectionConfig,
    brain_client,
    configured_token,
    current_connection,
)
from crate.catalog_brain.connection import (
    InvalidConnection,
    masked_url,
    same_url,
    save_connection,
    validate_timeout,
    validate_url,
)
from crate.db.audit import log_audit

log = logging.getLogger(__name__)

# The status page and the test must not wait for a slow catalog.
PROBE_TIMEOUT_SECONDS = 3.0

_METADATA = "library.metadata.write"
_SETTINGS = "settings.manage"


class _Capability(NamedTuple):
    key: str
    label: str
    integrated: bool
    detail: str


# What Crate uses of the catalog. Integrating another part is one entry here
# (and a section in the admin page's registry).
CAPABILITIES: tuple[_Capability, ...] = (
    _Capability(
        "artist_facets",
        "Artist facets",
        True,
        "Origin, scene, label and era of library artists, swept from the "
        "catalog and reviewed in batches.",
    ),
    _Capability(
        "albums",
        "Albums",
        False,
        "Album profiles (release groups, labels, years). Crate does not read them yet.",
    ),
    _Capability(
        "tracks",
        "Tracks",
        False,
        "Track profiles. Crate does not read them yet.",
    ),
    _Capability(
        "sonic_peers",
        "Sonic peers",
        False,
        "Artists that sound alike, from audio analysis. Crate does not read them yet.",
    ),
)


class _NoEchoRoute(APIRoute):
    """A rejected body gets a fixed message: FastAPI's default 422 repeats the
    input, which may be a URL with credentials or a token sent by mistake."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def validated(request):
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(
                    status_code=422, detail="Invalid catalog connection settings"
                ) from None

        return validated


router = APIRouter(
    prefix="/api/admin/brain", tags=["enrichment"], route_class=_NoEchoRoute
)

_INVALID: OpenApiResponses = {
    422: error_response("The URL or the timeout is not valid.")
}
_ENVIRONMENT: OpenApiResponses = {
    409: error_response("The value comes from the environment and wins over a save.")
}
_NOT_CONFIGURED: OpenApiResponses = {
    409: error_response("No URL was given and none is configured.")
}


# --- status ------------------------------------------------------------------


def _coverage(health: CatalogHealth | None) -> dict | None:
    if health is None or health.coverage is None:
        return None
    return health.coverage._asdict()


def _catalog_health() -> tuple[bool, bool, CatalogHealth | None]:
    """(configured, reachable, health). Never raises; no call without a URL.

    A URL the client refuses (a malformed setting) counts as configured but
    unreachable."""
    try:
        client = brain_client(timeout=PROBE_TIMEOUT_SECONDS)
        if client is None:
            return False, False, None
        with client:
            return True, True, client.health_info()
    except Exception as error:  # noqa: BLE001 - a status page reports, never fails
        log.info("Catalog health check failed (%s)", type(error).__name__)
        return True, False, None


def _capabilities(configured: bool) -> list[dict]:
    return [
        {
            "key": item.key,
            "label": item.label,
            "state": (
                "not_integrated"
                if not item.integrated
                else "active"
                if configured
                else "not_configured"
            ),
            "detail": item.detail,
        }
        for item in CAPABILITIES
    ]


@router.get(
    "/status",
    response_model=BrainStatusResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Get the Crate Brain catalog status",
)
def crate_brain_status(request: Request):
    require_permission(request, _METADATA)
    configured, reachable, health = _catalog_health()
    try:
        source = current_connection().url_source
    except Exception as error:  # noqa: BLE001 - a status page reports, never fails
        log.info("Catalog source unknown (%s)", type(error).__name__)
        source = None
    return {
        "configured": configured,
        "reachable": reachable,
        "catalog_version": health.catalog_version if health else None,
        "coverage": _coverage(health),
        "source": source,
        "capabilities": _capabilities(configured),
    }


# --- connection --------------------------------------------------------------


def _connection_body(connection: ConnectionConfig) -> dict:
    return {
        "url": masked_url(connection.url),
        "timeout_seconds": connection.timeout_seconds,
        "source": connection.url_source,
        "timeout_source": connection.timeout_source,
        "editable": connection.url_source != "environment",
    }


@router.get(
    "/connection",
    response_model=BrainConnectionResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Read the Crate Brain connection without its token",
)
def get_crate_brain_connection(request: Request):
    require_permission(request, _SETTINGS)
    return _connection_body(current_connection())


@router.put(
    "/connection",
    response_model=BrainConnectionResponse,
    responses=merge_responses(AUTH_ERROR_RESPONSES, _INVALID, _ENVIRONMENT),
    summary="Save the Crate Brain URL and timeout settings",
)
def update_crate_brain_connection(request: Request, body: BrainConnectionUpdateRequest):
    actor = require_permission(request, _SETTINGS)
    current = current_connection()
    given = body.model_fields_set
    if current.url_source == "environment":
        raise HTTPException(
            status_code=409,
            detail="The catalog URL comes from the CRATE_BRAIN_URL environment "
            "variable, which wins over this setting: change it there.",
        )
    if "timeout_seconds" in given and current.timeout_source == "environment":
        raise HTTPException(
            status_code=409,
            detail="The timeout comes from the CRATE_BRAIN_TIMEOUT_SECONDS "
            "environment variable, which wins over this setting: change it there.",
        )
    changes: dict = {}
    try:
        if "url" in given:
            typed = (body.url or "").strip()
            changes["url"] = validate_url(typed) if typed else None
        if "timeout_seconds" in given:
            changes["timeout"] = (
                None
                if body.timeout_seconds is None
                else validate_timeout(body.timeout_seconds)
            )
    except InvalidConnection as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    if changes:
        save_connection(**changes)
        log_audit(
            "catalog_brain_connection_updated",
            "setting",
            "catalog_brain",
            details={
                key: {"before": before, "after": changes[key]}
                for key, before in (
                    ("url", masked_url(current.url)),
                    (
                        "timeout",
                        current.timeout_seconds
                        if current.timeout_source == "setting"
                        else None,
                    ),
                )
                if key in changes
            },
            user_id=actor.get("id"),
        )
    return _connection_body(current_connection())


def _probe(url: str, *, timeout: float, token: str | None) -> dict:
    """One bounded `GET /v1/health`; never raises, never shows the answer."""
    started = time.monotonic()
    health: CatalogHealth | None = None
    error_code: str | None = None
    try:
        with BrainClient(url, timeout=timeout, token=token) as client:
            health = client.health_info()
    except BrainError as error:
        error_code = error.code
    except Exception as error:  # noqa: BLE001 - a test reports, never fails
        log.info("Catalog connection test failed (%s)", type(error).__name__)
        error_code = "connection"
    return {
        "reachable": health is not None,
        "catalog_version": health.catalog_version if health else None,
        "coverage": _coverage(health),
        "error_code": error_code,
        "latency_ms": max(0, round((time.monotonic() - started) * 1000)),
    }


@router.post(
    "/connection/test",
    response_model=BrainConnectionTestResponse,
    responses=merge_responses(AUTH_ERROR_RESPONSES, _INVALID, _NOT_CONFIGURED),
    summary="Test a Crate Brain URL with one health check",
)
def check_crate_brain_connection(
    request: Request, body: BrainConnectionTestRequest | None = None
):
    require_permission(request, _SETTINGS)
    current = current_connection()
    typed = ((body.url if body else None) or "").strip()
    if typed:
        try:
            url = validate_url(typed)
        except InvalidConnection as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        # The token only goes to the configured catalog, never to another URL.
        token = configured_token() if same_url(url, current.url) else None
    elif current.url:
        url, token = current.url, configured_token()
    else:
        raise HTTPException(status_code=409, detail="No catalog is configured")
    timeout = min(PROBE_TIMEOUT_SECONDS, current.timeout_seconds)
    return _probe(url, timeout=timeout, token=token)


__all__ = ["CAPABILITIES", "router"]
