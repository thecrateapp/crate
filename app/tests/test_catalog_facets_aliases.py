"""Catalog values are written under their canonical spelling, and merges follow them."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text

from crate.db.tx import read_scope, transaction_scope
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

    canonical = _value("scene", "madchester")
    _alias("scene", "manchester-scene", canonical)
    artist = _engine_artist()

    _sweep(artist, _facet("scene", "Manchester-Scene"))

    assert _slugs(artist["id"]) == {"madchester": ("high", True)}


def test_rejection_of_alias_blocks_canonical_value(pg_db):
    from crate.db.repositories import catalog_facets as repo
    from tests.test_catalog_brain_engine import _facet

    canonical = _value("scene", "madchester")
    _alias("scene", "manchester-scene", canonical)
    artist = _engine_artist()
    repo.reject(artist["id"], [("scene", "manchester-scene")])

    _sweep(artist, _facet("scene", "Madchester"))

    assert _slugs(artist["id"]) == {}


def test_merge_rewrites_catalog_rows_rejections_and_suppressions(pg_db):
    from crate.db.queries.catalog_suppressions import suppression_for
    from crate.db.repositories import catalog_facets as facets
    from crate.db.repositories import catalog_suppressions as suppressions
    from crate.db.repositories.artist_facet_values import merge_artist_facet_values

    _value("scene", "mad-chester")
    _value("scene", "madchester")
    carrier, rejecter = _artist("Merge Carrier"), _artist("Merge Rejecter")
    _seed_rows(carrier, [("scene", "mad-chester", "high")])
    facets.reject(rejecter, [("scene", "mad-chester")])
    suppressions.set_suppression(
        "scene",
        "mad-chester",
        mode="hidden",
        min_confidence=None,
        reason="duplicate spelling",
        actor_id=None,
        active_by_dimension=ACTIVE,
        catalog_version=VERSION,
    )

    result = merge_artist_facet_values(
        "scene", "mad-chester", "madchester", active_by_dimension=ACTIVE
    )

    assert result is not None
    assert result["catalog"] == {
        "catalog_rows": 1,
        "rejections": 1,
        "suppression": "moved",
    }
    # The moved row follows the suppression that moved with it: hidden.
    assert _slugs(carrier) == {"madchester": ("high", False)}
    assert _rejections(rejecter) == {("scene", "madchester")}
    assert suppression_for("scene", "mad-chester") is None
    moved = suppression_for("scene", "madchester")
    assert moved is not None
    assert moved["mode"] == "hidden"


def test_merge_conflict_keeps_target_rows(pg_db):
    from crate.db.queries.catalog_suppressions import suppression_for
    from crate.db.repositories import catalog_suppressions as suppressions
    from crate.db.repositories.artist_facet_values import merge_artist_facet_values

    _value("scene", "east-bay")
    _value("scene", "eastbay")
    target_higher, source_higher = _artist("Both A"), _artist("Both B")
    _seed_rows(
        target_higher, [("scene", "east-bay", "high"), ("scene", "eastbay", "medium")]
    )
    _seed_rows(
        source_higher, [("scene", "east-bay", "medium"), ("scene", "eastbay", "high")]
    )
    for slug in ("east-bay", "eastbay"):
        suppressions.set_suppression(
            "scene",
            slug,
            mode="hidden",
            min_confidence=None,
            reason=f"reason {slug}",
            actor_id=None,
            active_by_dimension=ACTIVE,
            catalog_version=VERSION,
        )

    result = merge_artist_facet_values(
        "scene", "eastbay", "east-bay", active_by_dimension=ACTIVE
    )

    assert result is not None
    assert result["catalog"]["suppression"] == "target_kept"
    # One row per artist, at the higher confidence.
    assert set(_slugs(target_higher)) == {"east-bay"}
    assert _slugs(target_higher)["east-bay"][0] == "high"
    assert _slugs(source_higher)["east-bay"][0] == "high"
    assert suppression_for("scene", "eastbay") is None
    kept = suppression_for("scene", "east-bay")
    assert kept is not None
    assert kept["reason"] == "reason east-bay"


def test_next_sweep_does_not_restore_merged_slug(pg_db):
    from crate.db.repositories.artist_facet_values import merge_artist_facet_values
    from tests.test_catalog_brain_engine import _facet

    _value("scene", "east-bay")
    _value("scene", "eastbay")
    artist = _engine_artist()
    _sweep(artist, _facet("scene", "Eastbay"))
    assert set(_slugs(artist["id"])) == {"eastbay"}
    merge_artist_facet_values(
        "scene", "eastbay", "east-bay", active_by_dimension=ACTIVE
    )
    assert set(_slugs(artist["id"])) == {"east-bay"}

    _sweep(artist, _facet("scene", "Eastbay"))

    assert set(_slugs(artist["id"])) == {"east-bay"}


def test_label_values_can_be_merged_after_182(pg_db):
    from crate.db.repositories.artist_facet_values import merge_artist_facet_values

    _value("label", "4ad-records")
    _value("label", "4ad")
    artist = _artist("Label Merge")
    _seed_rows(artist, [("label", "4ad-records", "high")])

    result = merge_artist_facet_values(
        "label", "4ad-records", "4ad", active_by_dimension=ACTIVE
    )

    assert result is not None
    assert set(_slugs(artist)) == {"4ad"}


def test_merge_warns_when_source_is_registry_entry(test_app, pg_db, monkeypatch):
    from crate.db.repositories.catalog_registry import record_sync, replace_version

    async def resolve_user(self, request):
        with read_scope() as session:
            uid = session.execute(text("SELECT min(id) FROM users")).scalar_one()
        return {"id": uid, "role": "admin", "username": "merge-admin"}

    monkeypatch.setattr("crate.api.auth.AuthMiddleware.resolve_user", resolve_user)
    monkeypatch.setattr(
        "crate.api.permissions.has_capability", lambda user, cap: bool(user)
    )
    _value("scene", "mad-chester")
    _value("scene", "madchester")
    _value("scene", "unlisted-a")
    _value("scene", "unlisted-b")
    replace_version(
        VERSION,
        [
            {
                "kind": "scene",
                "entry_key": "mad-chester",
                "state": "published",
                "slug": "mad-chester",
                "name": "Mad Chester",
                "mark": "fixed",
                "record": {},
                "evidence": {},
            }
        ],
    )
    record_sync("ok", catalog_version=VERSION, registry_hash="h", counts={})
    path = "/api/genres/taxonomy/facets/merge"

    warned = test_app.post(
        path,
        json={
            "dimension": "scene",
            "source_slug": "mad-chester",
            "target_slug": "madchester",
        },
    )
    quiet = test_app.post(
        path,
        json={
            "dimension": "scene",
            "source_slug": "unlisted-a",
            "target_slug": "unlisted-b",
        },
    )

    assert warned.status_code == 200
    assert warned.json()["registry_warning"] == (
        "The catalog keeps publishing mad-chester; Crate only translates it."
    )
    assert quiet.status_code == 200
    assert quiet.json()["registry_warning"] is None
    with transaction_scope() as session:
        session.execute(text("DELETE FROM catalog_registry_entries"))
        session.execute(
            text("DELETE FROM settings WHERE key = 'catalog_registry.last_sync'")
        )
