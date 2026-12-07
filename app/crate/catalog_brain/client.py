"""Minimal client for crate-brain's batch API (`POST /v1/artists/batch`).

Synchronous httpx against the catalog service URL. Same rules as the other
service clients: no retries, no redirects, no proxies from the environment, a
bounded timeout and a bounded response, read in a stream. Errors never carry the
token, the URL or a response body, and are never chained: transport errors may
echo request data.

Never call the batch API from an HTTP request handler: only background tasks
do (the maintenance sweeps, and the `infer_artist_facets` task on the `ai`
queue for one artist). The request-time calls are `GET /v1/health` with a
short timeout: the Crate Brain status page, and the admin's explicit
"Test connection" (ruling P12). A health call reads at most 64 KiB and has a
total deadline equal to the client's timeout (checked once headers arrive and
after each chunk), besides httpx's per-phase timeouts.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal, NamedTuple, Self

import httpx

from crate.catalog_brain.metrics import observed_request
from crate.catalog_brain.registry import (
    check_confidence,
    check_role,
    check_slug,
)
from crate.db.cache_settings import get_setting

URL_ENV = "CRATE_BRAIN_URL"
TIMEOUT_ENV = "CRATE_BRAIN_TIMEOUT_SECONDS"
TOKEN_ENV = "CRATE_BRAIN_TOKEN"
# The settings fallbacks, editable from Admin -> Crate Brain.
URL_SETTING = "catalog_brain_url"
TIMEOUT_SETTING = "catalog_brain_timeout_seconds"
REQUEST_TIMEOUT_SECONDS = 15.0
# The service's `MAX_ITEMS`.
MAX_BATCH_ITEMS = 200
# 200 artist profiles with their facet values stay far below this.
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
# `GET /v1/health` answers a version and four counts.
MAX_HEALTH_BYTES = 64 * 1024
FACET_DIMENSIONS = frozenset({"origin", "era", "scene", "label", "version"})
CONFIDENCES = frozenset({"high", "medium", "low"})


class BrainError(Exception):
    """The catalog could not be used. `code` is one of `timeout`, `connection`,
    `http_status`, `too_large`, `bad_response`; `status` is the HTTP status of an
    `http_status` error."""

    def __init__(self, code: str, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class FacetValue(NamedTuple):
    dimension: str
    slug: str
    name: str
    confidence: str
    sources: tuple[str, ...]
    role: str | None
    label_mbid: str | None


class ArtistResult(NamedTuple):
    """One artist of a batch answer.

    `has_facet_data` is False for an artist found in an answer without
    `meta.facet_values` (a catalog older than the facets, or one published
    without its facet tables): its facets are unknown, which is not the same
    as an empty list (no facets).
    """

    id: str
    found: bool
    name_match: bool | None
    facet_values: tuple[FacetValue, ...]
    has_facet_data: bool = True


class BatchResult(NamedTuple):
    catalog_version: str
    results: tuple[ArtistResult, ...]


class Coverage(NamedTuple):
    """What the catalog counts, from `/v1/health`. A count it does not send
    (older catalogs count no albums or tracks) or sends malformed is None."""

    artists: int | None
    with_genres: int | None
    albums: int | None
    tracks: int | None


class CatalogHealth(NamedTuple):
    catalog_version: str
    # None when the answer carries none of the counts.
    coverage: Coverage | None
    # The fingerprint of the registry the catalog was built from; None for a
    # catalog that does not publish one.
    registry_hash: str | None = None


class ConnectionConfig(NamedTuple):
    """Where the catalog is and how long to wait for it, and where each value
    comes from: the environment wins over the settings."""

    url: str | None
    url_source: Literal["environment", "setting"] | None
    timeout_seconds: float
    timeout_source: Literal["environment", "setting"] | None


def _bad_response() -> BrainError:
    return BrainError("bad_response", "The catalog sent an unexpected answer")


def _count(value: Any) -> int | None:
    """A non-negative integer count, else None (bool is not a count)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _optional_text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _limit(value: int) -> int:
    """A page size the service accepts (1 to 200)."""
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 200:
        raise ValueError("A page holds between 1 and 200 entries")
    return value


def _facet_value(raw: Any) -> FacetValue | None:
    """One facet value, or None for a malformed one or an unknown dimension."""
    if not isinstance(raw, dict):
        return None
    dimension = raw.get("dimension")
    slug = raw.get("slug")
    name = raw.get("name")
    confidence = raw.get("confidence")
    sources = raw.get("sources")
    if (
        dimension not in FACET_DIMENSIONS
        or not isinstance(slug, str)
        or not slug
        or not isinstance(name, str)
        or not name
        or confidence not in CONFIDENCES
    ):
        return None
    if not isinstance(sources, list):
        sources = []
    return FacetValue(
        dimension=dimension,
        slug=slug,
        name=name,
        confidence=confidence,
        sources=tuple(source for source in sources if isinstance(source, str)),
        role=_optional_text(raw.get("role")),
        label_mbid=_optional_text(raw.get("label_mbid")),
    )


def _facet_values(item: Mapping[str, Any]) -> tuple[FacetValue, ...] | None:
    """The facet values of an answer item, or None when it carries no facet
    data: no `meta.facet_values` list (a catalog older than the facets, or one
    published without its facet tables). An empty list means no facets."""
    meta = item.get("meta")
    raw = meta.get("facet_values") if isinstance(meta, dict) else None
    if not isinstance(raw, list):
        return None
    values = (_facet_value(entry) for entry in raw)
    return tuple(value for value in values if value is not None)


def _artist_result(item: Mapping[str, Any]) -> ArtistResult:
    found = item.get("status") == "found"
    name_match = item.get("name_match")
    values = _facet_values(item) if found else ()
    return ArtistResult(
        id=item["id"],
        found=found,
        name_match=name_match if isinstance(name_match, bool) else None,
        facet_values=values or (),
        has_facet_data=values is not None,
    )


class BrainClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        token: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.strip().rstrip("/")
        self.timeout = timeout
        self.token = token or None
        headers = {"Accept": "application/json", "User-Agent": "crate-catalog-brain"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
            headers=headers,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _call(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        params: Mapping[str, str | int] | None = None,
        max_bytes: int | None = None,
        deadline: float | None = None,
    ) -> dict[str, Any]:
        """One request; the answer's JSON object. Never retried.

        httpx's timeout is per phase (connect, each read), so a catalog that
        drips its answer never trips it. With `deadline` the whole call, from
        sending to the last chunk, is cut after that many seconds; the check
        runs once headers arrive and after each chunk, so one slow read can
        overrun it by at most the per-read timeout. Headers dripped before
        that point are bounded only per read (httpcore caps them at 100 KiB)."""
        limit = MAX_RESPONSE_BYTES if max_bytes is None else max_bytes
        ends = None if deadline is None else time.monotonic() + deadline
        try:
            with self._client.stream(
                method, path, json=body, params=params
            ) as response:
                if ends is not None and time.monotonic() > ends:
                    raise BrainError("timeout", "The catalog did not answer in time")
                status = response.status_code
                if not 200 <= status < 300:
                    # The body is never read from an error answer.
                    raise BrainError(
                        "http_status",
                        f"The catalog answered with status {status}",
                        status=status,
                    )
                chunks: list[bytes] = []
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > limit:
                        raise BrainError(
                            "too_large", "The catalog sent more than Crate reads"
                        )
                    if ends is not None and time.monotonic() > ends:
                        raise BrainError(
                            "timeout", "The catalog did not answer in time"
                        )
                    chunks.append(chunk)
        except BrainError:
            raise
        except httpx.TimeoutException:
            raise BrainError("timeout", "The catalog did not answer in time") from None
        except (httpx.HTTPError, OSError):
            raise BrainError("connection", "The catalog could not be reached") from None
        try:
            answer = json.loads(b"".join(chunks))
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise _bad_response()
        return answer

    def health(self) -> str:
        """`GET /v1/health`: the catalog version the service serves."""
        return self.health_info().catalog_version

    def health_info(self) -> CatalogHealth:
        """`GET /v1/health`: the catalog version and what the catalog counts.

        A small answer (at most `MAX_HEALTH_BYTES`) within the client's timeout
        as a total deadline, not only per phase."""
        with observed_request("health"):
            return self._health_info()

    def _health_info(self) -> CatalogHealth:
        answer = self._call(
            "GET", "/v1/health", max_bytes=MAX_HEALTH_BYTES, deadline=self.timeout
        )
        version = answer.get("catalog_version")
        if not isinstance(version, str):
            raise _bad_response()
        counts = Coverage(*(_count(answer.get(field)) for field in Coverage._fields))
        covered = any(count is not None for count in counts)
        return CatalogHealth(
            version,
            counts if covered else None,
            _optional_text(answer.get("registry_hash")),
        )

    def _get(
        self, path: str, params: Mapping[str, str | int] | None = None
    ) -> dict[str, Any] | None:
        """One read-only `GET` (same cap and errors as `_call`); None on a 404,
        which is also what a catalog without the registry tables answers."""
        try:
            return self._call("GET", path, params=params)
        except BrainError as error:
            if error.code == "http_status" and error.status == 404:
                return None
            raise

    def _list(self, path: str, key: str) -> list[dict[str, Any]]:
        answer = self._get(path)
        if answer is None:
            return []
        entries = answer.get(key)
        if not isinstance(entries, list):
            raise _bad_response()
        return [entry for entry in entries if isinstance(entry, dict)]

    def _detail(self, path: str, key: str) -> dict[str, Any] | None:
        answer = self._get(path)
        if answer is None:
            return None
        entry = answer.get(key)
        if not isinstance(entry, dict):
            raise _bad_response()
        return entry

    def labels(self) -> list[dict[str, Any]]:
        """`GET /v1/labels`: the published featured labels (none for a catalog
        that has no label tables)."""
        return self._list("/v1/labels", "labels")

    def label(self, slug: str) -> dict[str, Any] | None:
        """`GET /v1/labels/{slug}`: one label with its MBIDs and Discogs ids."""
        return self._detail(f"/v1/labels/{check_slug(slug)}", "label")

    def label_artists(
        self, slug: str, *, limit: int = 10, min_confidence: str = "low"
    ) -> dict[str, Any] | None:
        """`GET /v1/labels/{slug}/artists`: a page of the artists with original
        discs on the label, the one with most first."""
        return self._get(
            f"/v1/labels/{check_slug(slug)}/artists",
            {
                "limit": _limit(limit),
                "min_confidence": check_confidence(min_confidence),
            },
        )

    def label_album_total(
        self, slug: str, *, role: str = "original", min_confidence: str = "low"
    ) -> int | None:
        """How many albums the label has in `role` at `min_confidence` or
        better (`GET /v1/labels/{slug}/albums?limit=1`, read as its `total`)."""
        answer = self._get(
            f"/v1/labels/{check_slug(slug)}/albums",
            {
                "limit": 1,
                "role": check_role(role),
                "min_confidence": check_confidence(min_confidence),
            },
        )
        if answer is None:
            return None
        total = _count(answer.get("total"))
        if total is None:
            raise _bad_response()
        return total

    def scenes(self) -> list[dict[str, Any]]:
        """`GET /v1/scenes`: the published scenes."""
        return self._list("/v1/scenes", "scenes")

    def scene(self, slug: str) -> dict[str, Any] | None:
        """`GET /v1/scenes/{slug}`: one scene with its years and artist count."""
        return self._detail(f"/v1/scenes/{check_slug(slug)}", "scene")

    def scene_artists(self, slug: str, *, limit: int = 10) -> dict[str, Any] | None:
        """`GET /v1/scenes/{slug}/artists`: a page of the scene's artists."""
        return self._get(
            f"/v1/scenes/{check_slug(slug)}/artists", {"limit": _limit(limit)}
        )

    def artists_batch(self, items: Sequence[tuple[str, str]]) -> BatchResult:
        """`POST /v1/artists/batch` for `(id, name)` pairs, at most 200.

        The results come in the order of `items`, matched to them by id. An empty
        batch is not sent (the service refuses it) and has no catalog version.
        """
        if len(items) > MAX_BATCH_ITEMS:
            raise ValueError(f"A batch holds at most {MAX_BATCH_ITEMS} items")
        if not items:
            return BatchResult("", ())
        with observed_request("artists_batch"):
            return self._artists_batch(items)

    def _artists_batch(self, items: Sequence[tuple[str, str]]) -> BatchResult:
        answer = self._call(
            "POST",
            "/v1/artists/batch",
            body={"items": [{"id": id_, "name": name} for id_, name in items]},
        )
        version = answer.get("catalog_version")
        raw_results = answer.get("results")
        if not isinstance(version, str) or not isinstance(raw_results, list):
            raise _bad_response()
        by_id: dict[str, Mapping[str, Any]] = {}
        for raw in raw_results:
            if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
                raise _bad_response()
            by_id[raw["id"]] = raw
        results: list[ArtistResult] = []
        for identifier, _name in items:
            raw = by_id.get(identifier)
            if raw is None:
                # One answer per asked item is the service's contract.
                raise _bad_response()
            results.append(_artist_result(raw))
        return BatchResult(version, tuple(results))


def _seconds(raw: str | None) -> float | None:
    """A positive, finite number of seconds, else None."""
    try:
        value = float((raw or "").strip())
    except ValueError:
        return None
    return value if 0 < value < float("inf") else None


def current_connection() -> ConnectionConfig:
    """The configured URL and timeout, each with its source.

    The URL is `CRATE_BRAIN_URL` or else the `catalog_brain_url` setting. The
    timeout is a valid `CRATE_BRAIN_TIMEOUT_SECONDS`, else a valid
    `catalog_brain_timeout_seconds` setting, else 15 s. Empty values (compose
    passes them) count as unset.
    """
    # A setting is read only when the environment leaves it open.
    env_url = os.environ.get(URL_ENV, "").strip()
    setting_url = "" if env_url else (get_setting(URL_SETTING, "") or "").strip()
    url, url_source = (
        (env_url, "environment")
        if env_url
        else (setting_url, "setting")
        if setting_url
        else (None, None)
    )
    env_timeout = _seconds(os.environ.get(TIMEOUT_ENV))
    setting_timeout = (
        None if env_timeout is not None else _seconds(get_setting(TIMEOUT_SETTING))
    )
    if env_timeout is not None:
        timeout, timeout_source = env_timeout, "environment"
    elif setting_timeout is not None:
        timeout, timeout_source = setting_timeout, "setting"
    else:
        timeout, timeout_source = REQUEST_TIMEOUT_SECONDS, None
    return ConnectionConfig(url, url_source, timeout, timeout_source)  # type: ignore[arg-type]


def configured_token() -> str | None:
    """`CRATE_BRAIN_TOKEN` (or its `_FILE`, loaded at start), else None."""
    return os.environ.get(TOKEN_ENV, "").strip() or None


def brain_client(*, timeout: float | None = None) -> BrainClient | None:
    """The client of the configured catalog, or None when there is no URL.

    See `current_connection()` for the URL and the timeout; the optional token
    is `CRATE_BRAIN_TOKEN` (or its `_FILE`). `timeout` shortens the configured
    timeout, never lengthens it.
    """
    connection = current_connection()
    if not connection.url:
        return None
    seconds = connection.timeout_seconds
    if timeout is not None and 0 < timeout < seconds:
        seconds = timeout
    return BrainClient(connection.url, timeout=seconds, token=configured_token())


__all__ = [
    "MAX_BATCH_ITEMS",
    "MAX_HEALTH_BYTES",
    "MAX_RESPONSE_BYTES",
    "ArtistResult",
    "BatchResult",
    "BrainClient",
    "BrainError",
    "CatalogHealth",
    "ConnectionConfig",
    "Coverage",
    "FacetValue",
    "brain_client",
    "configured_token",
    "current_connection",
]
