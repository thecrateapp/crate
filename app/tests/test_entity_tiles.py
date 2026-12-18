"""Scene and label tiles for the Explore bundle: reviewed entities with count, cover, top artists."""

import pytest
from sqlalchemy import text

from crate.db.queries import entities as entity_queries
from crate.db.repositories.entities import assign_artist, create_entity, set_cover_path
from crate.db.tx import transaction_scope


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


def _scene(name: str, *, reviewed: bool, members: int = 0) -> list[int]:
    create_entity(
        "scene",
        {"name": name, "kind": "collective", "reviewed": reviewed},
        source="manual",
    )
    slug = name.lower().replace(" ", "-")
    ids = _artists(slug, [index + 1 for index in range(members)])
    for artist_id in ids:
        assign_artist("scene", artist_id, slug, source="manual")
    return ids


@pytest.fixture
def scenes(pg_db):
    return {
        "canterbury": _scene("Canterbury", reviewed=True, members=5),
        "krautrock": _scene("Krautrock", reviewed=True, members=3),
        "tiny": _scene("Tiny", reviewed=True, members=2),
        "draft": _scene("Draft", reviewed=False, members=4),
    }


def test_entity_tiles_skip_unreviewed(scenes):
    tiles = entity_queries.entity_tiles("scene", ["canterbury", "draft"])

    assert set(tiles) == {"canterbury"}


def test_entity_tiles_include_unreviewed_when_asked(scenes):
    tiles = entity_queries.entity_tiles(
        "scene", ["canterbury", "draft"], reviewed_only=False
    )

    assert set(tiles) == {"canterbury", "draft"}
    assert tiles["draft"]["artist_count"] == 4
    assert tiles["canterbury"] == {
        "kind": "scene",
        "slug": "canterbury",
        "name": "Canterbury",
        "artist_count": 5,
        "cover_url": None,
        "top_artist_ids": [
            scenes["canterbury"][4],
            scenes["canterbury"][3],
            scenes["canterbury"][2],
            scenes["canterbury"][1],
        ],
    }


def test_entity_tiles_omit_missing_slugs(scenes):
    assert entity_queries.entity_tiles("scene", ["nope"]) == {}
    assert entity_queries.entity_tiles("scene", []) == {}


def test_entity_tiles_cover_url_only_with_cover_path(scenes):
    set_cover_path("scene", "canterbury", "scenes/canterbury.png")

    tiles = entity_queries.entity_tiles("scene", ["canterbury", "krautrock"])

    assert (
        tiles["canterbury"]["cover_url"]
        == "/api/scenes/canterbury/cover?size=640&format=webp"
    )
    assert tiles["krautrock"]["cover_url"] is None
    assert "cover_path" not in tiles["canterbury"]


def test_explore_entity_tiles_filters_by_min_artists_and_orders_by_count(scenes):
    tiles = entity_queries.explore_entity_tiles("scene")

    assert [tile["slug"] for tile in tiles] == ["canterbury", "krautrock"]
    assert [tile["artist_count"] for tile in tiles] == [5, 3]
    assert [
        tile["slug"] for tile in entity_queries.explore_entity_tiles("scene", limit=1)
    ] == ["canterbury"]
    assert [
        tile["slug"]
        for tile in entity_queries.explore_entity_tiles("scene", min_artists=2)
    ] == ["canterbury", "krautrock", "tiny"]


def test_explore_entity_tiles_orders_ties_by_name(pg_db):
    _scene("Zeta", reviewed=True, members=3)
    _scene("alpha", reviewed=True, members=3)

    tiles = entity_queries.explore_entity_tiles("scene")

    assert [tile["slug"] for tile in tiles] == ["alpha", "zeta"]


def test_explore_entity_tiles_empty_when_nothing_reviewed(pg_db):
    _scene("Draft", reviewed=False, members=5)

    assert entity_queries.explore_entity_tiles("scene") == []
    assert entity_queries.explore_entity_tiles("label") == []
