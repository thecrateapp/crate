"""Mirroring the catalog's featured labels and scenes in a background task.

The catalog is a bare `httpx.MockTransport`; the database is the test Postgres.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from crate.catalog_brain.client import BrainClient, BrainError
from crate.catalog_brain.registry_sync import build_entries
from crate.db.tx import transaction_scope
from crate.worker_handlers import catalog_registry as tasks
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

pg_only = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")
VERSION = "2026-12-05"


class FakeCatalog:
    """Answers the registry routes. `totals` are the cumulative album totals
    at `low`, `medium` and `high` or better."""

    def __init__(self) -> None:
        self.version = VERSION
        self.registry_hash: str | None = "hash-1"
        self.labels = [
            {
                "slug": "factory",
                "name": "Factory",
                "aliases": ["factory records"],
                "albums": {"original": 10, "reissue": 3, "undated": 1},
                "artists": 7,
            },
            {
                "slug": "mute",
                "name": "Mute",
                "aliases": [],
                "albums": {"original": 5, "reissue": 0, "undated": 0},
                "artists": 4,
            },
        ]
        self.scenes = [
            {
                "slug": "madchester",
                "name": "Madchester",
                "first_year": None,
                "last_year": None,
                "artists": 40,
            },
            {
                "slug": "baggy",
                "name": "Baggy",
                "first_year": 1988,
                "last_year": 1992,
                "artists": 12,
            },
            {
                "slug": "shoegaze-tag",
                "name": "Shoegaze Tag",
                "first_year": None,
                "last_year": None,
                "artists": 3,
            },
        ]
        self.totals = {"low": 10, "medium": 7, "high": 4}
        self.fail_on: str | None = None
        self.no_registry = False
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if self.fail_on and path == self.fail_on:
            return httpx.Response(503, text="synthetic failure")
        if path == "/v1/health":
            body: dict[str, Any] = {"catalog_version": self.version, "artists": 3}
            if self.registry_hash:
                body["registry_hash"] = self.registry_hash
            return httpx.Response(200, json=body)
        if self.no_registry and path in ("/v1/labels", "/v1/scenes"):
            key = "labels" if path.endswith("labels") else "scenes"
            return httpx.Response(200, json={"catalog_version": self.version, key: []})
        if path == "/v1/labels":
            return httpx.Response(
                200, json={"catalog_version": self.version, "labels": self.labels}
            )
        if path == "/v1/scenes":
            return httpx.Response(
                200, json={"catalog_version": self.version, "scenes": self.scenes}
            )
        parts = path.strip("/").split("/")
        if parts[:2] == ["v1", "labels"] and len(parts) == 3:
            label = next(item for item in self.labels if item["slug"] == parts[2])
            return httpx.Response(
                200,
                json={
                    "catalog_version": self.version,
                    "label": {**label, "mbids": ["m-" + parts[2]], "discogs_ids": [1]},
                },
            )
        if parts[:2] == ["v1", "labels"] and parts[3] == "albums":
            level = request.url.params["min_confidence"]
            return httpx.Response(
                200,
                json={
                    "catalog_version": self.version,
                    "total": self.totals[level],
                    "limit": 1,
                    "offset": 0,
                    "albums": [],
                },
            )
        if parts[:2] in (["v1", "labels"], ["v1", "scenes"]) and parts[3] == "artists":
            return httpx.Response(
                200,
                json={
                    "catalog_version": self.version,
                    "total": 1,
                    "limit": 10,
                    "offset": 0,
                    "artists": [
                        {
                            "id": f"artist-of-{parts[2]}",
                            "name": f"Artist of {parts[2]}",
                            "country": "GB",
                            "albums": 4,
                            "confidence": "high",
                        }
                    ],
                },
            )
        return httpx.Response(404, text="unexpected")

    def client(self) -> BrainClient:
        return BrainClient(
            "http://brain.test", transport=httpx.MockTransport(self.handler)
        )


@pytest.fixture
def catalog(monkeypatch) -> FakeCatalog:
    fake = FakeCatalog()
    monkeypatch.setattr(tasks, "_usable_client", fake.client)
    monkeypatch.setattr(tasks, "is_cancelled", lambda _task_id: False)
    monkeypatch.setattr(tasks, "emit_progress", lambda *args, **kwargs: None)
    return fake


@pytest.fixture(autouse=True)
def _clean_mirror(pg_db):
    def clean() -> None:
        with transaction_scope() as session:
            session.execute(text("DELETE FROM catalog_registry_entries"))
            session.execute(
                text("DELETE FROM settings WHERE key = 'catalog_registry.last_sync'")
            )

    clean()
    yield
    clean()


def _by_key(result) -> dict[tuple[str, str], dict[str, Any]]:
    return {(entry["kind"], entry["entry_key"]): entry for entry in result.entries}


def test_sync_builds_label_and_scene_entries_with_evidence() -> None:
    fake = FakeCatalog()
    with fake.client() as client:
        result = build_entries(client, should_stop=lambda: False)

    assert (result.status, result.catalog_version, result.registry_hash) == (
        "ok",
        VERSION,
        "hash-1",
    )
    entries = _by_key(result)
    factory = entries[("label", "factory")]
    assert factory["state"] == "published"
    assert factory["record"] == {
        "slug": "factory",
        "name": "Factory",
        "aliases": ["factory records"],
        "mbids": ["m-factory"],
        "discogs_ids": [1],
    }
    assert factory["evidence"]["albums"] == {"original": 10, "reissue": 3, "undated": 1}
    assert factory["evidence"]["artists"] == 7
    assert factory["evidence"]["top_artists"] == [
        {
            "id": "artist-of-factory",
            "name": "Artist of factory",
            "albums": 4,
            "confidence": "high",
        }
    ]
    baggy = entries[("scene", "baggy")]
    assert baggy["evidence"]["first_year"] == 1988
    assert baggy["evidence"]["top_artists"][0]["id"] == "artist-of-baggy"


def test_relations_by_confidence_from_cumulative_totals() -> None:
    fake = FakeCatalog()
    fake.totals = {"low": 10, "medium": 7, "high": 4}
    with fake.client() as client:
        result = build_entries(client, should_stop=lambda: False)

    assert _by_key(result)[("label", "factory")]["evidence"]["relations"] == {
        "high": 4,
        "medium": 3,
        "low": 3,
    }


def test_fixed_scenes_marked() -> None:
    fake = FakeCatalog()
    with fake.client() as client:
        result = build_entries(client, should_stop=lambda: False)

    marks = {
        key[1]: entry["mark"]
        for key, entry in _by_key(result).items()
        if key[0] == "scene"
    }
    assert marks == {
        "madchester": "fixed",
        "baggy": "reviewed",
        "shoegaze-tag": "tag_only",
    }


def test_old_catalog_is_unsupported_without_entries() -> None:
    fake = FakeCatalog()
    fake.no_registry = True
    with fake.client() as client:
        result = build_entries(client, should_stop=lambda: False)

    assert result.status == "unsupported"
    assert result.entries == []


def test_a_catalog_that_changes_version_midway_is_an_error() -> None:
    fake = FakeCatalog()
    answered = {"health": 0}
    original = fake.handler

    def swapping(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/health":
            answered["health"] += 1
            if answered["health"] > 1:
                fake.version = "2026-12-06"
        return original(request)

    with (
        BrainClient(
            "http://brain.test", transport=httpx.MockTransport(swapping)
        ) as client,
        pytest.raises(BrainError) as caught,
    ):
        build_entries(client, should_stop=lambda: False)

    assert caught.value.code == "bad_response"


@pg_only
def test_sync_stores_entries_and_the_sync_state(catalog: FakeCatalog) -> None:
    from crate.db.queries.catalog_registry import current_version, entries, last_sync

    result = tasks._handle_sync_catalog_registry("t1", {}, {})

    assert result["status"] == "completed"
    assert current_version() == VERSION
    assert entries("label", catalog_version=VERSION, limit=10, offset=0)["total"] == 2
    assert entries("scene", catalog_version=VERSION, limit=10, offset=0)["total"] == 3
    state = last_sync()
    assert state is not None
    assert state["status"] == "ok"
    assert state["registry_hash"] == "hash-1"
    assert state["counts"] == {"labels": 2, "scenes": 3}


@pg_only
def test_error_midway_keeps_previous_version_rows(catalog: FakeCatalog) -> None:
    from crate.db.queries.catalog_registry import current_version, entries, last_sync

    tasks._handle_sync_catalog_registry("t1", {}, {})
    catalog.version = "2026-12-06"
    catalog.fail_on = "/v1/labels/mute"

    result = tasks._handle_sync_catalog_registry("t2", {}, {})

    assert result == {"status": "error", "reason": "http_status"}
    assert current_version() == VERSION
    assert entries("label", catalog_version=VERSION, limit=10, offset=0)["total"] == 2
    assert (
        entries("label", catalog_version="2026-12-06", limit=10, offset=0)["total"] == 0
    )
    state = last_sync()
    assert state is not None
    assert (state["status"], state["error_code"]) == ("error", "http_status")


@pg_only
def test_old_catalog_marks_unsupported_and_keeps_rows(catalog: FakeCatalog) -> None:
    from crate.db.queries.catalog_registry import current_version, entries, last_sync

    tasks._handle_sync_catalog_registry("t1", {}, {})
    catalog.version = "2026-12-06"
    catalog.no_registry = True

    result = tasks._handle_sync_catalog_registry("t2", {}, {})

    assert result["status"] == "unsupported"
    assert current_version() == VERSION
    assert entries("label", catalog_version=VERSION, limit=10, offset=0)["total"] == 2
    state = last_sync()
    assert state is not None
    assert state["status"] == "unsupported"
    assert state["attempted_version"] == "2026-12-06"


@pg_only
def test_unconfigured_records_state_without_calls(monkeypatch) -> None:
    from crate.db.queries.catalog_registry import last_sync

    monkeypatch.setattr(tasks, "_usable_client", lambda: None)
    monkeypatch.setattr(tasks, "is_cancelled", lambda _task_id: False)

    result = tasks._handle_sync_catalog_registry("t1", {}, {})

    assert result == {"status": "skipped", "reason": "not_configured"}
    state = last_sync()
    assert state is not None and state["status"] == "unconfigured"


@pg_only
def test_cancellation_stops_without_replacing(
    catalog: FakeCatalog, monkeypatch
) -> None:
    from crate.db.queries.catalog_registry import current_version, entries

    tasks._handle_sync_catalog_registry("t1", {}, {})
    catalog.version = "2026-12-06"
    checks = {"n": 0}

    def cancelled(_task_id: str) -> bool:
        checks["n"] += 1
        return checks["n"] > 2

    monkeypatch.setattr(tasks, "is_cancelled", cancelled)

    result = tasks._handle_sync_catalog_registry("t2", {}, {})

    assert result["status"] == "cancelled"
    assert current_version() == VERSION
    assert (
        entries("label", catalog_version="2026-12-06", limit=10, offset=0)["total"] == 0
    )


@pg_only
def test_refresh_enqueues_registry_sync_on_new_version(monkeypatch) -> None:
    from crate.db.queries.catalog_registry import last_sync
    from crate.db.repositories.catalog_registry import record_sync
    from crate.worker_handlers import catalog_facets

    fake = FakeCatalog()
    queued: list[tuple[str, str]] = []

    def create_task_dedup(task_type, params=None, dedup_key="", *args, **kwargs):
        queued.append((task_type, dedup_key))
        return "task-id"

    monkeypatch.setattr(catalog_facets, "brain_client", fake.client)
    monkeypatch.setattr(catalog_facets, "is_cancelled", lambda _task_id: False)
    monkeypatch.setattr(catalog_facets, "emit_progress", lambda *args, **kwargs: None)
    monkeypatch.setattr(catalog_facets, "_older_sweep_running", lambda _task_id: False)
    monkeypatch.setattr(
        "crate.db.repositories.tasks.create_task_dedup", create_task_dedup
    )
    monkeypatch.setattr(catalog_facets, "_library_artists", list)

    assert last_sync() is None
    catalog_facets._handle_refresh_catalog_facets("t1", {}, {})
    assert ("sync_catalog_registry", "catalog-registry:sync") in queued

    # Already mirrored: the same version queues nothing.
    queued.clear()
    record_sync("ok", catalog_version=VERSION, registry_hash="hash-1")
    catalog_facets._handle_refresh_catalog_facets("t2", {}, {})
    assert queued == []
