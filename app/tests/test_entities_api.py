import pytest
from crate.db.repositories.entities import assign_artist, create_entity
from crate.db.tx import transaction_scope

from tests.test_entities_migration import insert_artist

SCENE = {"name": "Canterbury Scene", "kind": "collective", "last_year": 1974}


def _authenticate(monkeypatch, role):
    async def resolve(_middleware, _request):
        return {"id": 1, "role": role} if role else None

    monkeypatch.setattr("crate.api.auth.AuthMiddleware.resolve_user", resolve)


@pytest.fixture
def scene(pg_db):
    return create_entity("scene", SCENE, source="manual")


@pytest.fixture
def artist(pg_db):
    with transaction_scope() as session:
        return insert_artist(session)


def test_list_scenes_requires_auth(test_app, monkeypatch):
    _authenticate(monkeypatch, None)
    assert test_app.get("/api/scenes").status_code == 401


def test_create_scene_requires_curation_capability(test_app, monkeypatch):
    _authenticate(monkeypatch, "editor")
    assert test_app.post("/api/scenes", json=SCENE).status_code == 403


def test_assign_artist_requires_metadata_capability(test_app, monkeypatch):
    _authenticate(monkeypatch, "curator")
    assert test_app.put("/api/scenes/canterbury-scene/artists/1").status_code == 403


def test_create_scene_conflict_returns_409(test_app, scene):
    response = test_app.post("/api/scenes", json=SCENE)
    assert response.status_code == 409


def test_patch_scene_sets_last_year_null(test_app, scene):
    response = test_app.patch("/api/scenes/canterbury-scene", json={"last_year": None})
    assert response.status_code == 200, response.text
    assert response.json()["last_year"] is None


def test_delete_scene_with_members_409(test_app, scene, artist):
    assign_artist("scene", artist, scene["slug"], source="manual")
    assert test_app.delete("/api/scenes/canterbury-scene").status_code == 409


def test_merge_returns_target_with_alias(test_app, scene):
    create_entity(
        "scene", {"name": "Target Scene", "kind": "collective"}, source="manual"
    )
    response = test_app.post(
        "/api/scenes/canterbury-scene/merge", json={"into": "target-scene"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["slug"] == "target-scene"
    assert response.json()["aliases"] == ["Canterbury Scene"]


def test_get_scene_by_alias_returns_canonical(test_app, scene):
    assert (
        test_app.post(
            "/api/scenes/canterbury-scene/aliases", json={"alias": "Canterbury Sound"}
        ).status_code
        == 200
    )
    response = test_app.get("/api/scenes/canterbury-sound")
    assert response.status_code == 200, response.text
    assert response.json()["slug"] == "canterbury-scene"


def test_search_returns_scenes_and_labels(test_app, scene, monkeypatch, tmp_path):
    monkeypatch.setattr("crate.api.browse_shared.library_path", lambda: tmp_path)
    create_entity(
        "label",
        {"name": "Kent Records", "aliases": ["Canterbury Records"]},
        source="manual",
    )
    response = test_app.get(
        "/api/search", params={"q": "canterbury", "fields": "entities"}
    )
    assert response.status_code == 200, response.text
    assert [row["slug"] for row in response.json()["scenes"]] == ["canterbury-scene"]
    assert [row["slug"] for row in response.json()["labels"]] == ["kent-records"]


def test_assign_artist_invalidates_artist_scope(test_app, scene, artist, monkeypatch):
    scopes = []
    monkeypatch.setattr(
        "crate.api.cache_events.broadcast_invalidation",
        lambda *args: scopes.append(args),
    )
    response = test_app.put(f"/api/scenes/canterbury-scene/artists/{artist}")
    assert response.status_code == 200, response.text
    assert (
        "library",
        "browse:artists",
        f"artist:{artist}",
        "scene:canterbury-scene",
    ) in scopes
    detail = test_app.get("/api/scenes/canterbury-scene").json()
    assert detail["members"][0]["artist_id"] == artist


def test_raw_tags_route_links_hybrid_tag_to_scene(test_app, scene, artist):
    from crate.db.jobs.genre_taxonomy import assign_genre_alias_value
    from crate.db.repositories.genres_taxonomy_nodes import upsert_genre_taxonomy_node
    from crate.db.repositories.genres_taxonomy_raw_tags import (
        update_raw_genre_classification,
    )
    from sqlalchemy import text

    with transaction_scope() as session:
        genre_id = session.execute(
            text(
                "INSERT INTO genres (name, slug) VALUES ('Test raw tag', 'test-raw-tag') RETURNING id"
            )
        ).scalar_one()
        artist_name = session.execute(
            text("SELECT name FROM library_artists WHERE id = :id"), {"id": artist}
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO artist_genres (artist_name, genre_id, source) VALUES (:name, :id, 'test')"
            ),
            {"name": artist_name, "id": genre_id},
        )
    path = "/api/scenes/canterbury-scene"
    assert (
        test_app.put(
            f"{path}/raw-tags", json={"genre_slugs": ["test-raw-tag"]}
        ).status_code
        == 422
    )
    upsert_genre_taxonomy_node("test-canonical", name="Test canonical")
    assert assign_genre_alias_value("test-raw-tag", "test-canonical")
    update_raw_genre_classification(
        "test-raw-tag", "hybrid", [{"dimension": "origin", "name": "Canterbury"}]
    )
    response = test_app.put(f"{path}/raw-tags", json={"genre_slugs": ["test-raw-tag"]})
    assert response.status_code == 200, response.text
    assert response.json()["raw_tags"] == [
        {"slug": "test-raw-tag", "name": "Test raw tag"}
    ]
    detail = test_app.get(path).json()
    assert detail["raw_tags"] == response.json()["raw_tags"]
    assert detail["members"][0]["source"] == "tag"
    assert test_app.put(f"{path}/raw-tags", json={"genre_slugs": []}).status_code == 200
    assert test_app.get(path).json()["members"] == []


def test_assignment_rejects_thirteenth_reviewed_value(test_app, scene, artist):
    from crate.db.repositories.artist_facets import replace_artist_facets

    replace_artist_facets(
        artist,
        [
            {"type": "origin", "value": f"Place {i}", "confidence": "high"}
            for i in range(12)
        ],
    )
    response = test_app.put(f"/api/scenes/{scene['slug']}/artists/{artist}")

    assert response.status_code == 422, response.text
    assert test_app.get(f"/api/scenes/{scene['slug']}").json()["members"] == []


def _png() -> bytes:
    from io import BytesIO

    from PIL import Image

    output = BytesIO()
    Image.new("RGB", (4, 4), (1, 2, 3)).save(output, format="PNG")
    return output.getvalue()


def test_scene_without_a_cover_reports_no_url(test_app, scene):
    assert test_app.get("/api/scenes/canterbury-scene").json()["cover_url"] is None
    row = test_app.get("/api/scenes").json()["items"][0]
    assert row["cover_url"] is None


def test_upload_cover_queues_a_task_and_returns_the_url(test_app, scene, monkeypatch):
    queued = []
    monkeypatch.setattr(
        "crate.api.entities.create_task",
        lambda task_type, params: queued.append((task_type, params)) or "task-1",
    )

    response = test_app.post(
        "/api/scenes/canterbury-scene/cover",
        files={"file": ("cover.png", _png(), "image/png")},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["task_id"] == "task-1"
    assert (
        body["cover_url"] == "/api/scenes/canterbury-scene/cover?size=640&format=webp"
    )
    task_type, params = queued[0]
    assert task_type == "upload_image"
    assert (params["type"], params["kind"], params["slug"]) == (
        "entity_cover",
        "scene",
        "canterbury-scene",
    )
    assert params["filename"] == "cover.png" and params["data_b64"]


def test_upload_cover_rejects_empty_and_unknown(test_app, scene, monkeypatch):
    monkeypatch.setattr("crate.api.entities.create_task", lambda *_a: "task-1")
    empty = test_app.post(
        "/api/scenes/canterbury-scene/cover",
        files={"file": ("c.png", b"", "image/png")},
    )
    missing = test_app.post(
        "/api/scenes/nope/cover", files={"file": ("c.png", _png(), "image/png")}
    )
    assert empty.status_code == 400
    assert missing.status_code == 404


def test_cover_routes_require_curation_capability(test_app, scene, monkeypatch):
    _authenticate(monkeypatch, "editor")
    upload = test_app.post(
        "/api/scenes/canterbury-scene/cover",
        files={"file": ("c.png", _png(), "image/png")},
    )
    delete = test_app.delete("/api/scenes/canterbury-scene/cover")
    assert upload.status_code == 403
    assert delete.status_code == 403


def test_cover_routes_require_auth(test_app, scene, monkeypatch):
    _authenticate(monkeypatch, None)
    assert test_app.get("/api/scenes/canterbury-scene/cover").status_code == 401


def test_stored_cover_is_exposed_and_served(test_app, scene, monkeypatch, tmp_path):
    from crate.db.repositories.entities import set_cover_path

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from crate.entity_covers import persist_entity_cover

    path = persist_entity_cover(
        "scene",
        str(scene["entity_uid"]),
        filename="c.png",
        content_type="image/png",
        payload=_png(),
    )
    set_cover_path("scene", scene["slug"], path)
    delivered = []
    monkeypatch.setattr(
        "crate.api.entities.deliver_artwork",
        lambda asset, **kwargs: (
            delivered.append((asset, kwargs)) or kwargs["missing_response"]
        ),
    )

    detail = test_app.get("/api/scenes/canterbury-scene").json()
    assert (
        detail["cover_url"] == "/api/scenes/canterbury-scene/cover?size=640&format=webp"
    )
    assert "cover_path" not in detail

    test_app.get("/api/scenes/canterbury-scene/cover", params={"size": 256})
    asset, options = delivered[0]
    assert (asset.kind, asset.entity_key) == ("scene-cover", str(scene["entity_uid"]))
    assert options["requested_size"] == 256
    assert options["local_original"].is_file()


def test_cover_of_an_entity_without_one_is_404(test_app, scene):
    assert test_app.get("/api/scenes/canterbury-scene/cover").status_code == 404


def test_delete_cover_clears_the_path_and_the_file(
    test_app, scene, monkeypatch, tmp_path
):
    from crate.db.repositories.entities import set_cover_path
    from crate.entity_covers import entity_cover_abspath, persist_entity_cover

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    path = persist_entity_cover(
        "scene",
        str(scene["entity_uid"]),
        filename="c.png",
        content_type="image/png",
        payload=_png(),
    )
    set_cover_path("scene", scene["slug"], path)
    scopes = []
    monkeypatch.setattr(
        "crate.api.cache_events.broadcast_invalidation",
        lambda *args: scopes.append(args),
    )

    response = test_app.delete("/api/scenes/canterbury-scene/cover")

    assert response.status_code == 200, response.text
    assert response.json()["cover_url"] is None
    assert not entity_cover_abspath(path).exists()
    assert any("scene:canterbury-scene" in scope for scope in scopes)


def test_label_cover_url_uses_the_labels_route(test_app, pg_db):
    from crate.db.repositories.entities import set_cover_path

    label = create_entity("label", {"name": "Cover Label"}, source="manual")
    set_cover_path("label", label["slug"], f"labels/{label['entity_uid']}.png")
    assert (
        test_app.get("/api/labels/cover-label").json()["cover_url"]
        == "/api/labels/cover-label/cover?size=640&format=webp"
    )


def test_deleting_an_entity_removes_its_cover_file(
    test_app, pg_db, monkeypatch, tmp_path
):
    from crate.db.repositories.entities import set_cover_path
    from crate.entity_covers import entity_cover_abspath, persist_entity_cover

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    label = create_entity("label", {"name": "Gone Label"}, source="manual")
    path = persist_entity_cover(
        "label",
        str(label["entity_uid"]),
        filename="c.png",
        content_type="image/png",
        payload=_png(),
    )
    set_cover_path("label", label["slug"], path)

    assert test_app.delete("/api/labels/gone-label").status_code in (200, 204)
    assert not entity_cover_abspath(path).exists()
