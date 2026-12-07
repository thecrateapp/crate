"""Reading the featured labels and scenes from crate-brain.

No database and no network: the service is a bare `httpx.MockTransport`.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest
from crate.catalog_brain.client import BrainClient, BrainError

BASE_URL = "http://brain.test"
SECRET_BODY = "synthetic internal body with /srv/secret/path"


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> BrainClient:
    return BrainClient(BASE_URL, transport=httpx.MockTransport(handler))


def _label(slug: str = "factory", **extra: object) -> dict[str, object]:
    return {
        "slug": slug,
        "name": slug.title(),
        "aliases": [f"{slug} records"],
        "albums": {"original": 12, "reissue": 3, "undated": 1},
        "artists": 7,
        **extra,
    }


def test_labels_parses_published_entries() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, json={"catalog_version": "2026-12-05", "labels": [_label()]}
        )

    with _client(handler) as client:
        labels = client.labels()

    assert [label["slug"] for label in labels] == ["factory"]
    assert seen[0].method == "GET"
    assert seen[0].url.path == "/v1/labels"


def test_old_catalog_gives_empty_lists_and_none_on_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/labels":
            return httpx.Response(200, json={"catalog_version": "v", "labels": []})
        if request.url.path == "/v1/scenes":
            return httpx.Response(200, json={"catalog_version": "v", "scenes": []})
        return httpx.Response(404, text=SECRET_BODY)

    with _client(handler) as client:
        assert client.labels() == []
        assert client.scenes() == []
        assert client.label("factory") is None
        assert client.label_artists("factory") is None
        assert client.label_album_total("factory") is None
        assert client.scene("madchester") is None
        assert client.scene_artists("madchester") is None


def test_detail_methods_return_the_inner_record() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/labels/factory":
            return httpx.Response(
                200,
                json={
                    "catalog_version": "v",
                    "label": _label(mbids=["m1"], discogs_ids=[5]),
                },
            )
        return httpx.Response(
            200,
            json={
                "catalog_version": "v",
                "scene": {
                    "slug": "madchester",
                    "name": "Madchester",
                    "first_year": 1988,
                    "last_year": 1992,
                    "artists": 40,
                },
            },
        )

    with _client(handler) as client:
        assert client.label("factory")["mbids"] == ["m1"]  # type: ignore[index]
        assert client.scene("madchester")["first_year"] == 1988  # type: ignore[index]


def test_slug_is_validated_before_request() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    with _client(handler) as client:
        for bad in ("../health", "Bad Slug", "", "a/b", "a--b", "x?y=1"):
            with pytest.raises(ValueError):
                client.label(bad)
            with pytest.raises(ValueError):
                client.scene_artists(bad)
        with pytest.raises(ValueError):
            client.label_artists("factory", min_confidence="certain")

    assert seen == []


def test_label_album_total_reads_total_with_confidence() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "catalog_version": "v",
                "total": 9,
                "limit": 1,
                "offset": 0,
                "albums": [],
            },
        )

    with _client(handler) as client:
        total = client.label_album_total(
            "factory", role="original", min_confidence="high"
        )

    assert total == 9
    query = seen[0].url.params
    assert seen[0].url.path == "/v1/labels/factory/albums"
    assert query["limit"] == "1"
    assert query["role"] == "original"
    assert query["min_confidence"] == "high"


def test_label_artists_and_scene_artists_pass_their_limits() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "catalog_version": "v",
                "total": 1,
                "limit": 10,
                "offset": 0,
                "artists": [
                    {
                        "id": "a1",
                        "name": "A",
                        "country": "GB",
                        "albums": 3,
                        "confidence": "high",
                    }
                ],
            },
        )

    with _client(handler) as client:
        page = client.label_artists("factory", limit=10, min_confidence="medium")
        scene = client.scene_artists("madchester", limit=5)

    assert page is not None and page["artists"][0]["albums"] == 3
    assert scene is not None
    assert seen[0].url.params["min_confidence"] == "medium"
    assert seen[1].url.path == "/v1/scenes/madchester/artists"
    assert seen[1].url.params["limit"] == "5"


@pytest.mark.parametrize("status", [500, 502, 503])
def test_5xx_raises_brain_error_without_body(status: int) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text=SECRET_BODY)

    with _client(handler) as client, pytest.raises(BrainError) as caught:
        client.labels()

    assert caught.value.code == "http_status"
    assert caught.value.status == status
    assert SECRET_BODY not in str(caught.value)


def test_timeout_raises_brain_error_without_detail() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(SECRET_BODY)

    with _client(handler) as client, pytest.raises(BrainError) as caught:
        client.scenes()

    assert caught.value.code == "timeout"
    assert SECRET_BODY not in str(caught.value)
    assert caught.value.__cause__ is None


def test_response_over_cap_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    from crate.catalog_brain import client as module

    monkeypatch.setattr(module, "MAX_RESPONSE_BYTES", 64)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"catalog_version": "v", "labels": [_label()] * 5}
        )

    with _client(handler) as client, pytest.raises(BrainError) as caught:
        client.labels()

    assert caught.value.code == "too_large"


def test_malformed_lists_are_a_bad_response() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"catalog_version": "v", "labels": "nope"})

    with _client(handler) as client, pytest.raises(BrainError) as caught:
        client.labels()

    assert caught.value.code == "bad_response"


def test_health_info_tolerates_and_reads_registry_hash() -> None:
    def with_hash(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"catalog_version": "v", "artists": 1, "registry_hash": "abc123"},
        )

    def without_hash(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"catalog_version": "v", "artists": 1})

    def malformed(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"catalog_version": "v", "registry_hash": {"x": 1}}
        )

    with _client(with_hash) as client:
        assert client.health_info().registry_hash == "abc123"
    with _client(without_hash) as client:
        assert client.health_info().registry_hash is None
    with _client(malformed) as client:
        assert client.health_info().registry_hash is None
