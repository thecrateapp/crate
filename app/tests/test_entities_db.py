import pytest
from crate.db.queries.entities import (
    get_artist_entities,
    get_entity,
    search_entities,
    vocabulary,
)
from crate.db.repositories.entities import (
    EntityConflictError,
    EntityInUseError,
    add_alias,
    assign_artist,
    create_entity,
    delete_entity,
    get_or_create_label_by_mbid,
    merge_entities,
    replace_artist_assignments,
    set_description,
)
from crate.db.tx import transaction_scope
from sqlalchemy import text

from tests.test_entities_migration import _catalog_insert, insert_artist


def _scene(name, **kwargs):
    return create_entity(
        "scene", {"name": name, "kind": "collective", **kwargs}, source="manual"
    )


@pytest.fixture
def artist_id(pg_db):
    with transaction_scope() as session:
        return insert_artist(session)


def test_create_scene_rejects_alias_collision(pg_db):
    _scene("Canterbury Scene", aliases=["Canterbury Sound"])
    with pytest.raises(EntityConflictError):
        _scene("Canterbury Sound")


def test_get_entity_resolves_alias(pg_db):
    scene = _scene("Canterbury Scene")
    add_alias("scene", scene["slug"], "Canterbury Sound")
    assert get_entity("scene", "canterbury-sound")["slug"] == "canterbury-scene"


def test_delete_refused_with_members(artist_id):
    scene = _scene("Scene")
    assign_artist("scene", artist_id, scene["slug"], source="manual")
    with pytest.raises(EntityInUseError):
        delete_entity("scene", scene["slug"])
    assert get_entity("scene", scene["slug"])["artist_count"] == 1


def test_merge_moves_members_and_records_alias(artist_id):
    old = _scene("Old Scene", aliases=["Original Alias"])
    new = _scene("New Scene")
    assign_artist("scene", artist_id, old["slug"], source="manual")
    result = merge_entities("scene", old["slug"], new["slug"])
    assert result["artist_count"] == 1
    assert set(result["aliases"]) == {"Old Scene", "Original Alias"}
    assert get_entity("scene", "old-scene")["slug"] == "new-scene"
    assert get_artist_entities(artist_id)["scenes"][0]["slug"] == "new-scene"


def test_merge_into_self_rejected(pg_db):
    scene = _scene("A Scene", aliases=["Same scene"])
    with pytest.raises(EntityConflictError):
        merge_entities("scene", scene["slug"], "same-scene")


def test_merge_repoints_narrower_scenes(pg_db):
    parent = _scene("Old Parent")
    new = _scene("New Parent", broader_id=parent["id"])
    child = _scene("Child", broader_id=parent["id"])
    merge_entities("scene", parent["slug"], new["slug"])
    assert get_entity("scene", child["slug"])["broader"]["slug"] == new["slug"]
    assert get_entity("scene", new["slug"])["broader"] is None


def test_replace_artist_assignments_deletes_the_rest(artist_id):
    first = _scene("First")
    second = _scene("Second")
    assign_artist("scene", artist_id, first["slug"], source="manual")
    replace_artist_assignments(
        "scene",
        artist_id,
        [{"slug": second["slug"], "source": "ai", "model": "fixture"}],
    )
    scenes = get_artist_entities(artist_id)["scenes"]
    assert [(item["slug"], item["source"], item["model"]) for item in scenes] == [
        ("second", "ai", "fixture")
    ]


def test_set_description_records_source_and_model(pg_db):
    scene = _scene("Example")
    set_description("scene", scene["slug"], "Draft", source="ai", model="fixture")
    result = get_entity("scene", "example")
    assert (
        result["description"],
        result["description_source"],
        result["description_model"],
    ) == ("Draft", "ai", "fixture")
    assert result["description_updated_at"] is not None


def test_get_or_create_label_by_mbid_is_idempotent(pg_db):
    mbid = "52482ccf-775e-4454-b110-a064d945aa90"
    first = get_or_create_label_by_mbid(mbid, "Old Label")
    assert get_or_create_label_by_mbid(mbid, "Other spelling")["id"] == first["id"]
    assert get_entity("label", "old-label")["musicbrainz_mbid"] == mbid


def test_search_entities_matches_alias(pg_db):
    _scene("Canterbury Scene", aliases=["Kent Sound"])
    assert [item["slug"] for item in search_entities("kent")["scenes"]] == [
        "canterbury-scene"
    ]
    assert search_entities("%")["scenes"] == []


def test_vocabulary_lists_aliases(pg_db):
    _scene("Canterbury Scene", aliases=["Canterbury Sound"])
    assert vocabulary()["scenes"][0]["aliases"] == ["Canterbury Sound"]


def test_merge_labels_preserves_both_catalog_identities(artist_id):
    old_mbid = "52482ccf-775e-4454-b110-a064d945aa90"
    new_mbid = "246c9d77-f40c-48c1-8c46-b1915aa04c6a"
    old = get_or_create_label_by_mbid(old_mbid, "Old Label")
    new = get_or_create_label_by_mbid(new_mbid, "New Label")
    with transaction_scope() as session:
        _catalog_insert(session, artist_id, "label", mbid=old_mbid)

    merge_entities("label", old["slug"], new["slug"])
    assert get_or_create_label_by_mbid(old_mbid, "Old Label")["id"] == new["id"]
    assert [item["slug"] for item in get_artist_entities(artist_id)["labels"]] == [
        "new-label"
    ]
    with transaction_scope() as session:
        assert (
            session.execute(
                text("SELECT label_mbid FROM library_artist_catalog_facets")
            ).scalar_one()
            == old_mbid
        )


def test_updating_scene_keeps_existing_broader(pg_db):
    from crate.db.repositories.entities import update_entity

    parent = _scene("Parent")
    child = _scene("Child", broader_id=parent["id"])
    updated = update_entity("scene", child["slug"], {"name": "Renamed Child"})
    assert updated["broader"] == {"slug": "parent", "name": "Parent"}
    assert updated["slug"] == child["slug"]


def test_set_cover_path_stores_and_clears_the_path(pg_db):
    from crate.db.queries.entities import get_entity_cover_path
    from crate.db.repositories.entities import set_cover_path

    scene = create_entity(
        "scene", {"name": "Cover Scene", "kind": "collective"}, source="manual"
    )
    label = create_entity("label", {"name": "Cover Label"}, source="manual")

    stored = set_cover_path("scene", scene["slug"], f"scenes/{scene['entity_uid']}.png")
    set_cover_path("label", label["slug"], f"labels/{label['entity_uid']}.webp")

    assert stored["cover_path"] == f"scenes/{scene['entity_uid']}.png"
    assert (
        get_entity_cover_path("scene", str(scene["entity_uid"])) == stored["cover_path"]
    )
    assert get_entity_cover_path("label", str(label["entity_uid"])).endswith(".webp")
    assert get_entity_cover_path("scene", str(label["entity_uid"])) is None

    cleared = set_cover_path("scene", scene["slug"], None)
    assert cleared["cover_path"] is None
    assert get_entity_cover_path("scene", str(scene["entity_uid"])) is None


def test_set_cover_path_requires_an_existing_entity(pg_db):
    from crate.db.repositories.entities import EntityNotFoundError, set_cover_path

    with pytest.raises(EntityNotFoundError):
        set_cover_path("scene", "missing", "scenes/x.png")
