"""Minimal client for crate-brain's batch API (`POST /v1/artists/batch`).

Synchronous httpx against the catalog service URL. Same rules as the other
service clients: no retries, no redirects, no proxies from the environment, a
bounded timeout and a bounded response, read in a stream. Errors never carry the
token, the URL or a response body, and are never chained: transport errors may
echo request data.

Never call the batch API from an HTTP request handler: only background tasks
do (the maintenance sweeps, and the `infer_artist_facets` task on the `ai`
queue for one artist). The one request-time call is the admin status page's
`health()`, with a short timeout.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Self

import httpx

from crate.db.cache_settings import get_setting

REQUEST_TIMEOUT_SECONDS = 15.0
# The service's `MAX_ITEMS`.
MAX_BATCH_ITEMS = 200
# 200 artist profiles with their facet values stay far below this.
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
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


def _bad_response() -> BrainError:
    return BrainError("bad_response", "The catalog sent an unexpected answer")


def _optional_text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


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

    def _call(self, method: str, path: str, *, body: Any = None) -> dict[str, Any]:
        """One request; the answer's JSON object. Never retried."""
        try:
            with self._client.stream(method, path, json=body) as response:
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
                    if size > MAX_RESPONSE_BYTES:
                        raise BrainError(
                            "too_large", "The catalog sent more than Crate reads"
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
        version = self._call("GET", "/v1/health").get("catalog_version")
        if not isinstance(version, str):
            raise _bad_response()
        return version

    def artists_batch(self, items: Sequence[tuple[str, str]]) -> BatchResult:
        """`POST /v1/artists/batch` for `(id, name)` pairs, at most 200.

        The results come in the order of `items`, matched to them by id. An empty
        batch is not sent (the service refuses it) and has no catalog version.
        """
        if len(items) > MAX_BATCH_ITEMS:
            raise ValueError(f"A batch holds at most {MAX_BATCH_ITEMS} items")
        if not items:
            return BatchResult("", ())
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


def _timeout_seconds() -> float:
    raw = os.environ.get("CRATE_BRAIN_TIMEOUT_SECONDS", "").strip()
    try:
        value = float(raw) if raw else REQUEST_TIMEOUT_SECONDS
    except ValueError:
        return REQUEST_TIMEOUT_SECONDS
    return value if 0 < value < float("inf") else REQUEST_TIMEOUT_SECONDS


def brain_client(*, timeout: float | None = None) -> BrainClient | None:
    """The client of the configured catalog, or None when there is no URL.

    The URL is `CRATE_BRAIN_URL` or else the `catalog_brain_url` setting; the
    optional token is `CRATE_BRAIN_TOKEN` (or its `_FILE`). `timeout` shortens
    the configured timeout, never lengthens it.
    """
    url = (
        os.environ.get("CRATE_BRAIN_URL", "").strip()
        or (get_setting("catalog_brain_url", "") or "").strip()
    )
    if not url:
        return None
    token = os.environ.get("CRATE_BRAIN_TOKEN", "").strip()
    seconds = _timeout_seconds()
    if timeout is not None and 0 < timeout < seconds:
        seconds = timeout
    return BrainClient(url, timeout=seconds, token=token or None)


__all__ = [
    "MAX_BATCH_ITEMS",
    "MAX_RESPONSE_BYTES",
    "ArtistResult",
    "BatchResult",
    "BrainClient",
    "BrainError",
    "FacetValue",
    "brain_client",
]
