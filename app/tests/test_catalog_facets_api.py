"""Admin API for the facets learned from the music catalog service.

Runs against PostgreSQL (`pg_db`) through the FastAPI client. The catalog
service is an `httpx.MockTransport`; sweeps are driven with `run_sweep`.
"""

from __future__ import annotations

import json
from functools import partial
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from crate.catalog_brain.client import BrainClient
from crate.db.tx import read_scope, transaction_scope
from tests.conftest import PG_AVAILABLE

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

BASE = "/api/admin/brain/artist-facets"
VERSION = "2026-12-05"
METADATA = "library.metadata.write"
SETTINGS = "settings.manage"


class FakeService:
    """The catalog service: a version and the facet values of each MBID."""

    def __init__(
        self,
        facets: dict[str, list[dict[str, Any]]] | None = None,
        *,
        health_status: int = 200,
    ) -> None:
        self.facets = facets or {}
        self.health_status = health_status
        self.calls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        if request.url.path == "/v1/health":
            if self.health_status != 200:
                return httpx.Response(self.health_status, text="down")
            return httpx.Response(200, json={"catalog_version": VERSION})
        items = json.loads(request.content)["items"]
        return httpx.Response(
            200,
            json={
                "catalog_version": VERSION,
                "results": [
                    {
                        "id": item["id"],
                        "status": "found",
                        "name_match": True,
                        "profile": {"name": item["name"]},
                        "meta": {"facet_values": self.facets.get(item["id"], [])},
                    }
                    for item in items
                ],
            },
        )

    def client(self, **_kwargs: Any) -> BrainClient:
        return BrainClient(
            "http://brain.test", transport=httpx.MockTransport(self.handler)
        )


def _facet(dimension: str, name: str, confidence: str = "high") -> dict[str, Any]:
    return {
        "dimension": dimension,
        "slug": name.lower().replace(" ", "-"),
        "name": name,
        "confidence": confidence,
        "sources": ["mb"],
    }


def _artist(name: str = "Catalog Api Artist", mbid: str | None = None) -> dict:
    mbid = mbid or str(uuid4())
    with transaction_scope() as session:
        artist_id = session.execute(
            text(
                "INSERT INTO library_artists (name, slug, mbid) "
                "VALUES (:name, :slug, :mbid) RETURNING id"
            ),
            {"name": name, "slug": uuid4().hex[:12], "mbid": mbid},
        ).scalar_one()
    return {"id": artist_id, "name": name, "mbid": mbid}


def _sweep(artist: dict, service: FakeService, mode: str = "review") -> dict:
    from crate.catalog_brain.engine import run_sweep

    return run_sweep([artist], service.client(), kind="sweep", mode=mode)


def _assigned(artist_id: int) -> set[tuple[str, str]]:
    with read_scope() as session:
        rows = session.execute(
            text(
                "SELECT dimension, slug FROM artist_facet_assignments "
                "WHERE artist_id = :id"
            ),
            {"id": artist_id},
        ).all()
    return {(str(dimension), str(slug)) for dimension, slug in rows}


@pytest.fixture
def api(pg_db, test_app, monkeypatch):
    """Client whose user holds the capabilities in `api.caps`."""
    from crate.api import catalog_facets as module
    from crate.db.repositories.tasks import create_task_dedup

    caps = {METADATA, SETTINGS}

    async def resolve_user(self, request):
        with read_scope() as session:
            uid = session.execute(text("SELECT min(id) FROM users")).scalar_one()
        return {"id": uid, "role": "user", "username": "catalog-admin"}

    monkeypatch.setattr("crate.api.auth.AuthMiddleware.resolve_user", resolve_user)
    monkeypatch.setattr(
        "crate.api.permissions.has_capability",
        lambda user, cap: bool(user) and cap in caps,
    )
    monkeypatch.setattr(
        module, "create_task_dedup", partial(create_task_dedup, dispatch=False)
    )
    monkeypatch.delenv("CRATE_BRAIN_URL", raising=False)
    test_app.caps = caps
    return test_app


@pytest.fixture
def service(api, monkeypatch) -> FakeService:
    from crate.api import catalog_facets as module

    fake = FakeService()
    monkeypatch.setattr(module, "brain_client", fake.client)
    return fake


# --- status ------------------------------------------------------------------


def test_status_never_asks_the_catalog(api, monkeypatch):
    # Reachability, version and coverage live in GET /api/admin/brain/status
    # (test_crate_brain_api.py); this payload is the artist facets' own.
    def no_network(*_args, **_kwargs):
        raise AssertionError("the catalog was asked")

    monkeypatch.setattr(BrainClient, "_call", no_network)
    monkeypatch.setenv("CRATE_BRAIN_URL", "http://brain.test")

    response = api.get(f"{BASE}/status")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "last_refresh": None,
        "counts": {},
        "pending": 0,
        "mismatches": 0,
        "not_found": 0,
        "errors": 0,
    }


def test_status_reports_counts_states_and_last_refresh(api, service):
    from crate.db.repositories import catalog_facets as repo
    from crate.db.repositories.tasks import create_task, update_task

    artist = _artist()
    service.facets[artist["mbid"]] = [
        _facet("origin", "Irun"),
        _facet("scene", "C86", "low"),
    ]
    _sweep(artist, service, mode="auto")
    other = _artist("Catalog Api Other")
    repo.set_state(other["id"], "mismatch", catalog_version=VERSION, name_match=False)
    task_id = create_task("refresh_catalog_facets", {}, dispatch=False)
    update_task(task_id, status="completed", result={"status": "unchanged"})

    body = api.get(f"{BASE}/status").json()

    assert body["last_refresh"] is not None
    # Inactive (low) rows are counted too.
    assert body["counts"] == {"origin": {"high": 1}, "scene": {"low": 1}}
    assert body["mismatches"] == 1
    assert body["pending"] == 0
    assert body["not_found"] == 0


def test_a_malformed_catalog_url_refuses_a_sweep(api, monkeypatch):
    # The status half of this check moved to test_crate_brain_api.py.
    monkeypatch.setenv("CRATE_BRAIN_URL", "http://x:abc")

    sweep = api.post(f"{BASE}/sweeps", json={"mode": "apply"})

    assert sweep.status_code == 409


# --- permissions ---------------------------------------------------------------

METADATA_ROUTES = [
    ("GET", f"{BASE}/status", None),
    ("POST", f"{BASE}/sweeps", {"mode": "preview"}),
    ("GET", f"{BASE}/batches", None),
    ("GET", f"{BASE}/batches/1", None),
    ("POST", f"{BASE}/batches/1/apply", None),
    ("POST", f"{BASE}/batches/1/undo", None),
    ("GET", f"{BASE}/review?status=mismatch", None),
    (
        "DELETE",
        f"{BASE}/rejections",
        {"artist_id": 1, "dimension": "origin", "slug": "irun"},
    ),
]
POLICY_ROUTES = [
    ("GET", f"{BASE}/policy", None),
    ("PUT", f"{BASE}/policy", {"modes": {"sweep": "review"}}),
]


@pytest.mark.parametrize(("method", "url", "body"), METADATA_ROUTES)
def test_routes_require_library_metadata_write(api, method, url, body):
    api.caps.clear()
    api.caps.add(SETTINGS)

    response = api.request(method, url, json=body)

    assert response.status_code == 403


@pytest.mark.parametrize(("method", "url", "body"), POLICY_ROUTES)
def test_policy_requires_settings_manage(api, method, url, body):
    from crate.catalog_brain.policy import load_policy

    api.caps.clear()
    api.caps.add(METADATA)

    response = api.request(method, url, json=body)

    assert response.status_code == 403
    assert load_policy().modes["sweep"] == "auto"


# --- policy ------------------------------------------------------------------


def test_policy_reads_the_stored_policy(api):
    body = api.get(f"{BASE}/policy").json()

    assert body == {
        "min_confidence": {
            "scene": "medium",
            "era": "medium",
            "origin": "medium",
            "label": "medium",
        },
        "modes": {"sweep": "auto", "refresh": "auto", "enrichment": "auto"},
    }


def test_policy_change_reevaluates_active(api, service):
    artist = _artist()
    service.facets[artist["mbid"]] = [
        _facet("origin", "Irun", "high"),
        _facet("scene", "C86", "medium"),
        _facet("era", "1990s", "low"),
    ]
    _sweep(artist, service, mode="auto")
    assert _assigned(artist["id"]) == {("origin", "irun"), ("scene", "c86")}

    response = api.put(
        f"{BASE}/policy",
        json={"min_confidence": {"scene": "high", "era": "low"}},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["min_confidence"]["scene"] == "high"
    assert body["min_confidence"]["era"] == "low"
    assert body["min_confidence"]["origin"] == "medium"
    assert body["modes"]["sweep"] == "auto"
    change = body["change"]
    assert change["turned_active"] == 1
    assert change["turned_inactive"] == 1
    assert _assigned(artist["id"]) == {("origin", "irun"), ("era", "1990s")}
    newest = api.get(f"{BASE}/batches").json()["items"][0]
    assert newest["id"] == change["batch_id"]
    assert newest["kind"] == "policy"
    assert newest["status"] == "applied"
    assert newest["summary"]["turned_inactive"] == 1

    # The same values again: nothing changed, no batch.
    again = api.put(f"{BASE}/policy", json={"min_confidence": {"scene": "high"}})
    assert again.json()["change"] is None
    assert api.get(f"{BASE}/batches").json()["items"][0]["id"] == change["batch_id"]

    # Only a mode: a policy batch too, with nothing turned.
    modes = api.put(f"{BASE}/policy", json={"modes": {"refresh": "review"}})
    assert modes.json()["modes"]["refresh"] == "review"
    assert modes.json()["min_confidence"]["scene"] == "high"
    mode_change = modes.json()["change"]
    assert mode_change["turned_active"] == mode_change["turned_inactive"] == 0
    newest = api.get(f"{BASE}/batches").json()["items"][0]
    assert newest["id"] == mode_change["batch_id"]
    assert newest["kind"] == "policy"
    assert newest["summary"]["modes"] == {
        "before": {"sweep": "auto", "refresh": "auto", "enrichment": "auto"},
        "after": {"sweep": "auto", "refresh": "review", "enrichment": "auto"},
    }
    assert "min_confidence" not in newest["summary"]


def _active_flags(artist_id: int) -> dict[str, bool]:
    from crate.db.queries.catalog_facets import catalog_rows

    rows = catalog_rows([artist_id]).get(artist_id, [])
    return {row["slug"]: row["active"] for row in rows}


def test_retrying_a_failed_policy_change_repairs_the_rows(api, service, monkeypatch):
    from crate.api import catalog_facets as module

    artist = _artist()
    service.facets[artist["mbid"]] = [_facet("scene", "C86", "medium")]
    _sweep(artist, service, mode="auto")
    real = module.record_policy_change
    calls = {"n": 0}

    def fails_once(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("synthetic failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "record_policy_change", fails_once)
    body = {"min_confidence": {"scene": "high"}}

    with pytest.raises(RuntimeError):
        api.put(f"{BASE}/policy", json=body)
    # The policy was saved but the rows were not reevaluated.
    assert _active_flags(artist["id"]) == {"c86": True}

    retry = api.put(f"{BASE}/policy", json=body)

    assert retry.status_code == 200, retry.text
    assert retry.json()["change"] is None
    assert _active_flags(artist["id"]) == {"c86": False}
    assert _assigned(artist["id"]) == set()


def test_a_failed_undo_rolls_back_and_can_be_retried(api, service, monkeypatch):
    from crate.db.cache_settings import set_setting
    from crate.db.queries.catalog_facets import batch
    from crate.db.repositories import catalog_facets as repo

    artist = _artist()
    service.facets[artist["mbid"]] = [_facet("scene", "C86", "medium")]
    _sweep(artist, service, mode="auto")
    set_setting("catalog_facets.min_confidence.scene", "high")
    service.facets[artist["mbid"]] = [_facet("origin", "Irun")]
    second = _sweep(artist, service, mode="auto")["batch_id"]
    real = repo.reevaluate_active
    calls = {"n": 0}

    def fails_once(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("synthetic failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(repo, "reevaluate_active", fails_once)

    with pytest.raises(RuntimeError):
        api.post(f"{BASE}/batches/{second}/undo")
    # Nothing of the undo stayed: the batch is still applied, the rows as they were.
    assert batch(second)["status"] == "applied"
    assert _active_flags(artist["id"]) == {"irun": True}

    retry = api.post(f"{BASE}/batches/{second}/undo")

    assert retry.status_code == 200, retry.text
    assert _active_flags(artist["id"]) == {"c86": False}


@pytest.mark.parametrize(
    "body",
    [
        {"catalog_brain_url": "http://elsewhere.test"},
        {"min_confidence": {"scene": "very-high"}},
        {"min_confidence": {"genre": "high"}},
        {"modes": {"sweep": "sometimes"}},
        {"modes": {"nightly": "auto"}},
    ],
)
def test_policy_rejects_unknown_or_invalid_values(api, body):
    from crate.catalog_brain.policy import load_policy

    before = load_policy()

    assert api.put(f"{BASE}/policy", json=body).status_code == 422
    assert load_policy() == before


# --- sweeps ------------------------------------------------------------------


def test_second_sweep_returns_409(api, service):
    from crate.db.queries.tasks import get_task

    first = api.post(f"{BASE}/sweeps", json={"mode": "preview"})

    assert first.status_code == 202, first.text
    task = get_task(first.json()["task_id"])
    assert task["type"] == "sync_catalog_artist_facets"
    assert task["params"] == {"mode": "preview"}
    assert task["priority"] == 0

    second = api.post(f"{BASE}/sweeps", json={"mode": "apply"})
    assert second.status_code == 409


def test_sweep_returns_409_while_a_refresh_is_queued(api, service):
    from crate.db.repositories.tasks import create_task

    create_task("refresh_catalog_facets", {}, dispatch=False)

    response = api.post(f"{BASE}/sweeps", json={"mode": "apply"})

    assert response.status_code == 409


def test_sweep_returns_409_when_not_configured(api):
    response = api.post(f"{BASE}/sweeps", json={"mode": "apply"})

    assert response.status_code == 409


def test_sweep_rejects_an_unknown_mode(api, service):
    assert api.post(f"{BASE}/sweeps", json={"mode": "now"}).status_code == 422


# --- batches -----------------------------------------------------------------


def test_preview_does_not_change_assignments_and_apply_does(api, service):
    artist = _artist("Preview Artist")
    service.facets[artist["mbid"]] = [
        _facet("origin", "Irun"),
        _facet("scene", "C86", "medium"),
    ]
    summary = _sweep(artist, service, mode="review")
    batch_id = summary["batch_id"]
    assert _assigned(artist["id"]) == set()

    detail = api.get(f"{BASE}/batches/{batch_id}?limit=1")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["batch"]["status"] == "previewed"
    assert body["batch"]["counts"] == {"origin": {"add": 1}, "scene": {"add": 1}}
    assert body["changes"]["has_more"] is True
    change = body["changes"]["items"][0]
    assert change["artist_name"] == "Preview Artist"
    assert change["action"] == "add"
    assert change["before"] is None
    assert change["after"]["confidence"] in {"high", "medium"}
    rest = api.get(f"{BASE}/batches/{batch_id}?limit=1&offset=1").json()
    assert rest["changes"]["has_more"] is False
    assert len(rest["changes"]["items"]) == 1

    applied = api.post(f"{BASE}/batches/{batch_id}/apply")

    assert applied.status_code == 200, applied.text
    assert applied.json()["total"] == 2
    assert applied.json()["by_dimension"] == {
        "origin": {"add": 1},
        "scene": {"add": 1},
    }
    assert _assigned(artist["id"]) == {("origin", "irun"), ("scene", "c86")}
    assert api.post(f"{BASE}/batches/{batch_id}/apply").status_code == 409


def test_apply_filters_values_curated_meanwhile(api, service):
    from crate.db.queries.catalog_facets import catalog_rows
    from crate.db.repositories.artist_facets import replace_artist_facets

    artist = _artist()
    service.facets[artist["mbid"]] = [_facet("origin", "Irun"), _facet("era", "1990s")]
    batch_id = _sweep(artist, service, mode="review")["batch_id"]
    replace_artist_facets(
        artist["id"], [{"type": "origin", "value": "Irun", "confidence": "high"}]
    )

    applied = api.post(f"{BASE}/batches/{batch_id}/apply").json()

    assert applied["curated"] == 1
    assert applied["total"] == 1
    # The dropped keys stay in the stored summary for undo, not in the answer.
    assert "dropped" not in applied
    rows = catalog_rows([artist["id"]])[artist["id"]]
    assert [(row["dimension"], row["slug"]) for row in rows] == [("era", "1990s")]


def test_undo_batch_restores_assignments(api, service):
    from crate.db.cache_settings import set_setting

    artist = _artist()
    service.facets[artist["mbid"]] = [_facet("scene", "C86", "medium")]
    first = _sweep(artist, service, mode="auto")
    assert _assigned(artist["id"]) == {("scene", "c86")}
    # The policy changes behind the stored rows' back (no reevaluation)...
    set_setting("catalog_facets.min_confidence.scene", "high")
    service.facets[artist["mbid"]] = [_facet("origin", "Irun")]
    second = _sweep(artist, service, mode="auto")
    assert _assigned(artist["id"]) == {("origin", "irun")}

    undone = api.post(f"{BASE}/batches/{second['batch_id']}/undo")

    assert undone.status_code == 200, undone.text
    body = undone.json()
    assert body["deleted"] == 1
    assert body["restored"] == 1
    assert body["skipped"] == 0
    # ...so the restored medium scene row stays hidden under the current policy.
    assert _assigned(artist["id"]) == set()
    assert api.post(f"{BASE}/batches/{second['batch_id']}/undo").status_code == 409

    set_setting("catalog_facets.min_confidence.scene", "medium")
    assert api.post(f"{BASE}/batches/{first['batch_id']}/undo").status_code == 200
    assert _assigned(artist["id"]) == set()


def test_policy_batches_cannot_be_applied_or_undone(api, service):
    artist = _artist()
    service.facets[artist["mbid"]] = [_facet("scene", "C86", "medium")]
    _sweep(artist, service, mode="auto")
    change = api.put(
        f"{BASE}/policy", json={"min_confidence": {"scene": "high"}}
    ).json()["change"]

    assert api.post(f"{BASE}/batches/{change['batch_id']}/undo").status_code == 409
    assert api.post(f"{BASE}/batches/{change['batch_id']}/apply").status_code == 409


def test_older_preview_cannot_be_applied_after_a_newer_one(api, service):
    from crate.catalog_brain.engine import run_sweep

    covered = _artist("Covered Artist")
    left_out = _artist("Left Out Artist")
    service.facets = {
        covered["mbid"]: [_facet("origin", "Irun")],
        left_out["mbid"]: [_facet("origin", "Bilbao")],
    }
    older = run_sweep(
        [covered, left_out], service.client(), kind="sweep", mode="review"
    )
    service.facets[covered["mbid"]] = [_facet("scene", "C86")]
    newer = _sweep(covered, service)

    # The older batch keeps only the artist the newer one did not cover.
    detail = api.get(f"{BASE}/batches/{older['batch_id']}").json()
    assert detail["batch"]["status"] == "previewed"
    assert [c["artist_id"] for c in detail["changes"]["items"]] == [left_out["id"]]
    assert api.post(f"{BASE}/batches/{older['batch_id']}/apply").status_code == 200
    assert _assigned(covered["id"]) == set()
    assert _assigned(left_out["id"]) == {("origin", "bilbao")}

    # A preview superseded entirely is closed and cannot be applied.
    again = _sweep(covered, service)
    closed = api.get(f"{BASE}/batches/{newer['batch_id']}").json()["batch"]
    assert closed["status"] == "failed"
    assert closed["summary"]["reason"] == "superseded"
    assert closed["summary"]["superseded_by"] == again["batch_id"]
    response = api.post(f"{BASE}/batches/{newer['batch_id']}/apply")
    assert response.status_code == 409
    assert _assigned(covered["id"]) == set()
    assert api.post(f"{BASE}/batches/{again['batch_id']}/apply").status_code == 200
    assert _assigned(covered["id"]) == {("scene", "c86")}


@pytest.mark.parametrize(
    ("method", "suffix"),
    [("GET", ""), ("POST", "/apply"), ("POST", "/undo")],
)
def test_unknown_batch_is_404(api, method, suffix):
    assert api.request(method, f"{BASE}/batches/424242{suffix}").status_code == 404


def test_batches_are_listed_newest_first_with_counts(api):
    from crate.db.repositories import catalog_facets as repo

    artist = _artist()
    ids = [repo.create_batch("sweep", "review", VERSION) for _ in range(3)]
    repo.record_changes(
        ids[-1],
        [
            {
                "artist_id": artist["id"],
                "dimension": "origin",
                "slug": "irun",
                "action": "add",
                "before": None,
                "after": {"name": "irun", "confidence": "high", "sources": []},
            }
        ],
    )

    page = api.get(f"{BASE}/batches?limit=2").json()

    assert [item["id"] for item in page["items"]] == [ids[2], ids[1]]
    assert page["has_more"] is True
    assert page["items"][0]["counts"] == {"origin": {"add": 1}}
    assert page["items"][1]["counts"] == {}
    assert page["items"][0]["mode"] == "review"
    assert page["items"][0]["catalog_version"] == VERSION
    rest = api.get(f"{BASE}/batches?limit=2&offset=2").json()
    assert [item["id"] for item in rest["items"]] == [ids[0]]
    assert rest["has_more"] is False


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "offset=-1", "limit=abc"])
def test_pagination_is_bounded(api, query):
    assert api.get(f"{BASE}/batches?{query}").status_code == 422
    assert api.get(f"{BASE}/review?status=mismatch&{query}").status_code == 422
    assert api.get(f"{BASE}/batches/1?{query}").status_code == 422


# --- review and rejections -----------------------------------------------------


def test_review_lists_mismatches(api):
    from crate.db.repositories import catalog_facets as repo

    artist = _artist("Mismatched Artist")
    found = _artist("Found Artist")
    repo.set_state(artist["id"], "mismatch", catalog_version=VERSION, name_match=False)
    repo.set_state(found["id"], "found", catalog_version=VERSION, name_match=True)
    broken = _artist("Broken Artist")
    repo.set_state(
        broken["id"], "error", catalog_version=None, name_match=None, error_code="x"
    )

    response = api.get(f"{BASE}/review?status=mismatch")

    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["artist_id"] for item in body["items"]] == [artist["id"]]
    item = body["items"][0]
    assert item["name"] == "Mismatched Artist"
    assert item["status"] == "mismatch"
    assert item["name_match"] is False
    assert item["checked_at"] is not None
    assert body["has_more"] is False
    errors = api.get(f"{BASE}/review?status=error").json()["items"]
    assert [(item["artist_id"], item["error_code"]) for item in errors] == [
        (broken["id"], "x")
    ]
    assert api.get(f"{BASE}/review?status=found").status_code == 422
    assert api.get(f"{BASE}/review").status_code == 422


def test_clearing_a_rejection_allows_next_sweep_to_add_it(api, service):
    from crate.db.repositories import catalog_facets as repo

    artist = _artist()
    service.facets[artist["mbid"]] = [_facet("origin", "Irun")]
    repo.reject(artist["id"], [("origin", "irun")])
    _sweep(artist, service, mode="auto")
    assert _assigned(artist["id"]) == set()
    body = {"artist_id": artist["id"], "dimension": "origin", "slug": "irun"}

    cleared = api.request("DELETE", f"{BASE}/rejections", json=body)

    assert cleared.status_code == 200, cleared.text
    assert cleared.json() == {"cleared": True}
    assert api.request("DELETE", f"{BASE}/rejections", json=body).status_code == 404
    _sweep(artist, service, mode="auto")
    assert _assigned(artist["id"]) == {("origin", "irun")}


def test_clearing_a_rejection_validates_the_body(api):
    bad = {"artist_id": 1, "dimension": "genre", "slug": "irun"}

    assert api.request("DELETE", f"{BASE}/rejections", json=bad).status_code == 422


# --- suppressions --------------------------------------------------------------


def test_suppressions_require_library_metadata_write(api):
    api.caps.discard(METADATA)
    body = {"dimension": "scene", "slug": "madchester", "mode": "hidden", "reason": "x"}

    assert api.get(f"{BASE}/suppressions").status_code == 403
    assert api.put(f"{BASE}/suppressions", json=body).status_code == 403
    assert (
        api.delete(f"{BASE}/suppressions?dimension=scene&slug=madchester").status_code
        == 403
    )


def test_put_then_delete_restores_assignments(api, service):
    first, second = _artist("Suppress One"), _artist("Suppress Two")
    for artist in (first, second):
        service.facets[artist["mbid"]] = [
            _facet("scene", "Madchester"),
            _facet("origin", "Irun"),
        ]
        _sweep(artist, service, mode="auto")
    assert ("scene", "madchester") in _assigned(first["id"])
    body = {
        "dimension": "scene",
        "slug": "madchester",
        "mode": "hidden",
        "reason": "too broad",
    }

    put = api.put(f"{BASE}/suppressions", json=body)

    assert put.status_code == 200, put.text
    assert put.json()["turned_inactive"] == 2
    assert put.json()["turned_active"] == 0
    for artist in (first, second):
        assert _assigned(artist["id"]) == {("origin", "irun")}
    listed = api.get(f"{BASE}/suppressions").json()["items"]
    assert [(item["dimension"], item["slug"]) for item in listed] == [
        ("scene", "madchester")
    ]
    assert listed[0]["reason"] == "too broad"
    assert listed[0]["mode"] == "hidden"
    assert listed[0]["affected_artists"] == 2

    deleted = api.delete(f"{BASE}/suppressions?dimension=scene&slug=madchester")

    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["turned_active"] == 2
    for artist in (first, second):
        assert _assigned(artist["id"]) == {("scene", "madchester"), ("origin", "irun")}
    assert api.get(f"{BASE}/suppressions").json()["items"] == []
    again = api.delete(f"{BASE}/suppressions?dimension=scene&slug=madchester")
    assert again.status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "hidden", "min_confidence": "high"},
        {"mode": "min_confidence"},
        {"mode": "min_confidence", "min_confidence": "low"},
        {"mode": "other"},
        {"mode": "hidden", "reason": ""},
        {"mode": "hidden", "slug": "Bad Slug"},
        {"mode": "hidden", "dimension": "mood"},
        {"mode": "hidden", "reason": "x" * 501},
    ],
)
def test_invalid_mode_combination_is_422(api, body):
    valid = {"dimension": "scene", "slug": "madchester", "reason": "why"}

    assert api.put(f"{BASE}/suppressions", json={**valid, **body}).status_code == 422
