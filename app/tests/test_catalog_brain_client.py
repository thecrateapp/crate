"""The crate-brain catalog client and its facet mapping.

No database and no network: the service is a bare `httpx.MockTransport`.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable

import httpx
import pytest

from crate.catalog_brain import client as brain_module
from crate.catalog_brain import mapping
from crate.catalog_brain.client import (
    BatchResult,
    BrainClient,
    BrainError,
    CatalogHealth,
    ConnectionConfig,
    Coverage,
    FacetValue,
    brain_client,
    current_connection,
)

BASE_URL = "http://brain.test"
MBID_A = "11111111-1111-4111-8111-111111111111"
MBID_B = "22222222-2222-4222-8222-222222222222"
MBID_C = "33333333-3333-4333-8333-333333333333"
SECRET_BODY = "synthetic internal body with /srv/secret/path"


def _client(
    handler: Callable[[httpx.Request], httpx.Response], **kwargs: object
) -> BrainClient:
    return BrainClient(BASE_URL, transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]


def _facet(**overrides: object) -> dict[str, object]:
    facet: dict[str, object] = {
        "dimension": "origin",
        "slug": "irun",
        "name": "Irun",
        "confidence": "high",
        "sources": ["discogs", "mb"],
    }
    facet.update(overrides)
    return facet


def _found(item_id: str, facets: list[dict[str, object]] | None = None, **extra):
    return {
        "id": item_id,
        "status": "found",
        "name_match": True,
        "profile": {},
        "meta": {"facet_values": facets if facets is not None else []},
        **extra,
    }


def _answer(results: list[dict[str, object]]) -> httpx.Response:
    return httpx.Response(
        200, json={"catalog_version": "2026-12-05", "results": results}
    )


def test_batch_parses_found_and_not_found() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        seen["accept"] = request.headers["accept"]
        seen["authorization"] = request.headers.get("authorization")
        # The service answers in a different order than the request.
        return _answer(
            [
                {"id": MBID_B, "status": "not_found", "name_match": None},
                _found(
                    MBID_A,
                    [
                        _facet(),
                        _facet(
                            dimension="label",
                            slug="matador",
                            name="Matador",
                            confidence="medium",
                            sources=["discogs"],
                            role="original",
                            label_mbid=MBID_C,
                        ),
                    ],
                ),
            ]
        )

    result = _client(handler).artists_batch(
        [(MBID_A, "Artist A"), (MBID_B, "Artist B")]
    )

    assert seen["method"] == "POST"
    assert seen["path"] == "/v1/artists/batch"
    assert seen["body"] == {
        "items": [
            {"id": MBID_A, "name": "Artist A"},
            {"id": MBID_B, "name": "Artist B"},
        ]
    }
    assert seen["accept"] == "application/json"
    assert seen["authorization"] is None
    assert isinstance(result, BatchResult)
    assert result.catalog_version == "2026-12-05"
    # Input order is kept and results are matched by id.
    assert [item.id for item in result.results] == [MBID_A, MBID_B]
    found, missing = result.results
    assert found.found is True
    assert found.name_match is True
    assert found.facet_values == (
        FacetValue("origin", "irun", "Irun", "high", ("discogs", "mb"), None, None),
        FacetValue(
            "label", "matador", "Matador", "medium", ("discogs",), "original", MBID_C
        ),
    )
    assert missing.found is False
    assert missing.name_match is None
    assert missing.facet_values == ()


def test_name_mismatch_is_reported() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _answer([_found(MBID_A, [_facet()], name_match=False)])

    result = _client(handler).artists_batch([(MBID_A, "Somebody Else")])

    (item,) = result.results
    assert item.found is True
    assert item.name_match is False
    assert len(item.facet_values) == 1


def test_batch_over_200_is_refused() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return _answer([])

    client = _client(handler)

    with pytest.raises(ValueError):
        client.artists_batch([(f"id-{index}", "name") for index in range(201)])
    assert calls == []


def test_missing_result_for_an_item_is_a_bad_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _answer([_found(MBID_A)])

    with pytest.raises(BrainError) as caught:
        _client(handler).artists_batch([(MBID_A, "A"), (MBID_B, "B")])

    assert caught.value.code == "bad_response"


def test_empty_batch_makes_no_call() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    result = _client(handler).artists_batch([])

    assert result.results == ()


def test_token_is_sent_only_when_configured() -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        return _answer([_found(MBID_A)])

    _client(handler, token="synthetic-token").artists_batch([(MBID_A, "A")])

    assert seen == ["Bearer synthetic-token"]


def test_health_returns_the_catalog_version() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/v1/health"
        return httpx.Response(200, json={"status": "ok", "catalog_version": "v9"})

    assert _client(handler).health() == "v9"


def test_health_info_reads_the_catalog_coverage() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/health"
        return httpx.Response(
            200,
            json={
                "catalog_version": "v9",
                "artists": 2_500_000,
                "with_genres": 900_000,
                "albums": 4_000_000,
                "tracks": 0,
                "missing_sources": [],
            },
        )

    health = _client(handler).health_info()

    assert health.catalog_version == "v9"
    assert health.coverage == Coverage(
        artists=2_500_000, with_genres=900_000, albums=4_000_000, tracks=0
    )


def test_health_info_tolerates_missing_or_malformed_counts() -> None:
    answers = iter(
        [
            {"catalog_version": "v1"},
            {"catalog_version": "v2", "artists": 10, "albums": True, "tracks": -3},
            {"catalog_version": "v3", "artists": "10", "with_genres": 1.5},
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=next(answers))

    client = _client(handler)

    # No counts at all: no coverage, not a bad answer.
    assert client.health_info() == CatalogHealth("v1", None)
    # A count that is not a non-negative integer is unknown, not an error.
    assert client.health_info().coverage == Coverage(
        artists=10, with_genres=None, albums=None, tracks=None
    )
    assert client.health_info().coverage is None


def test_health_info_without_a_version_is_a_bad_response() -> None:
    client = _client(lambda request: httpx.Response(200, json={"artists": 3}))

    with pytest.raises(BrainError) as caught:
        client.health_info()

    assert caught.value.code == "bad_response"


class _Drip(httpx.SyncByteStream):
    """A body that sends one byte at a time, each within any per-read timeout."""

    def __init__(self, delay: float, chunks: int) -> None:
        self.delay = delay
        self.chunks = chunks

    def __iter__(self):
        yield b'{"catalog_version": "2026-12-05", "pad": "'
        for _ in range(self.chunks):
            time.sleep(self.delay)
            yield b"x"
        yield b'"}'


def test_health_has_a_total_deadline_for_a_dripping_answer() -> None:
    client = _client(
        lambda request: httpx.Response(200, stream=_Drip(0.1, 100)), timeout=1.0
    )

    started = time.monotonic()
    with pytest.raises(BrainError) as caught:
        client.health_info()

    assert caught.value.code == "timeout"
    # Ten seconds of drip, cut at the one-second deadline (plus one chunk).
    assert time.monotonic() - started < 1.5


def test_health_answer_is_capped_at_64_kib() -> None:
    padding = "x" * (brain_module.MAX_HEALTH_BYTES + 1)
    client = _client(
        lambda request: httpx.Response(
            200, json={"catalog_version": "2026-12-05", "pad": padding}
        )
    )

    with pytest.raises(BrainError) as caught:
        client.health_info()

    assert caught.value.code == "too_large"
    assert brain_module.MAX_HEALTH_BYTES == 64 * 1024


def test_batch_answer_is_not_held_to_the_health_cap() -> None:
    padding = "x" * (64 * 1024 + 1)
    client = _client(
        lambda request: httpx.Response(
            200,
            json={
                "catalog_version": "2026-12-05",
                "results": [_found(MBID_A, [_facet()])],
                "pad": padding,
            },
        )
    )

    assert client.artists_batch([(MBID_A, "A")]).catalog_version == "2026-12-05"


def _settings(values: dict[str, str]):
    return lambda key, default=None: values.get(key, default)


def test_connection_prefers_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        brain_module,
        "get_setting",
        _settings(
            {
                "catalog_brain_url": "http://from-setting.test",
                "catalog_brain_timeout_seconds": "9",
            }
        ),
    )
    monkeypatch.setenv("CRATE_BRAIN_URL", " http://from-env.test ")
    monkeypatch.setenv("CRATE_BRAIN_TIMEOUT_SECONDS", "4")

    assert current_connection() == ConnectionConfig(
        url="http://from-env.test",
        url_source="environment",
        timeout_seconds=4.0,
        timeout_source="environment",
    )


def test_connection_falls_back_to_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        brain_module,
        "get_setting",
        _settings(
            {
                "catalog_brain_url": "http://from-setting.test/",
                "catalog_brain_timeout_seconds": "9",
            }
        ),
    )
    # Compose passes empty values: they count as unset.
    monkeypatch.setenv("CRATE_BRAIN_URL", "")
    monkeypatch.setenv("CRATE_BRAIN_TIMEOUT_SECONDS", "  ")

    assert current_connection() == ConnectionConfig(
        url="http://from-setting.test/",
        url_source="setting",
        timeout_seconds=9.0,
        timeout_source="setting",
    )
    client = brain_client()
    assert client is not None and client.timeout == 9.0


def test_connection_without_anything_uses_the_default_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        brain_module,
        "get_setting",
        _settings({"catalog_brain_url": "", "catalog_brain_timeout_seconds": "nope"}),
    )
    monkeypatch.delenv("CRATE_BRAIN_URL", raising=False)
    monkeypatch.delenv("CRATE_BRAIN_TIMEOUT_SECONDS", raising=False)

    assert current_connection() == ConnectionConfig(
        url=None, url_source=None, timeout_seconds=15.0, timeout_source=None
    )


@pytest.mark.parametrize("kind", ["timeout", "connection", "5xx", "4xx", "redirect"])
def test_timeout_and_5xx_raise_brain_error_without_body(kind: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if kind == "timeout":
            raise httpx.ReadTimeout(SECRET_BODY, request=request)
        if kind == "connection":
            raise httpx.ConnectError(SECRET_BODY, request=request)
        if kind == "5xx":
            return httpx.Response(503, text=SECRET_BODY)
        if kind == "4xx":
            return httpx.Response(401, text=SECRET_BODY)
        return httpx.Response(302, headers={"location": "http://elsewhere.test/"})

    client = _client(handler)

    with pytest.raises(BrainError) as caught:
        client.artists_batch([(MBID_A, "A")])

    error = caught.value
    expected = {
        "timeout": ("timeout", None),
        "connection": ("connection", None),
        "5xx": ("http_status", 503),
        "4xx": ("http_status", 401),
        "redirect": ("http_status", 302),
    }[kind]
    assert (error.code, error.status) == expected
    assert SECRET_BODY not in str(error)
    assert BASE_URL not in str(error)
    assert error.__cause__ is None
    assert error.__context__ is None or error.__suppress_context__


def test_response_over_cap_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(brain_module, "MAX_RESPONSE_BYTES", 1024)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 5000)

    with pytest.raises(BrainError) as caught:
        _client(handler).artists_batch([(MBID_A, "A")])

    assert caught.value.code == "too_large"


def test_answer_without_facet_values_has_no_facet_data() -> None:
    """A catalog older than the facets, or one published without its facet
    tables, omits `meta.facet_values`: that is no facet data, not "no facets"."""

    def handler(request: httpx.Request) -> httpx.Response:
        return _answer(
            [
                {"id": MBID_A, "status": "found", "name_match": True, "profile": {}},
                {"id": MBID_B, "status": "found", "name_match": True, "meta": {}},
                {
                    "id": "44444444-4444-4444-8444-444444444444",
                    "status": "found",
                    "name_match": True,
                    "meta": {"facet_values": "not a list"},
                },
                _found(MBID_C, [_facet(dimension="mood"), _facet(slug="")]),
                _found("55555555-5555-4555-8555-555555555555", []),
            ]
        )

    result = _client(handler).artists_batch(
        [
            (MBID_A, "A"),
            (MBID_B, "B"),
            ("44444444-4444-4444-8444-444444444444", "D"),
            (MBID_C, "C"),
            ("55555555-5555-4555-8555-555555555555", "E"),
        ]
    )

    assert [item.found for item in result.results] == [True] * 5
    assert [item.facet_values for item in result.results] == [()] * 5
    # Only an answer that carries the list (even empty, even with values Crate
    # cannot use) has facet data.
    assert [item.has_facet_data for item in result.results] == [
        False,
        False,
        False,
        True,
        True,
    ]


def test_not_found_answer_needs_no_facet_data() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _answer([{"id": MBID_A, "status": "not_found", "name_match": None}])

    result = _client(handler).artists_batch([(MBID_A, "A")])

    assert result.results[0].found is False
    assert result.results[0].has_facet_data is True


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=["a list"]),
        httpx.Response(200, json={"catalog_version": "v"}),
        httpx.Response(200, json={"catalog_version": "v", "results": {}}),
        httpx.Response(200, json={"catalog_version": 3, "results": []}),
    ],
)
def test_malformed_body_is_a_bad_response(response: httpx.Response) -> None:
    with pytest.raises(BrainError) as caught:
        _client(lambda request: response).artists_batch([(MBID_A, "A")])

    assert caught.value.code == "bad_response"


def test_client_is_none_without_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CRATE_BRAIN_URL", raising=False)
    monkeypatch.setattr(brain_module, "get_setting", lambda key, default=None: default)

    assert brain_client() is None

    monkeypatch.setenv("CRATE_BRAIN_URL", "   ")
    assert brain_client() is None


def test_client_reads_url_timeout_and_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        brain_module,
        "get_setting",
        lambda key, default=None: (
            "http://from-setting.test/" if key == "catalog_brain_url" else default
        ),
    )
    monkeypatch.delenv("CRATE_BRAIN_URL", raising=False)
    monkeypatch.setenv("CRATE_BRAIN_TIMEOUT_SECONDS", "7.5")
    monkeypatch.setenv("CRATE_BRAIN_TOKEN", "synthetic-token")

    from_setting = brain_client()

    assert from_setting is not None
    assert from_setting.base_url == "http://from-setting.test"
    assert from_setting.timeout == 7.5
    assert from_setting.token == "synthetic-token"

    monkeypatch.setenv("CRATE_BRAIN_URL", "http://from-env.test")
    monkeypatch.setenv("CRATE_BRAIN_TIMEOUT_SECONDS", "nonsense")
    from_env = brain_client()

    assert from_env is not None
    assert from_env.base_url == "http://from-env.test"
    assert from_env.timeout == 15.0


def test_client_timeout_can_be_shortened(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CRATE_BRAIN_URL", "http://from-env.test")
    monkeypatch.setenv("CRATE_BRAIN_TIMEOUT_SECONDS", "7.5")

    short = brain_client(timeout=2.0)
    longer = brain_client(timeout=30.0)

    assert short is not None and short.timeout == 2.0
    # Never longer than the configured timeout.
    assert longer is not None and longer.timeout == 7.5


def test_mapping_lowercases_and_slugifies() -> None:
    values = [
        FacetValue("origin", "x", "Soñua", "high", ("mb",), None, None),
        FacetValue("scene", "x", "Madchester", "medium", ("tags",), None, None),
        FacetValue("era", "x", "1990s", "low", ("mb",), None, None),
        FacetValue(
            "label", "x", "Matador Records", "high", ("discogs",), "original", MBID_A
        ),
    ]

    mapped = mapping.artist_facets(values)

    assert mapped[0] == {
        "dimension": "origin",
        "name": "soñua",
        "slug": "sonua",
        "confidence": "high",
        "sources": ["mb"],
    }
    assert [(item["dimension"], item["name"], item["slug"]) for item in mapped] == [
        ("origin", "soñua", "sonua"),
        ("scene", "madchester", "madchester"),
        ("era", "1990s", "1990s"),
        ("label", "matador records", "matador-records"),
    ]
    label = mapped[3]
    assert label["role"] == "original"
    assert label["label_mbid"] == MBID_A
    assert "role" not in mapped[0]
    assert "label_mbid" not in mapped[0]


def test_mapping_drops_version_and_unknown_dimensions() -> None:
    values = [
        FacetValue("version", "remaster", "Remaster", "high", ("mb",), None, None),
        FacetValue("mood", "calm", "Calm", "high", ("mb",), None, None),
        FacetValue("origin", "irun", "Irun", "high", ("mb",), None, None),
        FacetValue("origin", "", "", "high", ("mb",), None, None),
    ]

    mapped = mapping.artist_facets(values)

    assert [item["slug"] for item in mapped] == ["irun"]
