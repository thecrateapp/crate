"""set_artist_mbid_if_missing only fills an empty MBID and respects locks."""

from __future__ import annotations

from sqlalchemy import text

from crate.db.repositories.field_locks import lock_fields
from crate.db.repositories.library_enrichment_writes import set_artist_mbid_if_missing
from crate.db.tx import read_scope, transaction_scope


def _artist_id(pg_db, name: str, **extra) -> int:
    pg_db.upsert_artist({"name": name, **extra})
    with read_scope() as session:
        return int(
            session.execute(
                text("SELECT id FROM library_artists WHERE name = :name"),
                {"name": name},
            ).scalar_one()
        )


def _row(artist_id: int):
    with read_scope() as session:
        return (
            session.execute(
                text("SELECT mbid, enriched_at FROM library_artists WHERE id = :id"),
                {"id": artist_id},
            )
            .mappings()
            .one()
        )


def test_sets_mbid_when_missing(pg_db):
    artist_id = _artist_id(pg_db, "Fresh Artist")
    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE library_artists SET enriched_at = '2020-01-01T00:00:00Z' "
                "WHERE id = :id"
            ),
            {"id": artist_id},
        )
    before = _row(artist_id)

    assert set_artist_mbid_if_missing(artist_id, "new-mbid") is True

    after = _row(artist_id)
    assert after["mbid"] == "new-mbid"
    assert after["enriched_at"] == before["enriched_at"]


def test_sets_mbid_when_blank(pg_db):
    artist_id = _artist_id(pg_db, "Blank Artist", mbid="")

    assert set_artist_mbid_if_missing(artist_id, "new-mbid") is True
    assert _row(artist_id)["mbid"] == "new-mbid"


def test_never_overwrites_existing_mbid(pg_db):
    artist_id = _artist_id(pg_db, "Known Artist", mbid="old-mbid")

    assert set_artist_mbid_if_missing(artist_id, "new-mbid") is False
    assert _row(artist_id)["mbid"] == "old-mbid"


def test_respects_mbid_field_lock(pg_db):
    artist_id = _artist_id(pg_db, "Locked Artist")
    lock_fields(entity_type="artist", entity_id=artist_id, field_names=["mbid"])

    assert set_artist_mbid_if_missing(artist_id, "new-mbid") is False
    assert not _row(artist_id)["mbid"]


def test_unknown_artist_returns_false(pg_db):
    assert set_artist_mbid_if_missing(987654321, "new-mbid") is False
