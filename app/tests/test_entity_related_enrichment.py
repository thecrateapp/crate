"""Related scenes and labels on entity detail carry count, cover and top artists."""

import pytest
from sqlalchemy import text

from crate.db.queries import entities as entity_queries
from crate.db.repositories.entities import (
    assign_artist,
    create_entity,
    set_anchors,
    set_cover_path,
)
from crate.db.tx import transaction_scope

_DEFAULTS = {"artist_count": 0, "cover_url": None, "top_artist_ids": []}


def _artists(prefix: str, album_counts: list[int | None]) -> list[int]:
    with transaction_scope() as session:
        return [
            session.execute(
                text(
                    "INSERT INTO library_artists (slug, name, album_count) "
                    "VALUES (:slug, :slug, :albums) RETURNING id"
                ),
                {"slug": f"{prefix}-{index}", "albums": albums},
            ).scalar_one()
            for index, albums in enumerate(album_counts)
        ]


def _members(kind: str, slug: str, artist_ids: list[int]) -> None:
    for artist_id in artist_ids:
        assign_artist(kind, artist_id, slug, source="manual")  # type: ignore[arg-type]


@pytest.fixture
def graph(pg_db):
    """Canterbury Scene with a broader scene, two narrower scenes and one anchor label.

    The narrower scene ``kent`` and the anchor label ``kent`` share a slug on purpose.
    """
    create_entity(
        "scene", {"name": "British Prog", "kind": "national"}, source="manual"
    )
    create_entity(
        "scene",
        {"name": "Canterbury Scene", "kind": "collective", "broader": "british-prog"},
        source="manual",
    )
    for name in ("Kent", "Whitstable"):
        create_entity(
            "scene",
            {"name": name, "kind": "region", "broader": "canterbury-scene"},
            source="manual",
        )
    create_entity("label", {"name": "Kent"}, source="manual")
    set_anchors("canterbury-scene", ["kent"])
    set_anchors("british-prog", ["kent"])

    # Album counts out of insertion order so the member ordering is observable.
    prog = _artists("prog", [1, 9, None, 4, 7])
    _members("scene", "british-prog", prog)
    kent_scene = _artists("kent-scene", [2, 3])
    _members("scene", "kent", kent_scene)
    kent_label = _artists("kent-label", [5])
    _members("label", "kent", kent_label)
    canterbury = _artists("canterbury", [None, 6, 6])
    _members("scene", "canterbury-scene", canterbury)

    set_cover_path("scene", "british-prog", "scenes/british-prog.png")
    set_cover_path("label", "kent", "labels/kent.png")
    return {
        "prog": prog,
        "kent_scene": kent_scene,
        "kent_label": kent_label,
        "canterbury": canterbury,
    }


def _related(item: dict) -> dict:
    return {key: item[key] for key in ("artist_count", "cover_url", "top_artist_ids")}


def _member_ids(test_app, kind: str, slug: str) -> list[int]:
    response = test_app.get(f"/api/{kind}s/{slug}/artists", params={"limit": 4})
    assert response.status_code == 200, response.text
    return [member["artist_id"] for member in response.json()["items"]]


def test_scene_detail_enriches_broader_narrower_and_anchors(test_app, graph):
    response = test_app.get("/api/scenes/canterbury-scene")

    assert response.status_code == 200, response.text
    body = response.json()
    prog = graph["prog"]
    # album_count DESC NULLS LAST, name, id: 9, 7, 4, 1, NULL
    assert _related(body["broader"]) == {
        "artist_count": 5,
        "cover_url": "/api/scenes/british-prog/cover?size=640&format=webp",
        "top_artist_ids": [prog[1], prog[4], prog[3], prog[0]],
    }
    assert body["broader"]["top_artist_ids"] == _member_ids(
        test_app, "scene", "british-prog"
    )
    narrower = {item["slug"]: item for item in body["narrower"]}
    assert _related(narrower["kent"]) == {
        "artist_count": 2,
        "cover_url": None,
        "top_artist_ids": [graph["kent_scene"][1], graph["kent_scene"][0]],
    }
    assert narrower["kent"]["top_artist_ids"] == _member_ids(test_app, "scene", "kent")
    assert _related(narrower["whitstable"]) == _DEFAULTS
    assert [_related(item) for item in body["anchors"]] == [
        {
            "artist_count": 1,
            "cover_url": "/api/labels/kent/cover?size=640&format=webp",
            "top_artist_ids": graph["kent_label"],
        }
    ]
    for item in [body["broader"], *body["narrower"], *body["anchors"]]:
        assert "cover_path" not in item


def test_label_detail_enriches_anchored_scenes(test_app, graph):
    response = test_app.get("/api/labels/kent")

    assert response.status_code == 200, response.text
    anchored = {item["slug"]: item for item in response.json()["anchored_scenes"]}
    assert set(anchored) == {"british-prog", "canterbury-scene"}
    assert anchored["british-prog"]["artist_count"] == 5
    assert (
        anchored["british-prog"]["cover_url"]
        == "/api/scenes/british-prog/cover?size=640&format=webp"
    )
    canterbury = graph["canterbury"]
    assert _related(anchored["canterbury-scene"]) == {
        "artist_count": 3,
        "cover_url": None,
        "top_artist_ids": [canterbury[1], canterbury[2], canterbury[0]],
    }
    assert anchored["canterbury-scene"]["top_artist_ids"] == _member_ids(
        test_app, "scene", "canterbury-scene"
    )


def test_detail_runs_one_lookup_per_related_kind_with_every_slug(
    test_app, graph, monkeypatch
):
    calls = []
    lookup = entity_queries.summarize_related_entities

    def spy(kind, slugs, **kwargs):
        calls.append((kind, sorted(slugs)))
        return lookup(kind, slugs, **kwargs)

    monkeypatch.setattr(entity_queries, "summarize_related_entities", spy)

    assert test_app.get("/api/scenes/canterbury-scene").status_code == 200
    assert sorted(calls) == [
        ("label", ["kent"]),
        ("scene", ["british-prog", "kent", "whitstable"]),
    ]

    calls.clear()
    assert test_app.get("/api/labels/kent").status_code == 200
    assert calls == [("scene", ["british-prog", "canterbury-scene"])]

    calls.clear()
    assert test_app.get("/api/scenes/whitstable/artists").status_code == 200
    assert calls == []


def test_entity_without_relations_skips_the_lookup(test_app, pg_db, monkeypatch):
    create_entity("label", {"name": "Lonely Label"}, source="manual")
    calls = []
    monkeypatch.setattr(
        entity_queries,
        "summarize_related_entities",
        lambda *args, **kwargs: calls.append(args) or {},
    )

    response = test_app.get("/api/labels/lonely-label")

    assert response.status_code == 200, response.text
    assert response.json()["anchored_scenes"] == []
    assert calls == []


def test_related_slug_without_a_lookup_row_gets_defaults(test_app, graph, monkeypatch):
    monkeypatch.setattr(
        entity_queries, "summarize_related_entities", lambda *args, **kwargs: {}
    )

    body = test_app.get("/api/scenes/canterbury-scene").json()

    assert _related(body["broader"]) == _DEFAULTS
    assert [_related(item) for item in body["narrower"]] == [_DEFAULTS, _DEFAULTS]
    assert [_related(item) for item in body["anchors"]] == [_DEFAULTS]


def test_same_slug_in_two_relation_lists_gets_consistent_values(graph, monkeypatch):
    real_get_entity = entity_queries.get_entity

    def doubled(kind, slug, **kwargs):
        entity = real_get_entity(kind, slug, **kwargs)
        assert entity is not None
        entity["narrower"] = [*entity["narrower"], dict(entity["broader"])]
        return entity

    monkeypatch.setattr(entity_queries, "get_entity", doubled)

    entity = entity_queries.get_entity_page(
        "scene", "canterbury-scene", with_related=True
    )

    assert entity is not None
    repeated = [item for item in entity["narrower"] if item["slug"] == "british-prog"]
    assert len(repeated) == 1
    assert repeated[0]["artist_count"] == entity["broader"]["artist_count"] == 5
    assert repeated[0]["top_artist_ids"] == entity["broader"]["top_artist_ids"]
    assert repeated[0]["cover_path"] == entity["broader"]["cover_path"]


def test_lookup_dedupes_slugs_and_defaults_missing_ones(graph):
    summaries = entity_queries.summarize_related_entities(
        "scene", ["kent", "kent", "whitstable", "no-such-scene"]
    )

    assert set(summaries) == {"kent", "whitstable", "no-such-scene"}
    assert summaries["kent"]["artist_count"] == 2
    assert summaries["kent"]["cover_path"] is None
    assert summaries["whitstable"] == {
        "artist_count": 0,
        "cover_path": None,
        "top_artist_ids": [],
    }
    assert summaries["no-such-scene"] == summaries["whitstable"]
    assert entity_queries.summarize_related_entities("label", []) == {}


def test_lookup_caps_top_artists_at_four(graph):
    summary = entity_queries.summarize_related_entities("scene", ["british-prog"])

    assert summary["british-prog"]["artist_count"] == 5
    assert len(summary["british-prog"]["top_artist_ids"]) == 4
    assert summary["british-prog"]["cover_path"] == "scenes/british-prog.png"


def test_mutation_responses_keep_related_defaults(test_app, graph):
    response = test_app.put(
        "/api/scenes/canterbury-scene/anchors", json={"label_slugs": ["kent"]}
    )

    assert response.status_code == 200, response.text
    assert [item["slug"] for item in response.json()["anchors"]] == ["kent"]
    assert _related(response.json()["anchors"][0]) == _DEFAULTS


def test_openapi_types_relations_as_entity_related_out(test_app):
    schemas = test_app.get("/openapi.json").json()["components"]["schemas"]

    related = schemas["EntityRelatedOut"]
    assert {"slug", "name", "artist_count", "cover_url", "top_artist_ids"} <= set(
        related["properties"]
    )
    ref = "#/components/schemas/EntityRelatedOut"
    scene = schemas["SceneOut"]["properties"]
    assert scene["narrower"]["items"]["$ref"] == ref
    assert scene["anchors"]["items"]["$ref"] == ref
    assert {"$ref": ref} in scene["broader"]["anyOf"]
    label = schemas["LabelOut"]["properties"]
    assert label["anchored_scenes"]["items"]["$ref"] == ref
