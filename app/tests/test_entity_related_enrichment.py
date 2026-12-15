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


# The pre-rewrite lookup (two correlated subqueries per slug), kept as an oracle.
_ORACLE_SQL = """
    SELECT entity.slug, entity.cover_path,
           (SELECT count(DISTINCT assignment.artist_id)
            FROM artist_{kind}_assignments assignment
            WHERE assignment.{kind}_id = entity.id) AS artist_count,
           ARRAY(
               SELECT artist.id FROM library_artists artist
               WHERE artist.id IN (
                   SELECT assignment.artist_id
                   FROM artist_{kind}_assignments assignment
                   WHERE assignment.{kind}_id = entity.id
               )
               ORDER BY artist.album_count DESC NULLS LAST, artist.name, artist.id
               LIMIT 4
           ) AS top_artist_ids
    FROM {kind}s entity
    WHERE entity.slug = ANY(:slugs)
"""


def _oracle(kind: str, slugs: list[str]) -> dict[str, dict]:
    summaries = {
        slug: {"artist_count": 0, "cover_path": None, "top_artist_ids": []}
        for slug in slugs
    }
    with transaction_scope() as session:
        rows = session.execute(
            text(_ORACLE_SQL.format(kind=kind)), {"slugs": slugs}
        ).mappings()
        for row in rows:
            summaries[row["slug"]] = {
                "artist_count": row["artist_count"],
                "cover_path": row["cover_path"],
                "top_artist_ids": list(row["top_artist_ids"]),
            }
    return summaries


def _hybrid_tag(slug: str, *, scene: str | None = None, label: str | None = None):
    """A hybrid raw tag linked to an entity, so tagged artists join it via the view."""
    with transaction_scope() as session:
        genre = session.execute(
            text("INSERT INTO genres (name, slug) VALUES (:slug, :slug) RETURNING id"),
            {"slug": slug},
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO genre_taxonomy_raw_tag_classifications "
                "(genre_id, classification) VALUES (:genre, 'hybrid')"
            ),
            {"genre": genre},
        )
        session.execute(
            text("""
                INSERT INTO genre_raw_tag_entities (genre_id, scene_id, label_id)
                VALUES (:genre,
                        (SELECT id FROM scenes WHERE slug = :scene),
                        (SELECT id FROM labels WHERE slug = :label))
            """),
            {"genre": genre, "scene": scene, "label": label},
        )


def _tag_artists(slug: str, artist_ids: list[int]) -> None:
    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE library_artists SET tags_json = jsonb_build_array(CAST(:slug AS text)) "
                "WHERE id = ANY(:ids)"
            ),
            {"slug": slug, "ids": artist_ids},
        )


def test_lookup_matches_the_per_slug_oracle_across_assignment_sources(pg_db):
    """0, 3 and 6 members; stored + tag + catalog paths overlap; a slug asked twice."""
    for name in ("Empty Scene", "Trio Scene", "Sextet Scene"):
        create_entity("scene", {"name": name, "kind": "collective"}, source="manual")
    mbid = "52482ccf-775e-4454-b110-a064d945aa90"
    create_entity("label", {"name": "Dual Label"}, source="manual")
    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE labels SET musicbrainz_mbid = :mbid WHERE slug = 'dual-label'"
            ),
            {"mbid": mbid},
        )

    trio = _artists("trio", [3, None, 3])
    _members("scene", "trio-scene", trio)
    # Ties on album_count and a NULL exercise every key of the member order.
    sextet = _artists("sextet", [2, 8, None, 8, 5, 1])
    _members("scene", "sextet-scene", sextet[:5])
    # sextet[5] arrives only through the tag; sextet[0] through the tag and storage.
    _hybrid_tag("sextet-tag", scene="sextet-scene")
    _tag_artists("sextet-tag", [sextet[0], sextet[5]])

    label_artists = _artists("dual", [4, 6])
    _members("label", "dual-label", label_artists)
    # label_artists[0] is also a catalog member and a tag member of the same label.
    _hybrid_tag("dual-tag", label="dual-label")
    _tag_artists("dual-tag", [label_artists[0]])
    with transaction_scope() as session:
        session.execute(
            text("""
                INSERT INTO library_artist_catalog_facets
                    (artist_id, dimension, slug, name, confidence, active,
                     catalog_version, label_mbid)
                VALUES (:artist, 'label', 'dual-label', 'Dual Label', 'high', true,
                        'fixture', :mbid)
            """),
            {"artist": label_artists[0], "mbid": mbid},
        )
        duplicated = session.execute(
            text("""
                SELECT count(*) FROM artist_label_assignments assignment
                JOIN labels label ON label.id = assignment.label_id
                WHERE label.slug = 'dual-label' AND assignment.artist_id = :artist
            """),
            {"artist": label_artists[0]},
        ).scalar_one()
    assert duplicated == 3  # stored, tag and catalog rows for one artist
    set_cover_path("scene", "trio-scene", "scenes/trio.png")

    scene_slugs = ["sextet-scene", "trio-scene", "empty-scene", "sextet-scene", "gone"]
    scenes = entity_queries.summarize_related_entities("scene", scene_slugs)
    labels = entity_queries.summarize_related_entities("label", ["dual-label"])

    assert scenes == _oracle("scene", list(dict.fromkeys(scene_slugs)))
    assert labels == _oracle("label", ["dual-label"])
    assert scenes == {
        "sextet-scene": {
            "artist_count": 6,
            "cover_path": None,
            # 8 (sextet-1), 8 (sextet-3), 5, 2: ties broken by name
            "top_artist_ids": [sextet[1], sextet[3], sextet[4], sextet[0]],
        },
        "trio-scene": {
            "artist_count": 3,
            "cover_path": "scenes/trio.png",
            "top_artist_ids": [trio[0], trio[2], trio[1]],
        },
        "empty-scene": {"artist_count": 0, "cover_path": None, "top_artist_ids": []},
        "gone": {"artist_count": 0, "cover_path": None, "top_artist_ids": []},
    }
    assert labels["dual-label"]["artist_count"] == 2
    assert labels["dual-label"]["top_artist_ids"] == [
        label_artists[1],
        label_artists[0],
    ]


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
