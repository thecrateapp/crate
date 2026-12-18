"""Deterministic listening history for stats projection tests and benchmarks."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text

from crate.db.repositories.library_album_upserts import upsert_album
from crate.db.repositories.library_artist_upserts import upsert_artist
from crate.db.repositories.library_track_upserts import upsert_track
from crate.db.tx import read_scope, transaction_scope

_ARTISTS = (
    ("Converge", "Metalcore", ("1998", "2001", "2017")),
    ("Birds In Row", "Post-Hardcore", ("2015", "2022")),
    ("Black Curse", "Black Metal", ("2020", "2024")),
    ("Dredg", "Post-Rock", ("2002", "2005")),
    ("Alcala Norte", "Post-Punk", ("2024",)),
    ("High Vis", "Hardcore", ("2019", "2022")),
)
_TRACKS_PER_ALBUM = 4


@dataclass(frozen=True)
class ListeningHistory:
    user_id: int
    track_ids: list[int]
    event_count: int


def seed_stats_library() -> list[int]:
    for artist_index, (artist, genre, years) in enumerate(_ARTISTS):
        upsert_artist({"name": artist})
        for album_index, year in enumerate(years):
            album_name = f"{artist} Record {album_index + 1}"
            album_path = f"/music/{artist}/{album_name}"
            album_id = upsert_album(
                {
                    "artist": artist,
                    "name": album_name,
                    "path": album_path,
                    "year": year,
                    "genre": genre,
                }
            )
            for track_number in range(1, _TRACKS_PER_ALBUM + 1):
                upsert_track(
                    {
                        "album_id": album_id,
                        "artist": artist,
                        "album": album_name,
                        "filename": f"{track_number:02d}.flac",
                        "title": f"{artist} Song {album_index + 1}.{track_number}",
                        "track_number": track_number,
                        "format": "flac",
                        "genre": genre,
                        "year": year,
                        "duration": 180.0 + track_number * 20 + artist_index * 7,
                        "path": f"{album_path}/{track_number:02d}.flac",
                    }
                )
    with transaction_scope() as session:
        session.execute(
            text(
                """
                UPDATE library_tracks
                SET energy = ((id * 37) % 100) / 100.0,
                    valence = ((id * 53) % 100) / 100.0,
                    danceability = ((id * 71) % 100) / 100.0,
                    bpm = 90 + (id * 13) % 90
                """
            )
        )
    with read_scope() as session:
        return [
            int(track_id)
            for track_id in session.execute(
                text("SELECT id FROM library_tracks ORDER BY id")
            ).scalars()
        ]


FACET_MBID = "6c2a7e2e-2f61-4f0e-9a51-3d3f5c2b7a10"


def _artist_ids(names: list[str]) -> dict[str, int]:
    with read_scope() as session:
        rows = session.execute(
            text("SELECT name, id FROM library_artists WHERE name = ANY(:names)"),
            {"names": names},
        ).all()
    return {row.name: int(row.id) for row in rows}


def hybrid_tag(slug: str, *, scene: str | None = None, label: str | None = None):
    """A hybrid raw tag linked to one scene or label, so tagged artists join it."""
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


def tag_artists(slug: str, artist_ids: list[int]) -> None:
    with transaction_scope() as session:
        session.execute(
            text(
                "UPDATE library_artists SET tags_json = jsonb_build_array(CAST(:slug AS text)) "
                "WHERE id = ANY(:ids)"
            ),
            {"slug": slug, "ids": artist_ids},
        )


def catalog_label(artist_id: int, label_slug: str, mbid: str) -> None:
    """An active catalog label facet resolved to the label through its MBID."""
    with transaction_scope() as session:
        session.execute(
            text("UPDATE labels SET musicbrainz_mbid = :mbid WHERE slug = :slug"),
            {"mbid": mbid, "slug": label_slug},
        )
        session.execute(
            text("""
                INSERT INTO library_artist_catalog_facets
                    (artist_id, dimension, slug, name, confidence, active,
                     catalog_version, label_mbid)
                VALUES (:artist, 'label', :slug, :slug, 'high', true, 'fixture', :mbid)
            """),
            {"artist": artist_id, "slug": label_slug, "mbid": mbid},
        )


def seed_stats_facets() -> dict[str, int]:
    """Scenes and labels over the stats library, through every assignment branch.

    Stored rows, a hybrid tag and an active catalog label; Converge reaches
    ``Deathwish`` through all three, so a rollup that does not deduplicate the
    membership counts its plays three times.
    """
    from crate.db.repositories.entities import assign_artist, create_entity

    ids = _artist_ids([artist for artist, _genre, _years in _ARTISTS])
    create_entity(
        "scene",
        {"name": "Boston Hardcore", "kind": "city", "place": "Boston"},
        source="manual",
    )
    create_entity(
        "scene",
        {"name": "European Post-Hardcore", "kind": "translocal"},
        source="manual",
    )
    create_entity("label", {"name": "Deathwish"}, source="manual")
    create_entity("label", {"name": "Relapse"}, source="manual")
    for artist in ("Converge", "High Vis"):
        assign_artist("scene", ids[artist], "boston-hardcore", source="manual")
    for artist in ("Converge", "Birds In Row", "Alcala Norte"):
        assign_artist("scene", ids[artist], "european-post-hardcore", source="manual")
    for artist in ("Converge", "Birds In Row"):
        assign_artist("label", ids[artist], "deathwish", source="manual")
    assign_artist("label", ids["Black Curse"], "relapse", source="manual")
    hybrid_tag("deathwish-tag", label="deathwish")
    tag_artists("deathwish-tag", [ids["Converge"], ids["High Vis"]])
    catalog_label(ids["Converge"], "deathwish", FACET_MBID)
    return ids


def seed_listening_history(
    *,
    user_id: int = 1,
    events: int = 500,
    days: int = 400,
    end_at: str = "2026-10-06T22:00:00+00:00",
    track_ids: list[int] | None = None,
) -> ListeningHistory:
    """Insert ``events`` plays spread over ``days`` days ending at ``end_at``.

    Distribution is deterministic: plays cluster at night, one track
    dominates, and a share of plays are skips. Inserts are a single
    set-based statement so 100k events seed in seconds.
    """
    track_ids = track_ids or seed_stats_library()
    with transaction_scope() as session:
        session.execute(
            text(
                """
                WITH tracks AS (
                    SELECT
                        lt.id,
                        lt.entity_uid,
                        lt.path,
                        lt.title,
                        lt.artist,
                        lt.album,
                        lt.duration,
                        ROW_NUMBER() OVER (ORDER BY lt.id) - 1 AS idx
                    FROM library_tracks lt
                    WHERE lt.id = ANY(:track_ids)
                ),
                plays AS (
                    SELECT n, ((n::bigint * 2654435761) % 4294967296) AS h
                    FROM generate_series(0, :events - 1) AS n
                ),
                shaped AS (
                    SELECT
                        p.n,
                        CAST(:end_at AS timestamptz)
                          - make_interval(days => (p.h % :days)::int)
                          - make_interval(hours => (
                              CASE WHEN p.h % 10 < 6 THEN (p.h / 7) % 4
                                   ELSE (p.h / 11) % 18 + 4 END
                            )::int)
                          - make_interval(mins => ((p.h / 13) % 60)::int) AS ended_at,
                        CASE WHEN p.h % 5 = 0 THEN 0
                             ELSE (p.h / 17) % :track_count END AS track_idx,
                        p.h % 9 = 0 AS skipped
                    FROM plays p
                )
                INSERT INTO user_play_events (
                    user_id, client_event_id, track_id, track_entity_uid, track_path,
                    title, artist, album, started_at, ended_at, played_seconds,
                    track_duration_seconds, completion_ratio, was_skipped,
                    was_completed, play_source_type, device_type, app_platform,
                    created_at
                )
                SELECT
                    :user_id,
                    'fixture-' || s.n,
                    t.id,
                    t.entity_uid,
                    t.path,
                    t.title,
                    t.artist,
                    t.album,
                    s.ended_at - make_interval(secs => CASE WHEN s.skipped THEN 30 ELSE t.duration END),
                    s.ended_at,
                    CASE WHEN s.skipped THEN 30 ELSE t.duration END,
                    t.duration,
                    CASE WHEN s.skipped THEN 30 / t.duration ELSE 1 END,
                    s.skipped,
                    NOT s.skipped,
                    'album',
                    'web',
                    'listen-web',
                    s.ended_at
                FROM shaped s
                JOIN tracks t ON t.idx = s.track_idx
                """
            ),
            {
                "user_id": user_id,
                "events": events,
                "days": days,
                "end_at": end_at,
                "track_ids": track_ids,
                "track_count": len(track_ids),
            },
        )
    return ListeningHistory(user_id=user_id, track_ids=track_ids, event_count=events)


__all__ = [
    "FACET_MBID",
    "ListeningHistory",
    "catalog_label",
    "hybrid_tag",
    "seed_listening_history",
    "seed_stats_facets",
    "seed_stats_library",
    "tag_artists",
]
