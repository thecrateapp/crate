"""Crate-side metrics of the catalog service: the client's requests and the sweeps.

Bounded labels, exported names, and values from what Crate already holds. The
service is an `httpx.MockTransport`; nothing here reaches a network.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from crate.catalog_brain import client as brain_module
from crate.catalog_brain import metrics
from crate.catalog_brain.client import BrainClient, BrainError
from crate.observability.metric_catalog import canonical_metric
from crate.observability.metric_catalog_data import LABEL_VALUES
from crate.observability.prometheus import EXPORTED_FAMILIES
from crate.worker_handlers import catalog_facets as tasks
from tests.conftest import PG_AVAILABLE
from tests.test_catalog_facets_tasks import (  # noqa: F401  (service is a fixture)
    FakeService,
    _artists,
    _facet,
    _set_last_version,
    service,
)

pg_only = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

BASE_URL = "http://brain.test"
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
Recorded = list[tuple[str, float, dict[str, str]]]


@pytest.fixture
def recorded(monkeypatch) -> Recorded:
    seen: Recorded = []
    monkeypatch.setattr(
        "crate.metrics.record",
        lambda name, value, tags=None: seen.append((name, value, dict(tags or {}))),
    )
    return seen


def _client(handler) -> BrainClient:
    return BrainClient(BASE_URL, transport=httpx.MockTransport(handler))


def _health_ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"catalog_version": "2026-12-05"})


# --- names and labels -------------------------------------------------------


def test_the_gauges_are_exported_under_their_prometheus_names():
    names = {
        source: family.name
        for source, family in EXPORTED_FAMILIES.items()
        if source.startswith("catalog_brain.")
    }
    assert names == {
        "catalog_brain.requests": "crate_catalog_brain_requests",
        "catalog_brain.request.duration": "crate_catalog_brain_request_duration_seconds",
        "catalog_brain.sweep.artists": "crate_catalog_brain_sweep_artists",
        "catalog_brain.artists": "crate_catalog_brain_artists",
        "catalog_brain.catalog.age": "crate_catalog_brain_catalog_age_seconds",
        "catalog_brain.last_sweep.timestamp": (
            "crate_catalog_brain_last_sweep_timestamp_seconds"
        ),
    }
    kinds = {source: EXPORTED_FAMILIES[source].kind for source in names}
    assert kinds == {
        "catalog_brain.requests": "counter",
        "catalog_brain.request.duration": "histogram",
        "catalog_brain.sweep.artists": "counter",
        "catalog_brain.artists": "gauge",
        "catalog_brain.catalog.age": "gauge",
        "catalog_brain.last_sweep.timestamp": "gauge",
    }
    assert EXPORTED_FAMILIES["catalog_brain.requests"].labels == ("endpoint", "outcome")
    assert EXPORTED_FAMILIES["catalog_brain.request.duration"].labels == ("endpoint",)
    assert EXPORTED_FAMILIES["catalog_brain.sweep.artists"].labels == ("state",)


def test_label_values_are_closed_sets():
    assert LABEL_VALUES["brain_endpoint"] == ("health", "artists_batch")
    assert LABEL_VALUES["brain_outcome"] == (
        "ok",
        "timeout",
        "connection",
        "http_status",
        "too_large",
        "bad_response",
    )
    assert LABEL_VALUES["brain_artist_state"] == (
        "found",
        "not_found",
        "mismatch",
        "pending",
        "error",
    )
    named = canonical_metric(
        "catalog_brain.requests", {"endpoint": "/v1/artists/x", "outcome": "ok"}
    )
    assert dict(named.tags)["endpoint"] == "other"


def test_facet_tasks_have_their_own_duration_label():
    assert {
        "refresh_catalog_facets",
        "sync_catalog_artist_facets",
        "infer_artist_facets",
    } <= set(LABEL_VALUES["worker_task_type"])


# --- the client -------------------------------------------------------------


def test_client_records_outcome_and_duration_per_endpoint(recorded: Recorded):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/health":
            return _health_ok(request)
        asked = json.loads(request.content)["items"]
        found = [
            {
                "id": item["id"],
                "status": "found",
                "name_match": True,
                "profile": {},
                "meta": {"facet_values": []},
            }
            for item in asked
        ]
        return httpx.Response(
            200, json={"catalog_version": "2026-12-05", "results": found}
        )

    with _client(handler) as client:
        client.health()
        client.artists_batch([("11111111-1111-4111-8111-111111111111", "Nirvana")])
        client.artists_batch([])  # never sent, so never counted

    counted = [(name, tags) for name, _, tags in recorded if name.endswith("requests")]
    assert counted == [
        ("catalog_brain.requests", {"endpoint": "health", "outcome": "ok"}),
        ("catalog_brain.requests", {"endpoint": "artists_batch", "outcome": "ok"}),
    ]
    durations = [
        (value, tags)
        for name, value, tags in recorded
        if name == "catalog_brain.request.duration"
    ]
    assert [tags for _, tags in durations] == [
        {"endpoint": "health"},
        {"endpoint": "artists_batch"},
    ]
    assert all(value >= 0 for value, _ in durations)
    for name, _value, tags in recorded:
        assert canonical_metric(name, tags).normalized_labels == 0


def _status(code: int):
    return lambda request: httpx.Response(code, text="synthetic failure")


def _raises(error: Exception):
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    return handler


@pytest.mark.parametrize(
    ("handler", "outcome"),
    [
        (_status(503), "http_status"),
        (_raises(httpx.ReadTimeout("slow")), "timeout"),
        (_raises(httpx.ConnectError("refused")), "connection"),
        (lambda request: httpx.Response(200, content=b"not json"), "bad_response"),
        (
            lambda request: httpx.Response(200, json={"catalog_version": 5}),
            "bad_response",
        ),
        (
            lambda request: httpx.Response(200, content=b"{" + b" " * 200 + b"}"),
            "too_large",
        ),
    ],
)
def test_errors_record_their_code_not_the_url(
    handler, outcome, recorded: Recorded, monkeypatch
):
    monkeypatch.setattr(brain_module, "MAX_HEALTH_BYTES", 100)

    with _client(handler) as client, pytest.raises(BrainError):
        client.health()

    requests = [tags for name, _, tags in recorded if name == "catalog_brain.requests"]
    assert requests == [{"endpoint": "health", "outcome": outcome}]
    assert outcome in LABEL_VALUES["brain_outcome"]
    assert "brain.test" not in repr(recorded) and "/v1" not in repr(recorded)


def test_requests_outside_the_sweep_are_not_counted(recorded: Recorded):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"labels": []})

    with _client(handler) as client:
        client.labels()

    assert recorded == []


def test_a_failing_recorder_never_changes_the_answer(monkeypatch):
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("metrics are down")

    monkeypatch.setattr("crate.metrics.record", broken)

    with _client(_health_ok) as client:
        assert client.health() == "2026-12-05"
    with _client(_status(503)) as client, pytest.raises(BrainError) as error:
        client.health()
    assert error.value.code == "http_status"


# --- the sweep --------------------------------------------------------------


SUMMARY = {"found": 7, "not_found": 2, "mismatch": 0, "pending": 1, "error": 3}
STATES = {"found": 40, "not_found": 5, "mismatch": 1, "pending": 1, "error": 3}


def test_sweep_records_states_and_catalog_age():
    samples = metrics.sweep_samples(SUMMARY, STATES, version="2026-12-04-2", now=NOW)

    swept = {t["state"]: v for n, v, t in samples if n == "catalog_brain.sweep.artists"}
    assert swept == {"found": 7, "not_found": 2, "pending": 1, "error": 3}
    held = {t["state"]: v for n, v, t in samples if n == "catalog_brain.artists"}
    assert held == {key: float(value) for key, value in STATES.items()}
    by_name = {n: v for n, v, _ in samples if n.startswith("catalog_brain.catalog")}
    assert by_name == {"catalog_brain.catalog.age": 2.5 * 86400}
    stamps = [v for n, v, _ in samples if n == "catalog_brain.last_sweep.timestamp"]
    assert stamps == [NOW.timestamp()]
    for name, _value, tags in samples:
        assert canonical_metric(name, tags).normalized_labels == 0


def test_an_undated_version_has_no_age():
    samples = metrics.sweep_samples(SUMMARY, STATES, version="first", now=NOW)

    assert not any(name == "catalog_brain.catalog.age" for name, _, _ in samples)


def test_recording_goes_through_the_catalogue(recorded: Recorded):
    samples = metrics.record_sweep_metrics(
        SUMMARY, STATES, version="2026-12-04", now=NOW
    )

    assert recorded == samples
    assert len(samples) == 4 + 5 + 1 + 1


def test_a_failing_recorder_never_breaks_a_sweep(monkeypatch):
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("metrics are down")

    monkeypatch.setattr("crate.metrics.record", broken)

    metrics.record_sweep_metrics(SUMMARY, STATES, version="2026-12-04", now=NOW)


@pg_only
def test_an_unchanged_refresh_still_records_the_state_gauges(
    pg_db,
    service: FakeService,  # noqa: F811
    recorded: Recorded,
) -> None:
    # The usual day: same version, nothing outstanding. A gauge recorded only after a
    # sweep is gone after a restart and stays empty until the next catalog version.
    _artists(2)
    _set_last_version("2026-12-05")

    result = tasks._handle_refresh_catalog_facets("task-1", {}, {})

    assert result["status"] == "unchanged"
    held = {t["state"]: v for n, v, t in recorded if n == "catalog_brain.artists"}
    assert set(held) == set(metrics.STATES)
    assert not any(n == "catalog_brain.last_sweep.timestamp" for n, _, _ in recorded)


@pg_only
def test_a_refresh_records_what_it_swept(
    pg_db,
    service: FakeService,  # noqa: F811
    recorded: Recorded,
) -> None:
    artist = _artists(1)[0]
    service.facets = {artist["mbid"]: [_facet("origin", "Irun")]}
    _set_last_version("2026-12-01")

    result = tasks._handle_refresh_catalog_facets("task-1", {}, {})

    assert result["status"] == "completed"
    swept = {
        tags["state"]: value
        for name, value, tags in recorded
        if name == "catalog_brain.sweep.artists"
    }
    assert swept == {"found": 1}
    held = {
        tags["state"]: value
        for name, value, tags in recorded
        if name == "catalog_brain.artists"
    }
    assert held["found"] == 1
    assert any(name == "catalog_brain.last_sweep.timestamp" for name, _, _ in recorded)
    assert any(name == "catalog_brain.catalog.age" for name, _, _ in recorded)
    requests = [tags for name, _, tags in recorded if name == "catalog_brain.requests"]
    assert {"endpoint": "health", "outcome": "ok"} in requests
    assert {"endpoint": "artists_batch", "outcome": "ok"} in requests


@pg_only
def test_a_refresh_with_nothing_to_do_records_no_sweep(
    pg_db,
    service: FakeService,  # noqa: F811
    recorded: Recorded,
) -> None:
    _artists(1)
    _set_last_version("2026-12-05")

    result = tasks._handle_refresh_catalog_facets("task-1", {}, {})

    assert result["status"] == "unchanged"
    assert not any(name.startswith("catalog_brain.sweep") for name, _, _ in recorded)
    assert not any(
        name == "catalog_brain.last_sweep.timestamp" for name, _, _ in recorded
    )
