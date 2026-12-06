"""Catalog-derived artist facets in the genre facet inventory."""

import pytest
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

CATALOG_VERSION = "2026-12-05"
SCENE = {"dimension": "scene", "slug": "catinv-scene", "name": "Catinv Scene"}


def _artist(session, name: str, slug: str) -> int:
    return session.execute(
        text(
            "INSERT INTO library_artists (name, slug) VALUES (:name, :slug) RETURNING id"
        ),
        {"name": name, "slug": slug},
    ).scalar_one()


def _catalog_facet(
    session,
    artist_id: int,
    *,
    dimension: str,
    slug: str,
    name: str,
    active: bool = True,
    confidence: str = "high",
) -> None:
    session.execute(
        text(
            "INSERT INTO library_artist_catalog_facets (artist_id, dimension, slug, "
            "name, confidence, sources, active, catalog_version) VALUES "
            "(:artist_id, :dimension, :slug, :name, :confidence, '[]', :active, "
            ":version)"
        ),
        {
            "artist_id": artist_id,
            "dimension": dimension,
            "slug": slug,
            "name": name,
            "confidence": confidence,
            "active": active,
            "version": CATALOG_VERSION,
        },
    )


def _hybrid_tag_artist(token: str) -> int:
    """An artist whose raw tag is a hybrid tag carrying the shared scene value."""
    from crate.db.jobs.genre_taxonomy import assign_genre_alias_value
    from crate.db.repositories.genres_assignments import get_or_create_genre
    from crate.db.repositories.genres_taxonomy_nodes import upsert_genre_taxonomy_node
    from crate.db.repositories.genres_taxonomy_raw_tags import (
        update_raw_genre_classification,
    )
    from crate.db.tx import transaction_scope

    genre = f"catinv-genre-{token}"
    hybrid = f"catinv-hybrid-{token}"
    upsert_genre_taxonomy_node(genre, name=f"Catinv Genre {token}")
    get_or_create_genre(hybrid)
    assert assign_genre_alias_value(hybrid, genre)
    with transaction_scope() as session:
        artist_id = _artist(session, "Catinv Hybrid Artist", "catinv-hybrid-artist")
        raw_id = session.execute(
            text("SELECT id FROM genres WHERE slug = :slug"), {"slug": hybrid}
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO artist_genres (artist_name, genre_id) "
                "VALUES (:name, :genre_id)"
            ),
            {"name": "Catinv Hybrid Artist", "genre_id": raw_id},
        )
    update_raw_genre_classification(
        hybrid, "hybrid", [{"dimension": "scene", "name": SCENE["name"]}]
    )
    return artist_id


def _inventory(**kwargs) -> list[dict]:
    from crate.db.queries.genre_facet_inventory import list_facet_inventory

    rows = list_facet_inventory(
        query="catinv", dimension=None, limit=100, offset=0, **kwargs
    )
    return [
        {key: value for key, value in row.items() if key != "total_count"}
        for row in rows
    ]


def test_active_catalog_rows_join_the_inventory_once_per_artist(pg_db, test_app):
    from crate.db.tx import transaction_scope

    hybrid_artist = _hybrid_tag_artist("a")
    with transaction_scope() as session:
        catalog_artist = _artist(
            session, "Catinv Catalog Artist", "catinv-catalog-artist"
        )
        inactive_artist = _artist(
            session, "Catinv Inactive Artist", "catinv-inactive-artist"
        )
        # The same artist gets the value from both its hybrid tag and the catalog.
        _catalog_facet(session, hybrid_artist, **SCENE)
        _catalog_facet(session, catalog_artist, **SCENE, confidence="medium")
        _catalog_facet(session, inactive_artist, **SCENE, active=False)
        # A value that only an inactive catalog row carries is not a facet.
        _catalog_facet(
            session,
            inactive_artist,
            dimension="origin",
            slug="catinv-hidden-origin",
            name="Catinv Hidden Origin",
            active=False,
        )

    assert _inventory() == [
        {**SCENE, "artist_count": 2, "hybrid_count": 1, "aliases": []}
    ]

    response = test_app.get(
        f"/api/genres/taxonomy/facets/scene/{SCENE['slug']}/sources"
    )
    assert response.status_code == 200
    artists = {
        item["artist_id"]: item
        for item in response.json()["items"]
        if item["kind"] == "artist"
    }
    assert set(artists) == {hybrid_artist, catalog_artist}
    both = artists[hybrid_artist]["facets"]
    assert sorted(facet["provenance"] for facet in both) == ["catalog", "hybrid_tag"]
    catalog_facet = next(facet for facet in both if facet["provenance"] == "catalog")
    assert catalog_facet["confidence"] == "high"
    assert catalog_facet["rationale"] == f"catalog:{CATALOG_VERSION}"
    assert catalog_facet["provenance_model"] is None
    assert catalog_facet["source_reference"] is None
    assert [facet["confidence"] for facet in artists[catalog_artist]["facets"]] == [
        "medium"
    ]


def test_inventory_filters_values_by_provenance(pg_db, test_app):
    from crate.db.repositories.artist_facets import replace_artist_facets
    from crate.db.tx import transaction_scope

    hybrid_artist = _hybrid_tag_artist("b")
    with transaction_scope() as session:
        curated_artist = _artist(
            session, "Catinv Curated Artist", "catinv-curated-artist"
        )
        replace_artist_facets(
            curated_artist,
            [
                {
                    "type": "era",
                    "value": "Catinv Era",
                    "confidence": "high",
                    "rationale": "test fixture",
                }
            ],
            session=session,
        )
        catalog_artist = _artist(
            session, "Catinv Catalog Artist", "catinv-catalog-artist"
        )
        _catalog_facet(session, hybrid_artist, **SCENE)
        _catalog_facet(session, catalog_artist, **SCENE)
        _catalog_facet(
            session,
            catalog_artist,
            dimension="origin",
            slug="catinv-origin",
            name="Catinv Origin",
        )

    def keys(rows: list[dict]) -> list[tuple[str, str, int, int]]:
        return [
            (row["dimension"], row["slug"], row["artist_count"], row["hybrid_count"])
            for row in rows
        ]

    assert keys(_inventory()) == [
        ("era", "catinv-era", 1, 0),
        ("origin", "catinv-origin", 1, 0),
        ("scene", "catinv-scene", 2, 1),
    ]
    assert keys(_inventory(provenance=None)) == keys(_inventory())
    assert keys(_inventory(provenance="curated")) == [("era", "catinv-era", 1, 0)]
    # Counts follow the filter: only the hybrid-tag artist and the hybrid mapping.
    assert keys(_inventory(provenance="hybrid")) == [("scene", "catinv-scene", 1, 1)]
    assert keys(_inventory(provenance="catalog")) == [
        ("origin", "catinv-origin", 1, 0),
        ("scene", "catinv-scene", 2, 0),
    ]

    inventory = "/api/genres/taxonomy/facets"
    response = test_app.get(inventory, params={"q": "catinv", "provenance": "catalog"})
    assert response.status_code == 200
    assert [item["slug"] for item in response.json()["items"]] == [
        "catinv-origin",
        "catinv-scene",
    ]
    assert response.json()["total_count"] == 2
    assert len(test_app.get(inventory, params={"q": "catinv"}).json()["items"]) == 3
    assert (
        test_app.get(inventory, params={"q": "catinv", "provenance": "ai"}).status_code
        == 422
    )


def test_catalog_rows_resolve_merged_spellings_to_the_canonical_value(pg_db):
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        facet_id = session.execute(
            text(
                "INSERT INTO genre_taxonomy_facet_values (dimension, slug, name) "
                "VALUES ('era', 'catinv-1980s', 'Catinv 1980s') RETURNING id"
            )
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO genre_taxonomy_facet_aliases "
                "(dimension, alias_slug, alias_name, facet_id) "
                "VALUES ('era', 'catinv-80s', 'Catinv 80s', :facet_id)"
            ),
            {"facet_id": facet_id},
        )
        artist_id = _artist(session, "Catinv Alias Artist", "catinv-alias-artist")
        _catalog_facet(
            session, artist_id, dimension="era", slug="catinv-80s", name="Catinv 80s"
        )

    assert _inventory() == [
        {
            "dimension": "era",
            "slug": "catinv-1980s",
            "name": "Catinv 1980s",
            "artist_count": 1,
            "hybrid_count": 0,
            "aliases": [{"slug": "catinv-80s", "name": "Catinv 80s"}],
        }
    ]


def test_empty_or_inactive_catalog_leaves_the_inventory_unchanged(pg_db):
    from crate.db.tx import transaction_scope

    hybrid_artist = _hybrid_tag_artist("c")
    before = _inventory()
    assert before == [{**SCENE, "artist_count": 1, "hybrid_count": 1, "aliases": []}]
    with transaction_scope() as session:
        _catalog_facet(session, hybrid_artist, **SCENE, active=False)
    assert _inventory() == before
    assert _inventory(provenance="catalog") == []


def test_duplicate_suggestions_skip_values_only_the_catalog_carries(pg_db, test_app):
    from crate.db.repositories.artist_facets import replace_artist_facets
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        curated_artist = _artist(
            session, "Catinv Curated Artist", "catinv-curated-artist"
        )
        replace_artist_facets(
            curated_artist,
            [
                {
                    "type": "label",
                    "value": "Catinvlabel Records",
                    "confidence": "high",
                    "rationale": "test fixture",
                }
            ],
            session=session,
        )
        catalog_artist = _artist(
            session, "Catinv Catalog Artist", "catinv-catalog-artist"
        )
        # Merging needs a curated value; the catalog owns its rows and a merge
        # would leave them behind.
        _catalog_facet(
            session,
            catalog_artist,
            dimension="label",
            slug="catinvlabel",
            name="Catinvlabel",
        )

    assert {row["slug"] for row in _inventory()} == {
        "catinvlabel",
        "catinvlabel-records",
    }
    response = test_app.get(
        "/api/genres/taxonomy/facet-duplicates", params={"dimension": "label"}
    )
    assert response.status_code == 200
    slugs = {
        slug
        for pair in response.json()["items"]
        for slug in (pair["left"]["slug"], pair["right"]["slug"])
    }
    assert "catinvlabel" not in slugs
