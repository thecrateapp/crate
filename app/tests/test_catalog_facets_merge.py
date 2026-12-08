"""Artist merge: catalog facets, rejections, states and batch changes follow the artist."""

from uuid import uuid4

import pytest
from crate.db.tx import transaction_scope
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

pg_only = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

VERSION = "2026-12-05"
CATALOG_TABLES = (
    "library_artist_catalog_facets",
    "library_artist_catalog_rejections",
    "library_artist_catalog_state",
    "catalog_facet_batch_changes",
)


def _artist(name: str) -> int:
    with transaction_scope() as session:
        return session.execute(
            text(
                "INSERT INTO library_artists (name, slug) VALUES (:name, :slug) "
                "RETURNING id"
            ),
            {"name": name, "slug": uuid4().hex[:12]},
        ).scalar_one()


def _batch() -> int:
    with transaction_scope() as session:
        return session.execute(
            text("""
                INSERT INTO catalog_facet_batches (kind, mode, status, catalog_version)
                VALUES ('sweep', 'auto', 'applied', :version)
                RETURNING id
            """),
            {"version": VERSION},
        ).scalar_one()


def _catalog(
    artist_id: int,
    dimension: str,
    slug: str,
    confidence: str = "high",
    *,
    active: bool = True,
    batch_id: int | None = None,
) -> None:
    with transaction_scope() as session:
        session.execute(
            text("""
                INSERT INTO library_artist_catalog_facets
                    (artist_id, dimension, slug, name, confidence, sources,
                     active, catalog_version, batch_id)
                VALUES (:artist_id, :dimension, :slug, :name, :confidence,
                        '["mb"]'::jsonb, :active, :version, :batch_id)
            """),
            {
                "artist_id": artist_id,
                "dimension": dimension,
                "slug": slug,
                "name": slug.replace("-", " "),
                "confidence": confidence,
                "active": active,
                "version": VERSION,
                "batch_id": batch_id,
            },
        )


def _curated(artist_id: int, dimension: str, slug: str) -> None:
    with transaction_scope() as session:
        session.execute(
            text("""
                INSERT INTO library_artist_facets
                    (artist_id, dimension, slug, name, confidence, provenance)
                VALUES (:artist_id, :dimension, :slug, :name, 'high', 'manual')
            """),
            {
                "artist_id": artist_id,
                "dimension": dimension,
                "slug": slug,
                "name": slug.replace("-", " "),
            },
        )


def _rejection(artist_id: int, dimension: str, slug: str) -> None:
    with transaction_scope() as session:
        session.execute(
            text("""
                INSERT INTO library_artist_catalog_rejections (artist_id, dimension, slug)
                VALUES (:artist_id, :dimension, :slug)
            """),
            {"artist_id": artist_id, "dimension": dimension, "slug": slug},
        )


def _state(artist_id: int, status: str) -> None:
    with transaction_scope() as session:
        session.execute(
            text("""
                INSERT INTO library_artist_catalog_state
                    (artist_id, status, name_match, catalog_version)
                VALUES (:artist_id, :status, TRUE, :version)
            """),
            {"artist_id": artist_id, "status": status, "version": VERSION},
        )


def _change(batch_id: int, artist_id: int, dimension: str, slug: str, note: str):
    with transaction_scope() as session:
        session.execute(
            text("""
                INSERT INTO catalog_facet_batch_changes
                    (batch_id, artist_id, dimension, slug, action, after)
                VALUES (:batch_id, :artist_id, :dimension, :slug, 'add',
                        CAST(:after AS jsonb))
            """),
            {
                "batch_id": batch_id,
                "artist_id": artist_id,
                "dimension": dimension,
                "slug": slug,
                "after": f'{{"note": "{note}"}}',
            },
        )


def _catalog_rows(artist_id: int) -> dict[tuple[str, str], dict]:
    with transaction_scope() as session:
        rows = (
            session.execute(
                text("""
                    SELECT dimension, slug, confidence, active, batch_id
                    FROM library_artist_catalog_facets
                    WHERE artist_id = :artist_id
                """),
                {"artist_id": artist_id},
            )
            .mappings()
            .all()
        )
    return {
        (row["dimension"], row["slug"]): {
            "confidence": row["confidence"],
            "active": row["active"],
            "batch_id": row["batch_id"],
        }
        for row in rows
    }


def _keys(table: str, artist_id: int) -> set[tuple[str, str]]:
    with transaction_scope() as session:
        rows = session.execute(
            text(f"SELECT dimension, slug FROM {table} WHERE artist_id = :artist_id"),
            {"artist_id": artist_id},
        ).all()
    return {(str(dimension), str(slug)) for dimension, slug in rows}


def _state_of(artist_id: int) -> str | None:
    with transaction_scope() as session:
        return session.execute(
            text(
                "SELECT status FROM library_artist_catalog_state "
                "WHERE artist_id = :artist_id"
            ),
            {"artist_id": artist_id},
        ).scalar_one_or_none()


def _changes(batch_id: int) -> dict[tuple[int, str, str], str]:
    with transaction_scope() as session:
        rows = session.execute(
            text("""
                SELECT artist_id, dimension, slug, after ->> 'note'
                FROM catalog_facet_batch_changes
                WHERE batch_id = :batch_id
            """),
            {"batch_id": batch_id},
        ).all()
    return {
        (int(artist), str(dimension), str(slug)): str(note)
        for artist, dimension, slug, note in rows
    }


def _merge(source: str, target: str) -> None:
    from crate.db.jobs.repair import merge_artist_into_artist

    merge_artist_into_artist(source, target, f"/music/{source}", f"/music/{target}")


@pg_only
def test_merge_moves_catalog_rows_state_and_rejections_to_the_target(pg_db):
    source = _artist("Merge Source")
    target = _artist("Merge Target")
    source_batch, target_batch = _batch(), _batch()

    # Target: its own catalog rows, a curated value, a rejection and a state.
    _catalog(target, "origin", "irun", "high", batch_id=target_batch)
    _catalog(target, "label", "c86", "medium", batch_id=target_batch)
    _catalog(target, "origin", "olympia", "high", batch_id=target_batch)
    _curated(target, "era", "1990s")
    _rejection(target, "label", "sub-pop")
    _state(target, "found")

    # Source: one row per merge case.
    _catalog(source, "origin", "irun", "medium", batch_id=source_batch)  # conflict
    _catalog(source, "label", "madchester", "low", active=False, batch_id=source_batch)
    _catalog(source, "label", "k-records", "high", batch_id=source_batch)
    # Curated on the target, then rejected by the target.
    _catalog(source, "era", "1990s", "high", batch_id=source_batch)
    _catalog(source, "label", "sub-pop", "high", batch_id=source_batch)
    _curated(source, "origin", "olympia")  # becomes curated on target
    _rejection(source, "label", "grunge")
    _rejection(source, "label", "c86")  # a person rejected what the target holds
    _rejection(source, "label", "sub-pop")  # conflict
    _state(source, "mismatch")

    _merge("Merge Source", "Merge Target")

    assert _catalog_rows(target) == {
        # Conflict: the target keeps its own row.
        ("origin", "irun"): {
            "confidence": "high",
            "active": True,
            "batch_id": target_batch,
        },
        # Moved rows keep their confidence, activity and owning batch.
        ("label", "madchester"): {
            "confidence": "low",
            "active": False,
            "batch_id": source_batch,
        },
        ("label", "k-records"): {
            "confidence": "high",
            "active": True,
            "batch_id": source_batch,
        },
        # Not moved: era/1990s is curated, label/sub-pop rejected on the target.
        # Dropped: origin/olympia is now curated, scene/c86 now rejected.
    }
    assert _keys("library_artist_facets", target) == {
        ("era", "1990s"),
        ("origin", "olympia"),
    }
    assert _keys("library_artist_catalog_rejections", target) == {
        ("label", "sub-pop"),
        ("label", "grunge"),
        ("label", "c86"),
    }
    # The target keeps its own state.
    assert _state_of(target) == "found"


@pg_only
def test_deleting_source_artist_does_not_leave_orphans(pg_db):
    source = _artist("Orphan Source")
    target = _artist("Orphan Target")
    shared_batch, source_batch = _batch(), _batch()

    _catalog(source, "origin", "irun", batch_id=shared_batch)
    _catalog(source, "label", "c86", batch_id=source_batch)
    _rejection(source, "label", "sub-pop")
    _state(source, "found")
    # One sweep planned the same value for both artists, and one only for the source.
    _change(shared_batch, source, "origin", "irun", "source")
    _change(shared_batch, target, "origin", "irun", "target")
    _change(source_batch, source, "label", "c86", "source")

    _merge("Orphan Source", "Orphan Target")

    with transaction_scope() as session:
        assert (
            session.execute(
                text("SELECT COUNT(*) FROM library_artists WHERE id = :id"),
                {"id": source},
            ).scalar_one()
            == 0
        )
        for table in CATALOG_TABLES:
            left = session.execute(
                text(f"SELECT COUNT(*) FROM {table} WHERE artist_id = :id"),
                {"id": source},
            ).scalar_one()
            assert left == 0, table

    # Everything followed the artist: the target had no state of its own.
    assert set(_catalog_rows(target)) == {("origin", "irun"), ("label", "c86")}
    assert _keys("library_artist_catalog_rejections", target) == {("label", "sub-pop")}
    assert _state_of(target) == "found"
    # The colliding change keeps the target's own; the other moves.
    assert _changes(shared_batch) == {(target, "origin", "irun"): "target"}
    assert _changes(source_batch) == {(target, "label", "c86"): "source"}
