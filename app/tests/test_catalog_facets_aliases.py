"""Catalog values are written under their canonical spelling, and merges follow them."""

from __future__ import annotations

from uuid import uuid4

import pytest
from crate.db.tx import read_scope, transaction_scope
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE
from tests.test_catalog_facets_repository import (
    ACTIVE,
    VERSION,
    _artist,
    _rows,
    _seed_rows,
)

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")


def _value(dimension: str, slug: str) -> int:
    with transaction_scope() as session:
        return session.execute(
            text(
                "INSERT INTO genre_taxonomy_facet_values (dimension, slug, name) "
                "VALUES (:dimension, :slug, :name) "
                "ON CONFLICT (dimension, slug) DO UPDATE SET name = EXCLUDED.name "
                "RETURNING id"
            ),
            {"dimension": dimension, "slug": slug, "name": slug.replace("-", " ")},
        ).scalar_one()


def _alias(dimension: str, alias_slug: str, facet_id: int) -> None:
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO genre_taxonomy_facet_aliases "
                "(dimension, alias_slug, alias_name, facet_id) "
                "VALUES (:dimension, :alias, :alias, :facet_id)"
            ),
            {"dimension": dimension, "alias": alias_slug, "facet_id": facet_id},
        )


def _rejections(artist_id: int) -> set[tuple[str, str]]:
    with read_scope() as session:
        rows = session.execute(
            text(
                "SELECT dimension, slug FROM library_artist_catalog_rejections "
                "WHERE artist_id = :id"
            ),
            {"id": artist_id},
        )
        return {(row.dimension, row.slug) for row in rows}


def _slugs(artist_id: int) -> dict[str, tuple[str, bool]]:
    return {row["slug"]: (row["confidence"], row["active"]) for row in _rows(artist_id)}


def _engine_artist():
    from tests.test_catalog_brain_engine import _artist as engine_artist

    return engine_artist(f"Alias Artist {uuid4().hex[:6]}", f"mbid-{uuid4().hex[:12]}")


def _sweep(artist: dict, *facets: dict) -> None:
    from crate.catalog_brain.engine import run_sweep

    from tests.test_catalog_brain_engine import FakeCatalog

    catalog = FakeCatalog({artist["mbid"]: list(facets)})
    run_sweep([artist], catalog.client(), kind="sweep", mode="auto")


def test_sweep_writes_catalog_value_under_canonical_alias(pg_db):
    from tests.test_catalog_brain_engine import _facet

    canonical = _value("origin", "madchester")
    _alias("origin", "manchester-scene", canonical)
    artist = _engine_artist()

    _sweep(artist, _facet("origin", "Manchester-Scene"))

    assert _slugs(artist["id"]) == {"madchester": ("high", True)}


def test_rejection_of_alias_blocks_canonical_value(pg_db):
    from crate.db.repositories import catalog_facets as repo

    from tests.test_catalog_brain_engine import _facet

    canonical = _value("origin", "madchester")
    _alias("origin", "manchester-scene", canonical)
    artist = _engine_artist()
    repo.reject(artist["id"], [("origin", "manchester-scene")])

    _sweep(artist, _facet("origin", "Madchester"))

    assert _slugs(artist["id"]) == {}


def test_merge_rewrites_catalog_rows_rejections_and_suppressions(pg_db):
    from crate.db.queries.catalog_suppressions import suppression_for
    from crate.db.repositories import catalog_facets as facets
    from crate.db.repositories import catalog_suppressions as suppressions
    from crate.db.repositories.artist_facet_values import merge_artist_facet_values

    _value("origin", "mad-chester")
    _value("origin", "madchester")
    carrier, rejecter = _artist("Merge Carrier"), _artist("Merge Rejecter")
    _seed_rows(carrier, [("origin", "mad-chester", "high")])
    facets.reject(rejecter, [("origin", "mad-chester")])
    suppressions.set_suppression(
        "origin",
        "mad-chester",
        mode="hidden",
        min_confidence=None,
        reason="duplicate spelling",
        actor_id=None,
        active_by_dimension=ACTIVE,
        catalog_version=VERSION,
    )

    result = merge_artist_facet_values(
        "origin", "mad-chester", "madchester", active_by_dimension=ACTIVE
    )

    assert result is not None
    assert result["catalog"] == {
        "catalog_rows": 1,
        "rejections": 1,
        "suppression": "moved",
    }
    # The moved row follows the suppression that moved with it: hidden.
    assert _slugs(carrier) == {"madchester": ("high", False)}
    assert _rejections(rejecter) == {("origin", "madchester")}
    assert suppression_for("origin", "mad-chester") is None
    moved = suppression_for("origin", "madchester")
    assert moved is not None
    assert moved["mode"] == "hidden"


def test_merge_conflict_keeps_target_rows(pg_db):
    from crate.db.queries.catalog_suppressions import suppression_for
    from crate.db.repositories import catalog_suppressions as suppressions
    from crate.db.repositories.artist_facet_values import merge_artist_facet_values

    _value("origin", "east-bay")
    _value("origin", "eastbay")
    target_higher, source_higher = _artist("Both A"), _artist("Both B")
    _seed_rows(
        target_higher, [("origin", "east-bay", "high"), ("origin", "eastbay", "medium")]
    )
    _seed_rows(
        source_higher, [("origin", "east-bay", "medium"), ("origin", "eastbay", "high")]
    )
    for slug in ("east-bay", "eastbay"):
        suppressions.set_suppression(
            "origin",
            slug,
            mode="hidden",
            min_confidence=None,
            reason=f"reason {slug}",
            actor_id=None,
            active_by_dimension=ACTIVE,
            catalog_version=VERSION,
        )

    result = merge_artist_facet_values(
        "origin", "eastbay", "east-bay", active_by_dimension=ACTIVE
    )

    assert result is not None
    assert result["catalog"]["suppression"] == "target_kept"
    # One row per artist, at the higher confidence.
    assert set(_slugs(target_higher)) == {"east-bay"}
    assert _slugs(target_higher)["east-bay"][0] == "high"
    assert _slugs(source_higher)["east-bay"][0] == "high"
    assert suppression_for("origin", "eastbay") is None
    kept = suppression_for("origin", "east-bay")
    assert kept is not None
    assert kept["reason"] == "reason east-bay"


def test_next_sweep_does_not_restore_merged_slug(pg_db):
    from crate.db.repositories.artist_facet_values import merge_artist_facet_values

    from tests.test_catalog_brain_engine import _facet

    _value("origin", "east-bay")
    _value("origin", "eastbay")
    artist = _engine_artist()
    _sweep(artist, _facet("origin", "Eastbay"))
    assert set(_slugs(artist["id"])) == {"eastbay"}
    merge_artist_facet_values(
        "origin", "eastbay", "east-bay", active_by_dimension=ACTIVE
    )
    assert set(_slugs(artist["id"])) == {"east-bay"}

    _sweep(artist, _facet("origin", "Eastbay"))

    assert set(_slugs(artist["id"])) == {"east-bay"}


def test_label_values_use_entity_merge_after_183(pg_db):
    import pytest
    from crate.db.repositories.artist_facet_values import merge_artist_facet_values

    with pytest.raises(ValueError, match="/api/labels"):
        merge_artist_facet_values("label", "dischord-records", "dischord")


def test_merge_refuses_scene_registry_value(test_app, pg_db):
    response = test_app.post(
        "/api/genres/taxonomy/facets/merge",
        json={
            "dimension": "scene",
            "source_slug": "mad-chester",
            "target_slug": "madchester",
        },
    )
    assert response.status_code == 422
    assert "/api/scenes" in response.json()["detail"]
