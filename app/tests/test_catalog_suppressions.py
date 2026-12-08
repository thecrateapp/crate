"""Catalog facet suppressions: a hidden value stays out of Crate, and back again."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text

from crate.db.tx import transaction_scope
from tests.conftest import PG_AVAILABLE
from tests.test_catalog_facets_repository import (
    ACTIVE,
    VERSION,
    _artist,
    _change,
    _rows,
    _seed_rows,
    _value,
)

pg_only = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")


def _flags(artist_id: int) -> dict[str, bool]:
    return {row["slug"]: row["active"] for row in _rows(artist_id)}


def _assigned(artist_id: int) -> set[tuple[str, str]]:
    with transaction_scope() as session:
        rows = session.execute(
            text(
                "SELECT dimension, slug FROM artist_facet_assignments "
                "WHERE artist_id = :id"
            ),
            {"id": artist_id},
        )
        return {(row.dimension, row.slug) for row in rows}


def _suppress(slug="madchester", *, mode="hidden", min_confidence=None, **extra):
    from crate.db.repositories import catalog_suppressions as repo

    return repo.set_suppression(
        extra.pop("dimension", "origin"),
        slug,
        mode=mode,
        min_confidence=min_confidence,
        reason=extra.pop("reason", "too broad"),
        actor_id=None,
        active_by_dimension=extra.pop("active_by_dimension", ACTIVE),
        catalog_version=VERSION,
    )


@pg_only
def test_hidden_suppression_deactivates_all_rows_of_the_value(pg_db):
    first, second, other = _artist("Sup A"), _artist("Sup B"), _artist("Sup C")
    _seed_rows(first, [("origin", "madchester", "high"), ("origin", "c86", "high")])
    _seed_rows(second, [("origin", "madchester", "medium")])
    _seed_rows(other, [("origin", "c86", "high")])

    result = _suppress()

    assert result["turned_inactive"] == 2
    assert result["turned_active"] == 0
    assert _flags(first) == {"madchester": False, "c86": True}
    assert _flags(second) == {"madchester": False}
    assert _flags(other) == {"c86": True}
    assert ("origin", "madchester") not in _assigned(first)
    assert ("origin", "c86") in _assigned(first)


@pg_only
def test_min_confidence_suppression_keeps_higher_rows(pg_db):
    high, medium = _artist("Sup High"), _artist("Sup Medium")
    _seed_rows(high, [("origin", "madchester", "high")])
    _seed_rows(medium, [("origin", "madchester", "medium")])

    _suppress(mode="min_confidence", min_confidence="high")

    assert _flags(high) == {"madchester": True}
    assert _flags(medium) == {"madchester": False}


@pg_only
def test_sweep_after_suppression_keeps_value_inactive(pg_db):
    from crate.catalog_brain.engine import run_sweep
    from tests.test_catalog_brain_engine import FakeCatalog, _facet
    from tests.test_catalog_brain_engine import _artist as engine_artist

    artist = engine_artist(f"Sup Sweep {uuid4().hex[:6]}", f"mbid-{uuid4().hex[:12]}")
    _suppress()
    catalog = FakeCatalog(
        {artist["mbid"]: [_facet("origin", "Madchester"), _facet("origin", "Irun")]}
    )

    run_sweep([artist], catalog.client(), kind="sweep", mode="auto")

    flags = _flags(artist["id"])
    assert flags["madchester"] is False
    assert flags["irun"] is True


@pg_only
def test_policy_change_does_not_reactivate_suppressed(pg_db):
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist("Sup Policy")
    _seed_rows(artist_id, [("origin", "madchester", "high"), ("origin", "c86", "low")])
    _suppress()
    looser = {**ACTIVE, "origin": {"high", "medium", "low"}}

    result = repo.record_policy_change(looser, catalog_version=VERSION)

    assert result["turned_active"] == 1  # only c86; madchester stays hidden
    assert _flags(artist_id) == {"madchester": False, "c86": True}
    repo.reevaluate_active(looser)
    assert _flags(artist_id)["madchester"] is False


@pg_only
def test_undo_of_older_batch_does_not_reactivate_suppressed(pg_db):
    from crate.db.queries.catalog_facets import catalog_rows
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist("Sup Undo")
    _seed_rows(artist_id, [("origin", "madchester", "high")])
    before = catalog_rows([artist_id])[artist_id][0]
    assert before["active"] is True
    update = repo.create_batch("refresh", "auto", "2026-12-20")
    repo.record_changes(
        update,
        [
            _change(
                artist_id,
                "origin",
                "madchester",
                "update",
                before=before,
                after=_value("madchester", "medium", catalog_version="2026-12-20"),
            )
        ],
    )
    repo.apply_batch(update, active_by_dimension=ACTIVE)
    _suppress()

    # Undoing the update restores a row whose snapshot says active=true.
    repo.undo_batch(update)

    restored = _rows(artist_id)
    assert [(row["slug"], row["confidence"]) for row in restored] == [
        ("madchester", "high")
    ]
    assert _flags(artist_id) == {"madchester": False}


@pg_only
def test_clearing_suppression_restores_previous_active_flags_exactly(pg_db):
    from crate.db.repositories import catalog_suppressions as repo

    artists = [_artist(f"Sup Clear {index}") for index in range(3)]
    _seed_rows(artists[0], [("origin", "madchester", "high")])
    _seed_rows(artists[1], [("origin", "madchester", "medium")])
    _seed_rows(artists[2], [("origin", "madchester", "low")])  # inactive by policy
    before = [_flags(artist) for artist in artists]
    assert before == [
        {"madchester": True},
        {"madchester": True},
        {"madchester": False},
    ]

    _suppress()
    assert [_flags(artist) for artist in artists] == [{"madchester": False}] * 3

    cleared = repo.clear_suppression(
        "origin",
        "madchester",
        actor_id=None,
        active_by_dimension=ACTIVE,
        catalog_version=VERSION,
    )

    assert cleared is not None
    assert cleared["turned_active"] == 2
    assert [_flags(artist) for artist in artists] == before
    assert (
        repo.clear_suppression(
            "origin",
            "madchester",
            actor_id=None,
            active_by_dimension=ACTIVE,
            catalog_version=VERSION,
        )
        is None
    )


@pg_only
def test_manual_and_hybrid_tag_values_untouched(pg_db):
    token = uuid4().hex[:8]
    manual, hybrid = _artist(f"Sup Manual {token}"), _artist(f"Sup Hybrid {token}")
    _seed_rows(manual, [("origin", "madchester", "high")])
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO library_artist_facets "
                "(artist_id, dimension, slug, name, confidence, provenance) "
                "VALUES (:id, 'origin', 'madchester', 'Madchester', 'high', 'manual')"
            ),
            {"id": manual},
        )
        genre_id = session.execute(
            text("INSERT INTO genres (name, slug) VALUES (:name, :slug) RETURNING id"),
            {"name": f"sup-tag-{token}", "slug": f"sup-tag-{token}"},
        ).scalar_one()
        name = session.execute(
            text("SELECT name FROM library_artists WHERE id = :id"), {"id": hybrid}
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO artist_genres (artist_name, genre_id, source) "
                "VALUES (:name, :genre_id, 'test')"
            ),
            {"name": name, "genre_id": genre_id},
        )
        session.execute(
            text(
                "INSERT INTO genre_taxonomy_raw_tag_classifications "
                "(genre_id, classification) VALUES (:genre_id, 'hybrid')"
            ),
            {"genre_id": genre_id},
        )
        facet_id = session.execute(
            text(
                "INSERT INTO genre_taxonomy_facet_values (dimension, slug, name) "
                "VALUES ('origin', 'madchester', 'Madchester') "
                "ON CONFLICT (dimension, slug) DO UPDATE SET name = EXCLUDED.name "
                "RETURNING id"
            )
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO genre_taxonomy_raw_tag_facets (genre_id, facet_id) "
                "VALUES (:genre_id, :facet_id)"
            ),
            {"genre_id": genre_id, "facet_id": facet_id},
        )
    assert ("origin", "madchester") in _assigned(hybrid)

    _suppress()

    assert _flags(manual) == {"madchester": False}  # the catalog row is hidden...
    assert ("origin", "madchester") in _assigned(manual)  # ...the manual one stays
    assert ("origin", "madchester") in _assigned(hybrid)  # ...and so does the tag's


@pg_only
def test_suppression_change_records_policy_batch_with_before_and_after(pg_db):
    from crate.db.queries.catalog_facets import batch
    from crate.db.queries.catalog_suppressions import (
        suppression_for,
        suppression_history,
        suppressions,
    )
    from crate.db.repositories import catalog_suppressions as repo

    artist_id = _artist("Sup Batch")
    _seed_rows(artist_id, [("origin", "madchester", "high")])

    hidden = _suppress(reason="too broad")
    stored = batch(hidden["batch_id"])
    assert stored["kind"] == "policy"
    assert stored["status"] == "applied"
    assert stored["summary"]["suppression"] == {
        "dimension": "origin",
        "slug": "madchester",
        "before": None,
        "after": {"mode": "hidden", "min_confidence": None},
    }
    assert stored["summary"]["turned_inactive"] == 1
    assert suppression_for("origin", "madchester")["reason"] == "too broad"
    assert [item["slug"] for item in suppressions()] == ["madchester"]
    assert suppressions()[0]["affected_artists"] == 1

    changed = _suppress(mode="min_confidence", min_confidence="high", reason="meh")
    summary = batch(changed["batch_id"])["summary"]["suppression"]
    assert summary["before"] == {"mode": "hidden", "min_confidence": None}
    assert summary["after"] == {"mode": "min_confidence", "min_confidence": "high"}

    cleared = repo.clear_suppression(
        "origin",
        "madchester",
        actor_id=None,
        active_by_dimension=ACTIVE,
        catalog_version=VERSION,
    )
    assert cleared is not None
    assert batch(cleared["batch_id"])["summary"]["suppression"]["after"] is None
    assert suppression_for("origin", "madchester") is None
    history = suppression_history("origin", "madchester")
    assert [item["id"] for item in history] == [
        cleared["batch_id"],
        changed["batch_id"],
        hidden["batch_id"],
    ]
