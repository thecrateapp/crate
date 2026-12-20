"""The tracks the Play button of a scene or label page queues.

Play on those pages queues the page's own members, not a radio: the artists are
the ones ``list_entity_members`` lists (the same ``artist_{kind}_assignments``
view, resolved through the same aliases), so a queue never holds an artist the
page does not show.

The queue interleaves the members: every artist's best track first, then every
artist's second best, and so on, capped per artist and in total. A label with a
huge catalogue therefore cannot fill the queue with one act. Ranking inside an
artist is the Last.fm play count the artist top-tracks list also uses.

Tracks join their artist by exact name, as the members page does for albums, so
``idx_lib_tracks_artist`` serves the lookup. Quarantined albums and hidden paths
are left out with the shared ``playable_track_clause``.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.queries.entities import EntityKind, _find, _read
from crate.db.queries.playable_media_filters import (
    playable_media_params,
    playable_track_clause,
)
from crate.entities import slugify_entity

PLAY_TRACKS_LIMIT = 100
PLAY_TRACKS_PER_ARTIST = 5


def _play_tracks_sql(kind: EntityKind) -> str:
    return f"""
        WITH entity AS ({_find(kind)}), members AS (
            SELECT DISTINCT assignment.artist_id
            FROM artist_{kind}_assignments assignment
            JOIN entity ON entity.id = assignment.{kind}_id
        ), ranked AS (
            SELECT t.id AS track_id, t.entity_uid::text AS track_entity_uid,
                   t.path AS track_path, t.title, t.artist,
                   artist.id AS artist_id, artist.entity_uid::text AS artist_entity_uid,
                   artist.slug AS artist_slug, album.name AS album,
                   album.id AS album_id, album.entity_uid::text AS album_entity_uid,
                   album.slug AS album_slug, t.duration, t.format, t.bitrate,
                   t.sample_rate, t.bit_depth, t.bpm, t.audio_key, t.audio_scale,
                   t.energy, t.danceability, t.valence,
                   COALESCE(t.lastfm_playcount, 0) AS popularity,
                   ROW_NUMBER() OVER (
                       PARTITION BY artist.id
                       ORDER BY COALESCE(t.lastfm_playcount, 0) DESC, t.id
                   ) AS artist_track_rank
            FROM members
            JOIN library_artists artist ON artist.id = members.artist_id
            JOIN library_tracks t ON t.artist = artist.name
            JOIN library_albums album ON album.id = t.album_id
            WHERE (t.entity_uid IS NOT NULL OR t.storage_id IS NOT NULL)
              AND {playable_track_clause("t", "album")}
        )
        SELECT * FROM ranked
        WHERE artist_track_rank <= :per_artist
        ORDER BY artist_track_rank, popularity DESC, artist_id, track_id
        LIMIT :limit
    """


def list_entity_play_tracks(
    kind: EntityKind,
    slug: str,
    *,
    limit: int = PLAY_TRACKS_LIMIT,
    per_artist: int = PLAY_TRACKS_PER_ARTIST,
    session: Session | None = None,
) -> list[dict]:
    """Playable tracks of the scene or label ``slug`` (or an alias), interleaved.

    Empty for an unknown entity or one without playable members; the API resolves
    the entity first and answers 404 itself.
    """
    with _read(session) as current:
        rows = (
            current.execute(
                text(_play_tracks_sql(kind)),
                {
                    "slug": slugify_entity(slug),
                    "name": slug,
                    "limit": limit,
                    "per_artist": per_artist,
                    **playable_media_params(),
                },
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


__all__ = ["PLAY_TRACKS_LIMIT", "PLAY_TRACKS_PER_ARTIST", "list_entity_play_tracks"]
