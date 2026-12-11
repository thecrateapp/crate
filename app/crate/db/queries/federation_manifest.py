"""Database reads for the signed local federation manifest."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import read_scope

_ENTITY_ORDER = ("album", "artist", "track")

_ENTITY_SELECTS = {
    "album": """
        SELECT
            'album' AS entity_type,
            entity_uid::text AS remote_entity_uid,
            name AS title,
            artist,
            name AS album,
            year::text AS year,
            total_duration::double precision AS duration_seconds,
            NULL::integer AS track_number,
            NULL::integer AS disc_number,
            NULL::boolean AS has_photo,
            (COALESCE(has_cover, 0) <> 0) AS has_cover,
            release_group_primary_type,
            release_group_secondary_types,
            (
                SELECT COALESCE(
                    jsonb_agg(
                        jsonb_build_object('raw_label', g.name, 'weight', ag.weight)
                        ORDER BY ag.weight DESC, g.name ASC
                    ),
                    '[]'::jsonb
                )
                FROM album_genres ag
                JOIN genres g ON g.id = ag.genre_id
                WHERE ag.album_id = library_albums.id
            ) AS genres_json,
            NULL::text AS genre,
            NULL::double precision AS bpm,
            NULL::double precision AS energy,
            NULL::double precision AS danceability,
            NULL::double precision AS valence,
            NULL::double precision AS acousticness,
            NULL::double precision AS instrumentalness,
            NULL::text AS format,
            NULL::integer AS bitrate,
            NULL::integer AS sample_rate,
            NULL::integer AS bit_depth,
            NULL::bigint AS size_bytes,
            updated_at,
            'library' AS _share_scope
        FROM library_albums
        WHERE entity_uid IS NOT NULL
          AND quarantined_at IS NULL
    """,
    "artist": """
        SELECT
            'artist' AS entity_type,
            entity_uid::text AS remote_entity_uid,
            name AS title,
            name AS artist,
            NULL::text AS album,
            NULL::text AS year,
            NULL::double precision AS duration_seconds,
            NULL::integer AS track_number,
            NULL::integer AS disc_number,
            (COALESCE(has_photo, 0) <> 0) AS has_photo,
            NULL::boolean AS has_cover,
            NULL::text AS release_group_primary_type,
            '[]'::jsonb AS release_group_secondary_types,
            (
                SELECT COALESCE(
                    jsonb_agg(
                        jsonb_build_object('raw_label', g.name, 'weight', ag.weight)
                        ORDER BY ag.weight DESC, g.name ASC
                    ),
                    '[]'::jsonb
                )
                FROM artist_genres ag
                JOIN genres g ON g.id = ag.genre_id
                WHERE ag.artist_name = library_artists.name
            ) AS genres_json,
            NULL::text AS genre,
            NULL::double precision AS bpm,
            NULL::double precision AS energy,
            NULL::double precision AS danceability,
            NULL::double precision AS valence,
            NULL::double precision AS acousticness,
            NULL::double precision AS instrumentalness,
            NULL::text AS format,
            NULL::integer AS bitrate,
            NULL::integer AS sample_rate,
            NULL::integer AS bit_depth,
            NULL::bigint AS size_bytes,
            updated_at,
            'library' AS _share_scope
        FROM library_artists
        WHERE entity_uid IS NOT NULL
          AND name NOT LIKE '.%'
          AND (folder_name IS NULL OR folder_name NOT LIKE '.%')
    """,
    "track": """
        SELECT
            'track' AS entity_type,
            lt.entity_uid::text AS remote_entity_uid,
            COALESCE(NULLIF(lt.title, ''), lt.filename) AS title,
            lt.artist,
            lt.album,
            lt.year::text AS year,
            lt.duration::double precision AS duration_seconds,
            lt.track_number,
            lt.disc_number,
            NULL::boolean AS has_photo,
            NULL::boolean AS has_cover,
            NULL::text AS release_group_primary_type,
            '[]'::jsonb AS release_group_secondary_types,
            '[]'::jsonb AS genres_json,
            lt.genre::text AS genre,
            COALESCE(taf.bpm, lt.bpm)::double precision AS bpm,
            COALESCE(taf.energy, lt.energy)::double precision AS energy,
            COALESCE(taf.danceability, lt.danceability)::double precision
                AS danceability,
            COALESCE(taf.valence, lt.valence)::double precision AS valence,
            COALESCE(taf.acousticness, lt.acousticness)::double precision
                AS acousticness,
            COALESCE(taf.instrumentalness, lt.instrumentalness)::double precision
                AS instrumentalness,
            LOWER(NULLIF(lt.format, ''))::text AS format,
            CASE WHEN lt.bitrate IS NULL THEN NULL
                ELSE FLOOR(lt.bitrate / 1000.0)::integer END AS bitrate,
            lt.sample_rate::integer AS sample_rate,
            lt.bit_depth::integer AS bit_depth,
            lt.size::bigint AS size_bytes,
            lt.updated_at,
            'library' AS _share_scope
        FROM library_tracks lt
        LEFT JOIN track_analysis_features taf ON taf.track_id = lt.id
        WHERE lt.entity_uid IS NOT NULL
    """,
}


def _entity_page_sql(entity_type: str, *, bucket_bounded: bool = False) -> str:
    uid_column = "lt.entity_uid" if entity_type == "track" else "entity_uid"
    allowed_key = f"allowed_{entity_type}_uids"
    bounds = (
        f"""
          AND {uid_column} >= CAST(:lower_uid AS uuid)
          AND (CAST(:upper_uid AS uuid) IS NULL OR
               {uid_column} < CAST(:upper_uid AS uuid))"""
        if bucket_bounded
        else ""
    )
    return (
        _ENTITY_SELECTS[entity_type]
        + f"""
          AND (CAST(NULLIF(:after_entity_uid, '') AS uuid) IS NULL OR
               {uid_column} > CAST(NULLIF(:after_entity_uid, '') AS uuid))"""
        + bounds
        + f"""
          AND :share_allowed
          AND (
            cardinality(CAST(:grant_allowed_entity_types AS text[])) = 0
            OR '{entity_type}' = ANY(CAST(:grant_allowed_entity_types AS text[]))
          )
          AND (
            cardinality(CAST(:grant_allowed_entity_uids AS text[])) = 0
            OR {uid_column}::text = ANY(CAST(:grant_allowed_entity_uids AS text[]))
          )
          AND (
            (
              cardinality(CAST(:allowed_entity_uids AS text[])) = 0
              AND cardinality(CAST(:{allowed_key} AS text[])) = 0
            )
            OR {uid_column}::text = ANY(CAST(:allowed_entity_uids AS text[]))
            OR {uid_column}::text = ANY(CAST(:{allowed_key} AS text[]))
          )
          AND NOT ({uid_column}::text = ANY(CAST(:denied_entity_uids AS text[])))
        ORDER BY {uid_column}
        LIMIT :limit
        """
    )


def list_federation_manifest_rows(
    *,
    after_entity_type: str,
    after_entity_uid: str,
    limit: int,
    policy_params: dict[str, Any],
    session: Session | None = None,
) -> list[dict[str, Any]]:
    """Read one bounded page using the per-entity UUID indexes."""
    if after_entity_type and after_entity_type not in _ENTITY_ORDER:
        raise ValueError("Unsupported manifest cursor entity type")
    page_limit = max(1, int(limit))
    start_index = _ENTITY_ORDER.index(after_entity_type) if after_entity_type else 0
    result: list[dict[str, Any]] = []

    def _impl(current: Session) -> None:
        for index in range(start_index, len(_ENTITY_ORDER)):
            entity_type = _ENTITY_ORDER[index]
            remaining = page_limit - len(result)
            if remaining <= 0:
                break
            rows = (
                current.execute(
                    text(_entity_page_sql(entity_type)),
                    {
                        "after_entity_uid": (
                            after_entity_uid if entity_type == after_entity_type else ""
                        ),
                        "limit": remaining,
                        "grant_allowed_entity_types": [],
                        "grant_allowed_entity_uids": [],
                        **policy_params,
                    },
                )
                .mappings()
                .all()
            )
            result.extend(dict(row) for row in rows)

    if session is not None:
        _impl(session)
    else:
        with read_scope() as current:
            _impl(current)
    return result


def list_federation_manifest_bucket_rows(
    *,
    entity_type: str,
    lower_uid: str,
    upper_uid: str | None,
    after_entity_uid: str,
    limit: int,
    policy_params: dict[str, Any],
    session: Session | None = None,
) -> list[dict[str, Any]]:
    """Read one keyset page of one entity type with ``lower <= uid < upper``.

    ``upper_uid`` None leaves the range open at the top. Rows follow the same
    policy filters and uid order as ``list_federation_manifest_rows``.
    """
    if entity_type not in _ENTITY_ORDER:
        raise ValueError("Unsupported manifest entity type")
    params = {
        "after_entity_uid": after_entity_uid,
        "lower_uid": lower_uid,
        "upper_uid": upper_uid,
        "limit": max(1, int(limit)),
        "grant_allowed_entity_types": [],
        "grant_allowed_entity_uids": [],
        **policy_params,
    }
    sql = text(_entity_page_sql(entity_type, bucket_bounded=True))

    def _impl(current: Session) -> list[dict[str, Any]]:
        return [dict(row) for row in current.execute(sql, params).mappings().all()]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def get_federation_manifest_revision_row(
    policy_params: dict[str, Any],
) -> dict[str, Any]:
    with read_scope() as session:
        row = (
            session.execute(
                text(
                    """
                    SELECT COUNT(*)::bigint AS total_items,
                           MAX(updated_at) AS latest_update
                    FROM (
                        SELECT
                            'artist'::text AS entity_type,
                            entity_uid::text AS remote_entity_uid,
                            updated_at
                        FROM library_artists
                        WHERE entity_uid IS NOT NULL
                          AND name NOT LIKE '.%'
                          AND (folder_name IS NULL OR folder_name NOT LIKE '.%')
                        UNION ALL
                        SELECT
                            'album'::text AS entity_type,
                            entity_uid::text AS remote_entity_uid,
                            updated_at
                        FROM library_albums
                        WHERE entity_uid IS NOT NULL
                          AND quarantined_at IS NULL
                        UNION ALL
                        SELECT
                            'track'::text AS entity_type,
                            entity_uid::text AS remote_entity_uid,
                            updated_at
                        FROM library_tracks
                        WHERE entity_uid IS NOT NULL
                    ) AS catalog
                    WHERE :share_allowed
                      AND (
                        cardinality(CAST(:grant_allowed_entity_types AS text[])) = 0
                        OR catalog.entity_type = ANY(CAST(:grant_allowed_entity_types AS text[]))
                      )
                      AND (
                        cardinality(CAST(:grant_allowed_entity_uids AS text[])) = 0
                        OR catalog.remote_entity_uid = ANY(CAST(:grant_allowed_entity_uids AS text[]))
                      )
                      AND (
                        (
                          cardinality(CAST(:allowed_entity_uids AS text[])) = 0
                          AND CASE catalog.entity_type
                            WHEN 'artist' THEN cardinality(
                                CAST(:allowed_artist_uids AS text[])
                            ) = 0
                            WHEN 'album' THEN cardinality(
                                CAST(:allowed_album_uids AS text[])
                            ) = 0
                            WHEN 'track' THEN cardinality(
                                CAST(:allowed_track_uids AS text[])
                            ) = 0
                            ELSE TRUE
                          END
                        )
                        OR catalog.remote_entity_uid = ANY(
                            CAST(:allowed_entity_uids AS text[])
                        )
                        OR CASE catalog.entity_type
                          WHEN 'artist' THEN catalog.remote_entity_uid = ANY(
                              CAST(:allowed_artist_uids AS text[])
                          )
                          WHEN 'album' THEN catalog.remote_entity_uid = ANY(
                              CAST(:allowed_album_uids AS text[])
                          )
                          WHEN 'track' THEN catalog.remote_entity_uid = ANY(
                              CAST(:allowed_track_uids AS text[])
                          )
                          ELSE FALSE
                        END
                      )
                      AND NOT (
                        catalog.remote_entity_uid = ANY(
                            CAST(:denied_entity_uids AS text[])
                        )
                      )
                    """
                ),
                {
                    "grant_allowed_entity_types": [],
                    "grant_allowed_entity_uids": [],
                    **policy_params,
                },
            )
            .mappings()
            .one()
        )
    return dict(row)


def _uuid_strings(values: list[str]) -> list[str]:
    valid: list[str] = []
    for value in values:
        try:
            valid.append(str(UUID(str(value))))
        except (TypeError, ValueError):
            continue
    return valid


# Mirrors the WHERE clauses of _ENTITY_SELECTS: an album leaves the manifest
# when it is quarantined, an artist when its name or folder starts with ".".
# Tracks are excluded only for a missing entity_uid (checked by the caller).
_SEARCH_EXCLUDED_SQL = """
    SELECT entity_uid::text AS uid
    FROM library_albums
    WHERE entity_uid = ANY(CAST(:album_uids AS uuid[]))
      AND quarantined_at IS NOT NULL
    UNION ALL
    SELECT entity_uid::text AS uid
    FROM library_artists
    WHERE entity_uid = ANY(CAST(:artist_uids AS uuid[]))
      AND (name LIKE '.%' OR (folder_name IS NOT NULL AND folder_name LIKE '.%'))
"""


def federation_search_excluded_uids(
    album_uids: list[str],
    artist_uids: list[str],
    track_uids: list[str],
    *,
    session: Session | None = None,
) -> set[str]:
    """The given uids the manifest would leave out (one read per search).

    ``track_uids`` is accepted for symmetry: the manifest keeps every track
    that has an entity_uid, so no track is ever returned here.
    """
    del track_uids
    params = {
        "album_uids": _uuid_strings(album_uids),
        "artist_uids": _uuid_strings(artist_uids),
    }
    if not params["album_uids"] and not params["artist_uids"]:
        return set()

    def _impl(current: Session) -> set[str]:
        return {
            str(uid)
            for uid in current.execute(text(_SEARCH_EXCLUDED_SQL), params).scalars()
        }

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


__all__ = [
    "federation_search_excluded_uids",
    "get_federation_manifest_revision_row",
    "list_federation_manifest_bucket_rows",
    "list_federation_manifest_rows",
]
