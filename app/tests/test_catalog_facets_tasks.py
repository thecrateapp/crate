"""Catalog facet tasks: the sweep, the daily refresh and the enrichment step.

The catalog service is an `httpx.MockTransport` that answers `/v1/health` and
`/v1/artists/batch` in the real shape. Sweeps run against PostgreSQL (`pg_db`).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any
from uuid import uuid4

import httpx
import pytest
from crate.catalog_brain.client import BrainClient
from crate.db.tx import transaction_scope
from crate.worker_handlers import RUN_AGAIN_AFTER_KEY
from crate.worker_handlers import catalog_facets as tasks
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

pg_only = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

VERSION = "2026-12-05"


class FakeService:
    """The catalog service: a version, facet values per MBID, failures."""

    def __init__(
        self,
        facets: dict[str, list[dict[str, Any]]] | None = None,
        *,
        version: str = VERSION,
        health_status: int = 200,
        versions: dict[int, str] | None = None,
    ) -> None:
        self.facets = facets or {}
        self.version = version
        self.health_status = health_status
        self.versions = versions or {}
        # Batch call index -> HTTP status of a failed answer.
        self.fail_status: dict[int, int] = {}
        # MBIDs answered without `meta.facet_values` (facet tables absent).
        self.no_facet_data: set[str] = set()
        self.health_calls = 0
        self.batches: list[list[dict[str, str]]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/health":
            self.health_calls += 1
            if self.health_status != 200:
                return httpx.Response(self.health_status, text="down")
            return httpx.Response(200, json={"catalog_version": self.version})
        assert request.url.path == "/v1/artists/batch"
        items = json.loads(request.content)["items"]
        call = len(self.batches)
        self.batches.append(items)
        if call in self.fail_status:
            return httpx.Response(self.fail_status[call], text="synthetic failure")
        return httpx.Response(
            200,
            json={
                "catalog_version": self.versions.get(call, self.version),
                "results": [
                    {
                        "id": item["id"],
                        "status": "found",
                        "name_match": True,
                        "profile": {"name": item["name"]},
                        "meta": (
                            {}
                            if item["id"] in self.no_facet_data
                            else {"facet_values": self.facets.get(item["id"], [])}
                        ),
                    }
                    for item in items
                ],
            },
        )

    def client(self) -> BrainClient:
        return BrainClient(
            "http://brain.test", transport=httpx.MockTransport(self.handler)
        )


def _facet(dimension: str, name: str, confidence: str = "high") -> dict[str, Any]:
    return {
        "dimension": dimension,
        "slug": name.lower(),
        "name": name,
        "confidence": confidence,
        "sources": ["mb"],
    }


@pytest.fixture
def service(monkeypatch) -> FakeService:
    fake = FakeService()
    monkeypatch.setattr(tasks, "brain_client", fake.client)
    monkeypatch.setattr(tasks, "is_cancelled", lambda _task_id: False)
    monkeypatch.setattr(tasks, "emit_progress", lambda *args, **kwargs: None)
    return fake


def _artists(count: int) -> list[dict[str, Any]]:
    tag = uuid4().hex[:8]
    with transaction_scope() as session:
        rows = session.execute(
            text("""
                INSERT INTO library_artists (name, slug, mbid)
                SELECT 'Task Artist ' || :tag || ' ' || g,
                       'task-' || :tag || '-' || g,
                       'mbid-' || :tag || '-' || lpad(g::text, 4, '0')
                FROM generate_series(1, :count) AS g
                RETURNING id, name, mbid
            """),
            {"tag": tag, "count": count},
        ).mappings()
        return sorted((dict(row) for row in rows), key=lambda row: row["id"])


def _rows(artist_id: int) -> list[tuple[str, str]]:
    from crate.db.queries.catalog_facets import catalog_rows

    return [
        (row["dimension"], row["slug"])
        for row in catalog_rows([artist_id]).get(artist_id, [])
    ]


def _last_version() -> str | None:
    from crate.db.cache_settings import get_setting

    return get_setting(tasks.LAST_VERSION_KEY)


def _set_last_version(version: str) -> None:
    from crate.db.cache_settings import set_setting

    set_setting(tasks.LAST_VERSION_KEY, version)


def _set_mode(trigger: str, mode: str) -> None:
    from crate.db.cache_settings import set_setting

    set_setting(f"catalog_facets.mode.{trigger}", mode)


def _batches() -> list[dict[str, Any]]:
    with transaction_scope() as session:
        rows = session.execute(
            text(
                "SELECT kind, mode, status, catalog_version FROM catalog_facet_batches"
            )
        ).mappings()
        return [dict(row) for row in rows]


def _asked(fake: FakeService) -> list[str]:
    return [item["id"] for batch in fake.batches for item in batch]


# --- refresh ----------------------------------------------------------------


@pg_only
def test_refresh_skips_when_version_unchanged_and_nothing_pending(
    pg_db, service: FakeService
) -> None:
    _artists(2)
    _set_last_version(VERSION)

    result = tasks._handle_refresh_catalog_facets("task-1", {}, {})

    assert result["status"] == "unchanged"
    assert result["catalog_version"] == VERSION
    assert service.health_calls == 1
    assert service.batches == []
    assert _batches() == []


@pg_only
def test_refresh_runs_when_version_changes(pg_db, service: FakeService) -> None:
    artist = _artists(1)[0]
    service.facets = {artist["mbid"]: [_facet("origin", "Irun")]}
    _set_last_version("2026-12-01")

    result = tasks._handle_refresh_catalog_facets("task-1", {}, {})

    assert result["status"] == "completed"
    assert result["mode"] == "auto"
    assert result["advanced_version"] == VERSION
    assert _asked(service) == [artist["mbid"]]
    assert _rows(artist["id"]) == [("origin", "irun")]
    assert _batches() == [
        {
            "kind": "refresh",
            "mode": "auto",
            "status": "applied",
            "catalog_version": VERSION,
        }
    ]
    assert _last_version() == VERSION


@pg_only
def test_refresh_runs_the_first_time(pg_db, service: FakeService) -> None:
    artist = _artists(1)[0]

    result = tasks._handle_refresh_catalog_facets("task-1", {}, {})

    assert result["status"] == "completed"
    assert _asked(service) == [artist["mbid"]]
    assert _last_version() == VERSION


@pg_only
@pytest.mark.parametrize("status", ["pending", "error"])
def test_refresh_runs_when_lookups_are_pending_or_failed(
    pg_db, service: FakeService, status: str
) -> None:
    from crate.db.repositories.catalog_facets import set_state

    artist = _artists(1)[0]
    set_state(
        artist["id"], status, catalog_version=None, name_match=None, error_code="x"
    )
    _set_last_version(VERSION)

    result = tasks._handle_refresh_catalog_facets("task-1", {}, {})

    assert result["status"] == "completed"
    assert _asked(service) == [artist["mbid"]]


@pg_only
def test_refresh_in_review_mode_previews_and_advances(
    pg_db, service: FakeService
) -> None:
    artist = _artists(1)[0]
    service.facets = {artist["mbid"]: [_facet("origin", "Irun")]}
    _set_mode("refresh", "review")

    result = tasks._handle_refresh_catalog_facets("task-1", {}, {})

    assert result["mode"] == "review"
    assert _rows(artist["id"]) == []
    assert [batch["status"] for batch in _batches()] == ["previewed"]
    assert _last_version() == VERSION


@pg_only
def test_refresh_ends_quietly_when_the_catalog_is_unreachable(
    pg_db, service: FakeService
) -> None:
    from crate.db.queries.catalog_facets import status_counts

    _artists(1)
    service.health_status = 503
    _set_last_version("2026-12-01")

    result = tasks._handle_refresh_catalog_facets("task-1", {}, {})

    assert result == {"status": "unavailable", "reason": "http_status"}
    assert service.batches == []
    assert sum(status_counts()["states"].values()) == 0
    assert _last_version() == "2026-12-01"


def test_refresh_skips_without_a_catalog(monkeypatch) -> None:
    monkeypatch.setattr(tasks, "brain_client", lambda: None)
    monkeypatch.setattr(tasks, "is_cancelled", lambda _task_id: False)
    monkeypatch.setattr(tasks, "_older_sweep_running", lambda _task_id: False)

    assert tasks._handle_refresh_catalog_facets("task-1", {}, {}) == {
        "status": "skipped",
        "reason": "not_configured",
    }


def _unusable_url(*_args: object, **_kwargs: object) -> None:
    # What `httpx.Client(base_url=...)` raises for a URL it cannot use.
    raise httpx.InvalidURL("Invalid IDNA hostname")


@pytest.mark.parametrize(
    "run",
    [
        lambda: tasks._handle_refresh_catalog_facets("task-1", {}, {}),
        lambda: tasks._handle_sync_catalog_artist_facets(
            "task-1", {"mode": "apply"}, {}
        ),
        lambda: tasks._handle_sync_catalog_artist_facets(
            "task-1", {"mode": "preview", "artist_ids": [7]}, {}
        ),
    ],
)
def test_a_url_the_client_refuses_counts_as_not_configured(monkeypatch, run) -> None:
    monkeypatch.setattr(tasks, "brain_client", _unusable_url)
    monkeypatch.setattr(tasks, "is_cancelled", lambda _task_id: False)
    monkeypatch.setattr(tasks, "_older_sweep_running", lambda _task_id: False)

    assert run() == {"status": "skipped", "reason": "not_configured"}


def test_catalog_configured_is_false_for_a_url_the_client_refuses(
    monkeypatch,
) -> None:
    monkeypatch.setattr(tasks, "brain_client", _unusable_url)

    assert tasks.catalog_configured() is False


# --- sync -------------------------------------------------------------------


@pg_only
def test_apply_sync_advances_last_version(pg_db, service: FakeService) -> None:
    artists = _artists(2)
    service.facets = {artists[0]["mbid"]: [_facet("label", "SST")]}

    result = tasks._handle_sync_catalog_artist_facets("task-1", {"mode": "apply"}, {})

    assert result["status"] == "completed"
    assert result["mode"] == "auto"
    assert result["sweep"]["processed"] == 2
    assert sorted(_asked(service)) == sorted(a["mbid"] for a in artists)
    assert _rows(artists[0]["id"]) == [("label", "sst")]
    assert [b["kind"] for b in _batches()] == ["sweep"]
    assert _last_version() == VERSION
    # The sweep's per-artist error count must not read as a failed task.
    assert "error" not in result


@pg_only
def test_preview_sync_does_not_advance_last_version(
    pg_db, service: FakeService
) -> None:
    artist = _artists(1)[0]
    service.facets = {artist["mbid"]: [_facet("label", "SST")]}

    result = tasks._handle_sync_catalog_artist_facets("task-1", {"mode": "preview"}, {})

    assert result["mode"] == "review"
    assert result["advanced_version"] is None
    assert _rows(artist["id"]) == []
    assert [b["status"] for b in _batches()] == ["previewed"]
    assert _last_version() is None


@pg_only
def test_sync_restricted_to_artist_ids_does_not_advance(
    pg_db, service: FakeService
) -> None:
    artists = _artists(3)
    service.facets = {artists[1]["mbid"]: [_facet("origin", "Irun")]}

    result = tasks._handle_sync_catalog_artist_facets(
        "task-1",
        {"mode": "apply", "artist_ids": [artists[1]["id"]], "kind": "enrichment"},
        {},
    )

    assert result["status"] == "completed"
    assert _asked(service) == [artists[1]["mbid"]]
    assert _rows(artists[1]["id"]) == [("origin", "irun")]
    assert [b["kind"] for b in _batches()] == ["enrichment"]
    assert _last_version() is None


@pg_only
def test_artists_by_ids_reads_only_those_artists(pg_db) -> None:
    from crate.db.queries.catalog_facets import artists_by_ids

    artists = _artists(3)
    wanted = [artists[2]["id"], artists[0]["id"], artists[0]["id"], 10**9]

    assert artists_by_ids(wanted) == [artists[0], artists[2]]
    assert artists_by_ids([]) == []


@pg_only
def test_sync_loads_the_whole_library_in_pages(
    pg_db, service: FakeService, monkeypatch
) -> None:
    monkeypatch.setattr(tasks, "_ARTIST_PAGE", 2)
    artists = _artists(5)

    tasks._handle_sync_catalog_artist_facets("task-1", {"mode": "preview"}, {})

    assert sorted(_asked(service)) == sorted(a["mbid"] for a in artists)


@pg_only
def test_handler_polls_cancellation(pg_db, service: FakeService, monkeypatch) -> None:
    _artists(201)
    checks: list[str] = []

    def cancelled(task_id: str) -> bool:
        checks.append(task_id)
        # The start check and the first block pass; the second block stops.
        return len(checks) > 2

    monkeypatch.setattr(tasks, "is_cancelled", cancelled)

    result = tasks._handle_sync_catalog_artist_facets("task-9", {"mode": "apply"}, {})

    assert checks == ["task-9"] * 3
    assert result["status"] == "cancelled"
    assert result["sweep"]["stopped"] is True
    assert len(service.batches) == 1
    assert _last_version() is None


def test_sync_cancelled_before_start_does_nothing(monkeypatch) -> None:
    monkeypatch.setattr(tasks, "is_cancelled", lambda _task_id: True)
    monkeypatch.setattr(
        tasks, "brain_client", lambda: pytest.fail("the catalog was asked")
    )

    assert tasks._handle_sync_catalog_artist_facets(
        "task-1", {"mode": "apply"}, {}
    ) == {"status": "cancelled"}


@pg_only
def test_mixed_catalog_versions_do_not_advance(pg_db, service: FakeService) -> None:
    _artists(201)
    service.versions = {1: "2026-12-06"}

    result = tasks._handle_sync_catalog_artist_facets("task-1", {"mode": "apply"}, {})

    assert result["sweep"]["catalog_versions"] == [VERSION, "2026-12-06"]
    assert result["advanced_version"] is None
    assert _last_version() is None


@pg_only
def test_older_catalog_is_swept_in_review_mode(pg_db, service: FakeService) -> None:
    artist = _artists(1)[0]
    service.version = "2026-12-05-2"
    service.facets = {artist["mbid"]: [_facet("origin", "Irun")]}
    tasks._handle_sync_catalog_artist_facets("task-0", {"mode": "apply"}, {})
    assert _rows(artist["id"]) == [("origin", "irun")]
    assert _last_version() == "2026-12-05-2"
    # The older catalog has no facets for the artist: applied, it would wipe them.
    service.version = "2026-12-04"
    service.facets = {}

    result = tasks._handle_sync_catalog_artist_facets("task-1", {"mode": "apply"}, {})

    assert result["downgraded"] is True
    assert result["mode"] == "review"
    assert _rows(artist["id"]) == [("origin", "irun")]
    assert [
        b["status"] for b in _batches() if b["catalog_version"] == "2026-12-04"
    ] == ["previewed"]
    assert _last_version() == "2026-12-05-2"


@pg_only
def test_older_catalog_preview_does_not_supersede_the_newer_one(
    pg_db, service: FakeService
) -> None:
    """A rolled-back catalog's preview is quarantined: it must not close the
    preview of the newer catalog, or that plan would be lost once the catalog
    comes back (same version: only outstanding artists are swept)."""
    artist = _artists(1)[0]
    _set_mode("refresh", "review")
    service.version = "2026-12-05-2"
    service.facets = {artist["mbid"]: [_facet("origin", "Irun")]}
    newer = tasks._handle_refresh_catalog_facets("task-1", {}, {})
    assert newer["advanced_version"] == "2026-12-05-2"
    service.version = "2026-12-04"
    service.facets = {artist["mbid"]: [_facet("label", "SST")]}

    older = tasks._handle_refresh_catalog_facets("task-2", {}, {})

    assert older["sweep"]["batch_status"] == "previewed"
    statuses = {b["catalog_version"]: b["status"] for b in _batches()}
    assert statuses == {"2026-12-05-2": "previewed", "2026-12-04": "previewed"}
    from crate.db.queries.catalog_facets import batch_changes

    assert [
        (row["dimension"], row["slug"])
        for row in batch_changes(newer["sweep"]["batch_id"], 10, 0)
    ] == [("origin", "irun")]


@pg_only
def test_review_refresh_of_an_older_catalog_keeps_last_version(
    pg_db, service: FakeService
) -> None:
    _artists(1)
    _set_last_version("2026-12-05-2")
    _set_mode("refresh", "review")
    service.version = "2026-12-04"

    result = tasks._handle_refresh_catalog_facets("task-1", {}, {})

    assert result["status"] == "completed"
    assert result["downgraded"] is False
    assert result["advanced_version"] is None
    assert _last_version() == "2026-12-05-2"


@pg_only
def test_held_rollback_is_previewed_once(pg_db, service: FakeService) -> None:
    artist = _artists(1)[0]
    service.version = "2026-12-05-2"
    service.facets = {artist["mbid"]: [_facet("origin", "Irun")]}
    tasks._handle_sync_catalog_artist_facets("task-0", {"mode": "apply"}, {})
    # Rolled back to a catalog without the artist's facets.
    service.version = "2026-12-04"
    service.facets = {}

    first = tasks._handle_refresh_catalog_facets("task-1", {}, {})
    asked = len(service.batches)
    second = tasks._handle_refresh_catalog_facets("task-2", {}, {})

    assert first["status"] == "completed"
    assert first["downgraded"] is True
    assert second == {
        "status": "held",
        "catalog_version": "2026-12-04",
        "last_version": "2026-12-05-2",
    }
    assert len(service.batches) == asked
    previewed = [b for b in _batches() if b["status"] == "previewed"]
    assert [b["catalog_version"] for b in previewed] == ["2026-12-04"]
    assert _rows(artist["id"]) == [("origin", "irun")]

    # A newer catalog is swept and applied as usual.
    service.version = "2026-12-06"
    service.facets = {artist["mbid"]: [_facet("origin", "Hondarribia")]}

    third = tasks._handle_refresh_catalog_facets("task-3", {}, {})

    assert third["status"] == "completed"
    assert third["advanced_version"] == "2026-12-06"
    assert _rows(artist["id"]) == [("origin", "hondarribia")]
    assert _last_version() == "2026-12-06"


@pg_only
def test_previewed_batch_exists_reads_only_previewed_batches(pg_db) -> None:
    from crate.db.queries.catalog_facets import previewed_batch_exists
    from crate.db.repositories.catalog_facets import create_batch

    assert previewed_batch_exists("2026-12-04") is False
    create_batch("refresh", "review", "2026-12-04")
    with transaction_scope() as session:
        session.execute(
            text("""
                INSERT INTO catalog_facet_batches (kind, mode, status, catalog_version)
                VALUES ('sweep', 'auto', 'applied', '2026-12-03')
            """)
        )

    assert previewed_batch_exists("2026-12-04") is True
    assert previewed_batch_exists("2026-12-03") is False


@pg_only
def test_refresh_sweeps_only_outstanding_artists_when_version_is_unchanged(
    pg_db, service: FakeService
) -> None:
    from crate.db.repositories.catalog_facets import set_state

    artists = _artists(5)
    for artist, status in ((artists[1], "pending"), (artists[3], "error")):
        set_state(
            artist["id"], status, catalog_version=None, name_match=None, error_code="x"
        )
    _set_last_version(VERSION)
    _set_mode("refresh", "review")
    service.facets = {
        artist["mbid"]: [_facet("origin", "Irun")]
        for artist in (artists[0], artists[3])
    }

    result = tasks._handle_refresh_catalog_facets("task-1", {}, {})

    assert result["status"] == "completed"
    assert result["advanced_version"] is None
    assert sorted(_asked(service)) == sorted(artists[i]["mbid"] for i in (1, 3))
    # Only the outstanding artist's value is previewed, nothing for artists[0].
    assert len(_batches()) == 1
    assert _last_version() == VERSION

    service.batches.clear()
    assert tasks._handle_refresh_catalog_facets("task-2", {}, {}) == {
        "status": "unchanged",
        "catalog_version": VERSION,
    }
    assert service.batches == []

    service.version = "2026-12-06"
    tasks._handle_refresh_catalog_facets("task-3", {}, {})

    assert sorted(_asked(service)) == sorted(a["mbid"] for a in artists)


@pg_only
def test_failed_block_still_advances_and_the_refresh_retries_it(
    pg_db, service: FakeService
) -> None:
    from crate.db.queries.catalog_facets import states

    artists = _artists(201)
    service.fail_status = {1: 503}

    result = tasks._handle_sync_catalog_artist_facets("task-1", {"mode": "apply"}, {})

    assert result["status"] == "completed"
    assert result["sweep"]["pending"] == 1
    assert _last_version() == VERSION
    pending = [row["artist_id"] for row in states("pending", 10, 0)]
    assert pending == [artists[200]["id"]]

    service.fail_status = {}
    service.batches.clear()
    retry = tasks._handle_refresh_catalog_facets("task-2", {}, {})

    assert retry["status"] == "completed"
    assert _asked(service) == [artists[200]["mbid"]]
    assert states("pending", 10, 0) == []


@pg_only
def test_catalog_without_facet_data_removes_nothing_and_does_not_advance(
    pg_db, service: FakeService
) -> None:
    """A catalog build published without its facet tables answers every
    artist found but without facet data: nothing is removed, the artists are
    marked `error` (`no_facet_data`) and `last_version` stays, so the next
    refresh sweeps the library again (a full sweep per day until the catalog
    has facets again)."""
    from crate.db.queries.catalog_facets import states

    artists = _artists(2)
    service.facets = {artist["mbid"]: [_facet("origin", "Irun")] for artist in artists}
    assert (
        tasks._handle_sync_catalog_artist_facets("t-1", {"mode": "apply"}, {})[
            "advanced_version"
        ]
        == VERSION
    )
    service.version = "2026-12-20"
    service.no_facet_data = {artist["mbid"] for artist in artists}

    result = tasks._handle_refresh_catalog_facets("t-2", {}, {})

    assert result["status"] == "completed"
    assert result["advanced_version"] is None
    assert result["sweep"]["no_facet_data"] == 2
    assert _last_version() == VERSION
    assert [_rows(artist["id"]) for artist in artists] == [[("origin", "irun")]] * 2
    errors = states("error", 10, 0)
    assert sorted(row["artist_id"] for row in errors) == [a["id"] for a in artists]
    assert {row["error_code"] for row in errors} == {"no_facet_data"}

    # Once the facets are back, the next refresh sweeps and advances.
    service.no_facet_data = set()
    again = tasks._handle_refresh_catalog_facets("t-3", {}, {})
    assert again["advanced_version"] == "2026-12-20"
    assert states("error", 10, 0) == []


@pg_only
def test_targeted_sync_marks_pending_when_health_fails(
    pg_db, service: FakeService
) -> None:
    from crate.db.queries.catalog_facets import states

    artist = _artists(1)[0]
    service.health_status = 503

    result = tasks._handle_sync_catalog_artist_facets(
        "task-1", {"mode": "apply", "artist_ids": [artist["id"]]}, {}
    )

    assert result == {"status": "unavailable", "reason": "http_status"}
    assert service.batches == []
    assert [row["artist_id"] for row in states("pending", 10, 0)] == [artist["id"]]


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"mode": "auto"},
        {"mode": "apply", "artist_ids": []},
        {"mode": "apply", "artist_ids": ["7"]},
        {"mode": "apply", "artist_ids": [True]},
        {"mode": "apply", "artist_ids": 7},
        {"mode": "apply", "kind": "refresh"},
    ],
)
def test_sync_rejects_invalid_params(monkeypatch, params: dict) -> None:
    monkeypatch.setattr(
        tasks, "brain_client", lambda: pytest.fail("the catalog was asked")
    )

    result = tasks._handle_sync_catalog_artist_facets("task-1", params, {})

    assert result["status"] == "failed"
    assert result["error"]


def test_sweep_waits_for_an_older_one_without_sleeping(monkeypatch) -> None:
    rows = {
        "sync_catalog_artist_facets": [
            {"id": "older", "created_at": "2026-12-06T10:00:00+00:00"},
            {"id": "task-2", "created_at": "2026-12-06T10:05:00+00:00"},
        ],
        "refresh_catalog_facets": [],
    }
    monkeypatch.setattr(
        tasks, "list_tasks", lambda status, task_type, limit: rows[task_type]
    )
    by_id = {row["id"]: row for row in rows["sync_catalog_artist_facets"]}
    monkeypatch.setattr(tasks, "get_task", by_id.get)
    monkeypatch.setattr(tasks, "is_cancelled", lambda _task_id: False)
    monkeypatch.setattr(
        tasks, "brain_client", lambda: pytest.fail("the catalog was asked")
    )

    result = tasks._handle_sync_catalog_artist_facets("task-2", {"mode": "apply"}, {})

    assert result[RUN_AGAIN_AFTER_KEY] == tasks.WAIT_SECONDS
    # The older task does not wait for the newer one.
    assert tasks._older_sweep_running("older") is False


@pytest.mark.parametrize(
    ("new", "old", "lower"),
    [
        ("2026-12-04-2", "2026-12-05", True),
        ("2026-12-05", "2026-12-04-2", False),
        ("2026-12-05-2", "2026-12-05-10", True),
        ("2026-12-05-10", "2026-12-05-2", False),
        ("2026-12-05", "2026-12-05-1", True),
        ("2026-12-05", "2026-12-05", False),
        ("2026-12-05-b", "2026-12-05-a", False),
        ("2026-12-05-a", "2026-12-05-b", True),
    ],
)
def test_catalog_versions_sort_by_their_parts(new: str, old: str, lower: bool) -> None:
    assert tasks.version_sorts_lower(new, old) is lower


# --- scheduling -------------------------------------------------------------


def test_scheduled_only_with_url(monkeypatch) -> None:
    from crate.scheduler import DEFAULT_SCHEDULES, _scheduled_task_enabled

    assert DEFAULT_SCHEDULES["refresh_catalog_facets"] == 86400
    monkeypatch.delenv("CRATE_BRAIN_URL", raising=False)
    monkeypatch.setattr(
        "crate.catalog_brain.client.get_setting", lambda _key, default=None: default
    )
    assert _scheduled_task_enabled("refresh_catalog_facets") is False

    monkeypatch.setenv("CRATE_BRAIN_URL", "http://brain.test")
    assert _scheduled_task_enabled("refresh_catalog_facets") is True

    # Unreadable settings never schedule it.
    monkeypatch.delenv("CRATE_BRAIN_URL")

    def broken(_key: str, default: Any = None) -> Any:
        raise RuntimeError("settings unavailable")

    monkeypatch.setattr("crate.catalog_brain.client.get_setting", broken)
    assert _scheduled_task_enabled("refresh_catalog_facets") is False


# --- enrichment -------------------------------------------------------------


def _enrichment_step(
    monkeypatch, artist: dict[str, Any] | None, *, configured: bool = True
) -> tuple[dict, list[tuple]]:
    from crate.worker_handlers import enrichment

    queued: list[tuple] = []

    def create_task_dedup(
        task_type: str, params: dict, dedup_key: str = "", *, priority=None, **_kw
    ):
        queued.append((task_type, params, dedup_key, priority))
        return "child-1"

    monkeypatch.setattr(enrichment, "get_library_artist", lambda _name: artist)
    monkeypatch.setattr(enrichment, "emit_task_event", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "crate.db.repositories.tasks.create_task_dedup", create_task_dedup
    )
    monkeypatch.setattr(tasks, "catalog_configured", lambda: configured)
    result: dict = {"steps": {}}
    enrichment._process_new_content_catalog_facets("task-1", result, "Birds In Row")
    return result, queued


@pytest.mark.parametrize(
    ("policy_mode", "mode"), [("auto", "apply"), ("review", "preview")]
)
def test_enrichment_step_enqueues_deduplicated_task(
    monkeypatch, policy_mode: str, mode: str
) -> None:
    from crate.catalog_brain.policy import Policy

    monkeypatch.setattr(
        tasks,
        "load_policy",
        lambda: Policy(min_confidence={}, modes={"enrichment": policy_mode}),
    )

    result, queued = _enrichment_step(monkeypatch, {"id": 42, "mbid": "mbid-42"})

    assert queued == [
        (
            "sync_catalog_artist_facets",
            {"mode": mode, "artist_ids": [42], "kind": "enrichment"},
            "catalog-facets:42",
            # A follow-up of the enrichment pipeline.
            1,
        )
    ]
    assert result["steps"]["catalog_facets"] == "queued"


@pytest.mark.parametrize(
    ("artist", "configured", "step"),
    [
        (None, True, "no_artist"),
        ({"id": 42, "mbid": None}, True, "no_mbid"),
        ({"id": 42, "mbid": "mbid-42"}, False, "not_configured"),
    ],
)
def test_enrichment_step_skips_what_the_catalog_cannot_use(
    monkeypatch, artist: dict | None, configured: bool, step: str
) -> None:
    result, queued = _enrichment_step(monkeypatch, artist, configured=configured)

    assert queued == []
    assert result["steps"]["catalog_facets"] == step


def test_enrichment_step_failure_does_not_break_the_pipeline(monkeypatch) -> None:
    from crate.worker_handlers import enrichment

    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("database down")

    monkeypatch.setattr(enrichment, "get_library_artist", broken)
    result: dict = {"steps": {}}

    enrichment._process_new_content_catalog_facets("task-1", result, "Birds In Row")

    assert result["steps"]["catalog_facets"] == "failed"


def test_enrichment_pipeline_runs_the_catalog_step_after_artist_enrichment(
    monkeypatch, tmp_path
) -> None:
    from crate.worker_handlers import enrichment

    order: list[str] = []
    monkeypatch.setattr(enrichment, "get_library_artist", lambda _artist: None)
    monkeypatch.setattr(enrichment, "emit_progress", lambda *args, **kwargs: None)
    steps: Iterable[str] = (
        "_process_new_content_organize_folders",
        "_process_new_content_enrich_artist",
        "_process_new_content_catalog_facets",
        "_process_new_content_entities",
        "_process_new_content_album_mbids",
        "_process_new_content_bandcamp_urls",
        "_process_new_content_lyrics",
        "_process_new_content_audio_fingerprints",
        "_process_new_content_popularity",
        "_process_new_content_missing_covers",
        "_process_new_content_portable_metadata",
        "_process_new_content_update_artist_hash",
    )
    for step in steps:
        monkeypatch.setattr(
            enrichment, step, lambda *args, _step=step, **kwargs: order.append(_step)
        )
    monkeypatch.setattr(
        enrichment, "_process_new_content_album_genres", lambda *args, **kwargs: []
    )
    monkeypatch.setattr("requests.post", lambda *args, **kwargs: None)

    enrichment._process_new_content_inner(
        "task-1", {}, {"library_path": str(tmp_path)}, "Birds In Row", ""
    )

    assert order.index("_process_new_content_catalog_facets") == (
        order.index("_process_new_content_enrich_artist") + 1
    )
    assert order.index("_process_new_content_entities") == (
        order.index("_process_new_content_catalog_facets") + 1
    )
