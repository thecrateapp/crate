"""Facet neighbours: artists that share scene, era, label or origin with anchors."""

import pytest
from sqlalchemy import text


def _insert_artist(session, name: str) -> int:
    return session.execute(
        text(
            "INSERT INTO library_artists (name, slug) VALUES (:name, :slug) RETURNING id"
        ),
        {"name": name, "slug": name.lower().replace(" ", "-")},
    ).scalar_one()


def _approve(artist_id: int, facets: list[tuple[str, str]]) -> None:
    from crate.db.repositories.artist_facets import replace_artist_facets

    replace_artist_facets(
        artist_id,
        [
            {
                "type": kind,
                "value": value,
                "confidence": "high",
                "rationale": "fixture",
            }
            for kind, value in facets
        ],
    )


def _seed(pg_db):
    from crate.db.tx import transaction_scope

    people = {
        "Youth of Today": [("scene", "nyhc"), ("era", "1980s"), ("origin", "new york")],
        "Gorilla Biscuits": [
            ("scene", "nyhc"),
            ("era", "1980s"),
            ("origin", "new york"),
        ],
        "Scene Only": [("scene", "nyhc"), ("era", "2010s"), ("origin", "oslo")],
        "Same Years": [("era", "1980s"), ("origin", "tokyo")],
        "Stranger": [("scene", "glasgow post-rock"), ("era", "2000s")],
        "No Facets": [],
    }
    from crate.db.repositories.entities import assign_artist, create_entity

    ids = {}
    with transaction_scope() as session:
        for name in people:
            ids[name] = _insert_artist(session, name)
    scenes = {}
    for name, facets in people.items():
        # Scenes are entities now, written through the entity repository.
        for kind, value in facets:
            if kind == "scene":
                if value not in scenes:
                    scenes[value] = create_entity(
                        "scene", {"name": value, "kind": "collective"}, source="seed"
                    )
                assign_artist(
                    "scene", ids[name], scenes[value]["slug"], source="manual"
                )
        direct = [facet for facet in facets if facet[0] != "scene"]
        if direct:
            _approve(ids[name], direct)


def test_facet_neighbours_rank_by_shared_context(pg_db):
    from crate.db.queries.artist_coherence import find_facet_neighbour_artists

    _seed(pg_db)

    found = find_facet_neighbour_artists(["Youth of Today"], min_score=0.1)

    names = [item["artist"] for item in found]
    assert names[0] == "Gorilla Biscuits"
    assert "Youth of Today" not in names
    assert "Stranger" not in names
    assert "No Facets" not in names
    scores = {item["artist"]: item["score"] for item in found}
    assert scores["Gorilla Biscuits"] > scores["Same Years"]


def test_a_single_weak_dimension_is_below_the_default_floor(pg_db):
    from crate.db.queries.artist_coherence import find_facet_neighbour_artists

    _seed(pg_db)

    names = [
        item["artist"] for item in find_facet_neighbour_artists(["Youth of Today"])
    ]

    assert "Gorilla Biscuits" in names
    assert "Scene Only" not in names
    assert "Same Years" not in names


def test_neighbours_honour_exclusions_limit_and_empty_anchors(pg_db):
    from crate.db.queries.artist_coherence import find_facet_neighbour_artists

    _seed(pg_db)

    excluded = find_facet_neighbour_artists(
        ["Youth of Today"], exclude_names=["gorilla biscuits"], min_score=0.1
    )
    assert "Gorilla Biscuits" not in [item["artist"] for item in excluded]
    limited = find_facet_neighbour_artists(["Youth of Today"], limit=1, min_score=0.1)
    assert len(limited) == 1
    assert find_facet_neighbour_artists([]) == []
    assert find_facet_neighbour_artists(["Nobody"]) == []


def test_dimensions_shared_with_different_anchors_are_not_combined(pg_db):
    from crate.db.queries.artist_coherence import find_facet_neighbour_artists
    from crate.db.repositories.entities import assign_artist, create_entity
    from crate.db.tx import transaction_scope

    del pg_db
    people = {
        "Anchor One": [("era", "1980s"), ("origin", "oslo")],
        "Anchor Two": [("era", "1990s"), ("origin", "tokyo")],
        # The scene is Anchor One's, the era and origin are Anchor Two's: close to
        # neither on its own, though the three together add up past the floor.
        "Patchwork": [("era", "1990s"), ("origin", "tokyo")],
        "Close To Two": [("era", "1990s"), ("origin", "tokyo")],
    }
    ids = {}
    with transaction_scope() as session:
        for name in people:
            ids[name] = _insert_artist(session, name)
    scene = create_entity(
        "scene", {"name": "nyhc", "kind": "collective"}, source="seed"
    )
    assign_artist("scene", ids["Anchor One"], scene["slug"], source="manual")
    assign_artist("scene", ids["Patchwork"], scene["slug"], source="manual")
    for name, facets in people.items():
        _approve(ids[name], facets)

    names = [
        item["artist"]
        for item in find_facet_neighbour_artists(["Anchor One", "Anchor Two"])
    ]

    # Era plus origin of Anchor Two is 0.28, below the 0.35 floor, and the scene of
    # Anchor One alone is 0.24; only a single anchor can clear it.
    assert "Patchwork" not in names
    assert "Close To Two" not in names
    named = {
        item["artist"]: item["score"]
        for item in find_facet_neighbour_artists(
            ["Anchor One", "Anchor Two"], min_score=0.2
        )
    }
    assert named["Patchwork"] == pytest.approx(0.28)
