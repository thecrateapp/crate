"""Admin API of the registry mirror (`/api/admin/brain/registry`).

Runs against PostgreSQL (`pg_db`) through the FastAPI client. The routes read the
mirror; none of them may ask the catalog.
"""

from __future__ import annotations

from functools import partial
from uuid import uuid4

import pytest
from crate.db.tx import read_scope, transaction_scope
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

BASE = "/api/admin/brain/registry"
VERSION = "2026-12-05"
VIEW = "library.view"
CURATE = "curation.genres.write"


@pytest.fixture
def api(pg_db, test_app, monkeypatch):
    """Client whose user holds the capabilities in `api.caps`."""
    from crate.api import catalog_registry as module
    from crate.db.repositories.tasks import create_task_dedup

    caps = {VIEW, CURATE}

    async def resolve_user(self, request):
        with read_scope() as session:
            uid = session.execute(text("SELECT min(id) FROM users")).scalar_one()
        return {"id": uid, "role": "user", "username": "registry-admin"}

    monkeypatch.setattr("crate.api.auth.AuthMiddleware.resolve_user", resolve_user)
    monkeypatch.setattr(
        "crate.api.permissions.has_capability",
        lambda user, cap: bool(user) and cap in caps,
    )
    monkeypatch.setattr(
        module, "create_task_dedup", partial(create_task_dedup, dispatch=False)
    )
    monkeypatch.delenv("CRATE_BRAIN_URL", raising=False)
    with transaction_scope() as session:
        session.execute(text("DELETE FROM catalog_registry_entries"))
        session.execute(
            text("DELETE FROM settings WHERE key = 'catalog_registry.last_sync'")
        )
        session.execute(text("DELETE FROM tasks WHERE type = 'sync_catalog_registry'"))
    test_app.caps = caps
    yield test_app
    with transaction_scope() as session:
        session.execute(text("DELETE FROM catalog_registry_entries"))
        session.execute(
            text("DELETE FROM settings WHERE key = 'catalog_registry.last_sync'")
        )
        session.execute(text("DELETE FROM tasks WHERE type = 'sync_catalog_registry'"))


def _entry(kind: str, key: str, **extra: object) -> dict:
    return {
        "kind": kind,
        "entry_key": key,
        "state": "published",
        "slug": key,
        "name": key.replace("-", " ").title(),
        "mark": "fixed" if kind == "scene" else None,
        "record": {"slug": key},
        "evidence": {"artists": 3, "top_artists": []},
        **extra,
    }


def _seed(*entries: dict) -> None:
    from crate.db.repositories.catalog_registry import record_sync, replace_version

    replace_version(VERSION, list(entries))
    record_sync(
        "ok",
        catalog_version=VERSION,
        registry_hash="hash-1",
        counts={"labels": 2, "scenes": 1},
    )


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/status"),
        ("get", "/labels"),
        ("get", "/labels/factory"),
        ("get", "/scenes"),
        ("get", "/scenes/madchester"),
    ],
)
def test_reads_require_library_view(api, method, path):
    api.caps.discard(VIEW)

    assert getattr(api, method)(BASE + path).status_code == 403


def test_sync_requires_curation_genres_write_and_is_deduplicated(api, monkeypatch):
    monkeypatch.setenv("CRATE_BRAIN_URL", "http://brain.test")
    api.caps.discard(CURATE)
    assert api.post(f"{BASE}/sync").status_code == 403

    api.caps.add(CURATE)
    first = api.post(f"{BASE}/sync")
    assert first.status_code == 202
    assert first.json()["task_id"]
    assert api.post(f"{BASE}/sync").status_code == 409
    assert api.get(f"{BASE}/status").json()["syncing"] is True


def test_sync_without_a_catalog_is_409(api):
    response = api.post(f"{BASE}/sync")

    assert response.status_code == 409
    assert "configured" in response.json()["detail"]


def test_status_when_not_configured(api):
    body = api.get(f"{BASE}/status").json()

    assert body == {
        "configured": False,
        "status": "never",
        "catalog_version": None,
        "registry_hash": None,
        "attempted_version": None,
        "synced_at": None,
        "error_code": None,
        "counts": None,
        "supports_candidates": False,
        "syncing": False,
    }
    page = api.get(f"{BASE}/labels").json()
    assert page == {"items": [], "total": 0, "catalog_version": None}


def test_status_after_a_sync_and_a_failed_one(api):
    from crate.db.repositories.catalog_registry import record_sync

    _seed(_entry("label", "factory"))
    record_sync("error", catalog_version=None, registry_hash=None, error_code="timeout")

    body = api.get(f"{BASE}/status").json()

    assert body["status"] == "error"
    assert body["error_code"] == "timeout"
    assert body["catalog_version"] == VERSION
    assert body["registry_hash"] == "hash-1"
    assert body["supports_candidates"] is True
    assert body["counts"] == {"labels": 2, "scenes": 1}


def test_list_filters_by_state_and_query(api):
    _seed(
        _entry("label", "factory"),
        _entry("label", "mute-records"),
        _entry("label", "cand", state="candidate", slug=None, name="Candidate"),
        _entry("scene", "madchester", mark="fixed"),
        _entry("scene", "baggy", mark="reviewed"),
    )

    labels = api.get(f"{BASE}/labels").json()
    assert labels["total"] == 3
    assert labels["catalog_version"] == VERSION
    published = api.get(f"{BASE}/labels", params={"state": "published"}).json()
    assert [item["entry_key"] for item in published["items"]] == [
        "factory",
        "mute-records",
    ]
    assert api.get(f"{BASE}/labels", params={"q": "mute"}).json()["total"] == 1
    tagged = api.get(f"{BASE}/scenes", params={"mark": "reviewed"}).json()
    assert [item["entry_key"] for item in tagged["items"]] == ["baggy"]
    # An entry without a slug has no usage; the others always have one.
    cand = next(item for item in labels["items"] if item["entry_key"] == "cand")
    assert cand["crate_usage"] is None
    assert all(
        item["crate_usage"] is not None
        for item in labels["items"]
        if item["entry_key"] != "cand"
    )


def test_detail_includes_crate_usage_and_hybrid_tags(api):
    from crate.db.repositories.entities import (
        assign_artist,
        create_entity,
        set_raw_tag_links,
    )

    from tests.test_artist_facets import _insert_artist, _seed_hybrid_tag

    token = uuid4().hex[:6]
    scene_name = f"Reg Scene {token}"
    scene = create_entity(
        "scene", {"name": scene_name, "kind": "collective"}, source="seed"
    )
    slug = scene["slug"]
    tag = f"reg-tag-{token}"
    genre_id = _seed_hybrid_tag(tag, [{"dimension": "origin", "name": "Manchester"}])
    set_raw_tag_links("scene", slug, [tag])
    with transaction_scope() as session:
        artist_id = _insert_artist(session, f"Reg Artist {token}", f"reg-{token}")
        session.execute(
            text("INSERT INTO artist_genres (artist_name, genre_id) VALUES (:n, :g)"),
            {"n": f"Reg Artist {token}", "g": genre_id},
        )
        assign_artist("scene", artist_id, slug, source="manual", session=session)
    _seed(_entry("scene", slug, name=scene_name))

    body = api.get(f"{BASE}/scenes/{slug}").json()

    assert body["crate_usage"]["catalog_active"] == 0
    assert body["crate_usage"]["curated"] == {"manual": 1}
    assert body["crate_usage"]["hybrid_tag"] == 1
    assert [item["slug"] for item in body["hybrid_tags"]] == [tag]
    assert body["facets_href"] == f"/genres?view=scenes&scene={slug}"
    assert body["evidence"] == {"artists": 3, "top_artists": []}


def test_unknown_entry_is_404(api):
    _seed(_entry("label", "factory"))

    assert api.get(f"{BASE}/labels/nope").status_code == 404
    assert api.get(f"{BASE}/scenes/factory").status_code == 404
    assert api.get(f"{BASE}/labels/bad%20key").status_code == 404


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 201},
        {"offset": -1},
        {"state": "other"},
        {"q": "x" * 101},
    ],
)
def test_bounds_are_422(api, params):
    assert api.get(f"{BASE}/labels", params=params).status_code == 422


def test_scene_mark_is_validated(api):
    assert api.get(f"{BASE}/scenes", params={"mark": "invented"}).status_code == 422


def test_no_catalog_call_from_request(api, monkeypatch):
    from crate.catalog_brain.client import BrainClient

    def fail(*args, **kwargs):
        pytest.fail("A request handler asked the catalog")

    monkeypatch.setattr(BrainClient, "_call", fail)
    monkeypatch.setattr(BrainClient, "_get", fail)
    monkeypatch.setenv("CRATE_BRAIN_URL", "http://brain.test")
    _seed(_entry("label", "factory"), _entry("scene", "madchester"))

    for path in (
        "/status",
        "/labels",
        "/labels/factory",
        "/scenes",
        "/scenes/madchester",
    ):
        assert api.get(BASE + path).status_code == 200
    assert api.post(f"{BASE}/sync").status_code == 202
