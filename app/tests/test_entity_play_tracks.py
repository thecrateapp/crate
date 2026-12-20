"""The queue Play starts on a scene or label page: members only, interleaved."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from crate.db.queries.entity_play_tracks import list_entity_play_tracks
from crate.db.repositories.entities import add_alias, assign_artist, create_entity
from crate.db.repositories.library_album_upserts import upsert_album
from crate.db.repositories.library_artist_upserts import upsert_artist
from crate.db.repositories.library_track_upserts import upsert_track
from crate.db.tx import read_scope, transaction_scope
from tests.conftest import PG_AVAILABLE

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")


def _tracks(
    artist: str,
    popularity: list[int],
    *,
    album: str | None = None,
    folder: str | None = None,
) -> int:
    """One artist with one album holding a track per Last.fm play count."""
    upsert_artist({"name": artist})
    album_name = album or f"{artist} Record"
    album_path = f"/music/{folder or artist}/{album_name}"
    album_id = upsert_album(
        {"artist": artist, "name": album_name, "path": album_path, "year": "2020"}
    )
    for index in range(1, len(popularity) + 1):
        upsert_track(
            {
                "album_id": album_id,
                "artist": artist,
                "album": album_name,
                "filename": f"{index:02d}.flac",
                "title": f"{album_name} Song {index}",
                "track_number": index,
                "format": "flac",
                "duration": 200.0,
                "path": f"{album_path}/{index:02d}.flac",
            }
        )
    with transaction_scope() as session:
        for index, plays in enumerate(popularity, start=1):
            session.execute(
                text(
                    "UPDATE library_tracks SET lastfm_playcount = :plays "
                    "WHERE album_id = :album_id AND track_number = :number"
                ),
                {"plays": plays, "album_id": album_id, "number": index},
            )
    return album_id


def _artist_id(name: str) -> int:
    with read_scope() as session:
        return int(
            session.execute(
                text("SELECT id FROM library_artists WHERE name = :name"),
                {"name": name},
            ).scalar_one()
        )


def _entity(kind: str, name: str, members: list[str]) -> str:
    attributes = {"name": name, **({"kind": "collective"} if kind == "scene" else {})}
    entity = create_entity(kind, attributes, source="manual")
    for member in members:
        assign_artist(kind, _artist_id(member), entity["slug"], source="manual")
    return entity["slug"]


@pytest.fixture
def label(pg_db):
    _tracks("Alpha", [900, 800, 700, 600, 500, 400, 300])
    _tracks("Beta", [850, 150])
    # The look-alike: same sound, hugely popular, but not a member of the label.
    _tracks("Outsider", [9999, 9998, 9997])
    return _entity("label", "Test Records", ["Alpha", "Beta"])


def test_play_tracks_hold_only_members(label):
    rows = list_entity_play_tracks("label", label)

    assert {row["artist"] for row in rows} == {"Alpha", "Beta"}
    assert all(row["track_id"] and row["track_path"] for row in rows)


def test_play_tracks_interleave_artists_by_rank_then_popularity(label):
    rows = list_entity_play_tracks("label", label)

    assert [(row["artist"], row["popularity"]) for row in rows[:4]] == [
        ("Alpha", 900),
        ("Beta", 850),
        ("Alpha", 800),
        ("Beta", 150),
    ]
    ranks = [row["artist_track_rank"] for row in rows]
    assert ranks == sorted(ranks)


def test_play_tracks_cap_each_artist(label):
    rows = list_entity_play_tracks("label", label, per_artist=3)

    counts = {
        artist: sum(1 for row in rows if row["artist"] == artist)
        for artist in ("Alpha", "Beta")
    }
    assert counts == {"Alpha": 3, "Beta": 2}


def test_play_tracks_cap_each_artist_by_default(label):
    rows = list_entity_play_tracks("label", label)

    assert sum(1 for row in rows if row["artist"] == "Alpha") == 5


def test_play_tracks_honour_the_total_limit(label):
    assert len(list_entity_play_tracks("label", label, limit=4)) == 4


def test_play_tracks_resolve_an_alias(label):
    add_alias("label", label, "Test Rec")

    rows = list_entity_play_tracks("label", "test-rec")

    assert {row["artist"] for row in rows} == {"Alpha", "Beta"}


def test_play_tracks_work_for_scenes(pg_db):
    _tracks("Gamma", [500, 400])
    scene = _entity("scene", "Test Scene", ["Gamma"])

    rows = list_entity_play_tracks("scene", scene)

    assert [row["artist"] for row in rows] == ["Gamma", "Gamma"]


def test_play_tracks_skip_quarantined_and_hidden_media(pg_db):
    _tracks("Delta", [100])
    quarantined = _tracks("Delta", [5000], album="Quarantined Record")
    _tracks("Delta", [4000], album="Hidden Record", folder=".hidden")
    with transaction_scope() as session:
        session.execute(
            text("UPDATE library_albums SET quarantined_at = NOW() WHERE id = :id"),
            {"id": quarantined},
        )
    slug = _entity("label", "Quiet Records", ["Delta"])

    rows = list_entity_play_tracks("label", slug)

    assert [row["popularity"] for row in rows] == [100]


def test_play_tracks_of_an_unknown_or_empty_entity_are_empty(label):
    empty = _entity("label", "Empty Records", [])

    assert list_entity_play_tracks("label", "no-such-label") == []
    assert list_entity_play_tracks("label", empty) == []


def test_play_tracks_route_returns_the_radio_track_shape(test_app, label):
    response = test_app.get(f"/api/labels/{label}/tracks?limit=3")

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert len(items) == 3
    assert {"track_id", "track_path", "title", "artist", "album"} <= set(items[0])
    assert {item["artist"] for item in items} <= {"Alpha", "Beta"}


def test_play_tracks_route_answers_404_for_an_unknown_entity(test_app, pg_db):
    assert test_app.get("/api/labels/no-such-label/tracks").status_code == 404
    assert test_app.get("/api/scenes/no-such-scene/tracks").status_code == 404


def test_play_tracks_route_rejects_a_limit_over_the_cap(test_app, label):
    assert test_app.get(f"/api/labels/{label}/tracks?limit=101").status_code == 422
