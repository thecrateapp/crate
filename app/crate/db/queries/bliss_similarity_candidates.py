from __future__ import annotations

from contextlib import contextmanager

from sqlalchemy import text

from crate.db.bliss_vectors import to_pgvector_literal
from crate.db.queries.bliss_shared import bliss_session_scope
from crate.db.queries.playable_media_filters import (
    playable_media_params,
    playable_track_clause,
)


def get_bliss_candidates(
    session=None,
    bliss_vector: list[float] | None = None,
    exclude_path: str = "",
    exclude_paths: list[str] | None = None,
    limit: int = 200,
) -> list[dict]:
    if not bliss_vector:
        return []
    probe_vector = to_pgvector_literal(bliss_vector)
    with bliss_session_scope(session) as active_session:
        result = (
            active_session.execute(
                text(
                    f"""
                SELECT t.id AS track_id, t.path, t.title, t.artist, a.artist AS album_artist, a.name AS album, a.year, t.duration,
                       t.bliss_vector, t.bpm, t.audio_key, t.audio_scale, t.energy,
                       t.danceability, t.valence, t.rating,
                       (t.bliss_embedding <=> CAST(:probe_vector AS vector(20))) AS bliss_dist
                FROM library_tracks t
                JOIN library_albums a ON t.album_id = a.id
                WHERE t.bliss_embedding IS NOT NULL AND t.path != :exclude_path
                  AND t.path <> ALL(:exclude_paths)
                  AND {playable_track_clause("t", "a")}
                ORDER BY bliss_dist ASC
                LIMIT :limit
                """
                ),
                {
                    "probe_vector": probe_vector,
                    "exclude_path": exclude_path,
                    "exclude_paths": exclude_paths or [],
                    "limit": limit,
                    **playable_media_params(),
                },
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in result]


def get_recommend_without_bliss_candidates(
    session=None,
    seed_paths: list[str] | None = None,
    similar_artist_names: list[str] | None = None,
    artist_pick_limit: int = 0,
    row_limit: int = 0,
) -> list[dict]:
    if not seed_paths or artist_pick_limit <= 0 or row_limit <= 0:
        return []
    with bliss_session_scope(session) as active_session:
        result = (
            active_session.execute(
                text(
                    f"""
                WITH ranked AS (
                    SELECT
                        t.id AS track_id,
                        t.path,
                        t.title,
                        t.artist,
                        a.artist AS album_artist,
                        a.name AS album,
                        a.year,
                        t.duration,
                        t.bliss_vector,
                        t.bpm,
                        t.audio_key,
                        t.audio_scale,
                        t.energy,
                        t.danceability,
                        t.valence,
                        t.rating,
                        ROW_NUMBER() OVER (
                            PARTITION BY LOWER(a.artist)
                            ORDER BY COALESCE(t.lastfm_playcount, 0) DESC, t.id
                        ) AS artist_pick
                    FROM library_tracks t
                    JOIN library_albums a ON t.album_id = a.id
                    WHERE t.path <> ALL(:seed_paths)
                      AND {playable_track_clause("t", "a")}
                      AND (
                        LOWER(a.artist) = ANY(:similar_artist_names)
                        OR t.bpm IS NOT NULL
                        OR t.energy IS NOT NULL
                        OR t.audio_key IS NOT NULL
                        OR t.rating > 0
                      )
                )
                SELECT *
                FROM ranked
                WHERE artist_pick <= :artist_pick_limit
                LIMIT :row_limit
                """
                ),
                {
                    "seed_paths": seed_paths,
                    "similar_artist_names": similar_artist_names or ["__no_similar__"],
                    "artist_pick_limit": artist_pick_limit,
                    "row_limit": row_limit,
                    **playable_media_params(),
                },
            )
            .mappings()
            .all()
        )
        return [dict(row) for row in result]


# Each seed's nearest analysed tracks, one LATERAL ORDER BY ... LIMIT per seed
# so the cosine HNSW index (idx_library_tracks_bliss_embedding_cosine_hnsw)
# answers each seed. The previous ROW_NUMBER() over the whole seeds x tracks
# join ranked every analysed track for every seed: 5.1 s of the 5.3 s an
# artist station took in POST /api/me/device/queue in production (AA6).
_MULTI_SEED_SQL = f"""
    WITH seeds AS MATERIALIZED (
        SELECT
            t.path AS seed_path,
            t.bliss_embedding AS seed_bliss_embedding
        FROM library_tracks t
        JOIN library_albums a ON t.album_id = a.id
        WHERE t.path = ANY(:bliss_seed_paths)
          AND t.bliss_embedding IS NOT NULL
          AND {playable_track_clause("t", "a")}
    )
    SELECT
        s.seed_path,
        n.track_id,
        n.path,
        n.title,
        n.artist,
        n.album_artist,
        n.album,
        n.year,
        n.duration,
        n.bliss_vector,
        n.bpm,
        n.audio_key,
        n.audio_scale,
        n.energy,
        n.danceability,
        n.valence,
        n.rating,
        ROW_NUMBER() OVER (
            PARTITION BY s.seed_path
            ORDER BY n.seed_distance ASC, n.track_id ASC
        ) AS seed_rank
    FROM seeds s
    CROSS JOIN LATERAL (
        SELECT
            t.id AS track_id,
            t.path,
            t.title,
            t.artist,
            a.artist AS album_artist,
            a.name AS album,
            a.year,
            t.duration,
            t.bliss_vector,
            t.bpm,
            t.audio_key,
            t.audio_scale,
            t.energy,
            t.danceability,
            t.valence,
            t.rating,
            t.bliss_embedding <=> s.seed_bliss_embedding AS seed_distance
        FROM library_tracks t
        JOIN library_albums a ON t.album_id = a.id
        WHERE t.bliss_embedding IS NOT NULL
          AND t.path <> s.seed_path
          AND t.path <> ALL(:all_seed_paths)
          AND {playable_track_clause("t", "a")}
        ORDER BY t.bliss_embedding <=> s.seed_bliss_embedding ASC
        LIMIT :per_seed_limit
    ) n
"""
_MAX_EF_SEARCH = 1000


@contextmanager
def _multi_seed_hnsw_settings(session, per_seed_limit: int, *, restore: bool):
    """Exact-order HNSW scans deep enough for each seed's LIMIT.

    The playable filters drop rows after the index scan; an iterative
    strict-order scan keeps reading until each seed has its LIMIT, in distance
    order (the settings the paths ANN queries use). SET LOCAL ends with the
    transaction; a caller's session gets its previous settings back.
    """
    previous = (
        session.execute(
            text("""
                SELECT current_setting('hnsw.ef_search', true) AS ef_search,
                       current_setting('hnsw.iterative_scan', true) AS iterative_scan
            """)
        )
        .mappings()
        .one()
        if restore
        else None
    )
    ef_search = min(_MAX_EF_SEARCH, max(40, int(per_seed_limit)))
    session.execute(text(f"SET LOCAL hnsw.ef_search = {ef_search}"))
    session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
    try:
        yield
    finally:
        if previous is not None:
            session.execute(
                text("""
                    SELECT set_config('hnsw.ef_search', :ef_search, true),
                           set_config('hnsw.iterative_scan', :iterative_scan, true)
                """),
                {
                    "ef_search": previous["ef_search"] or "40",
                    "iterative_scan": previous["iterative_scan"] or "off",
                },
            )


def get_multi_seed_bliss_candidates(
    session=None,
    bliss_seed_paths: list[str] | None = None,
    all_seed_paths: list[str] | None = None,
    per_seed_limit: int = 0,
) -> list[dict]:
    if not bliss_seed_paths or not all_seed_paths or per_seed_limit <= 0:
        return []
    with bliss_session_scope(session) as active_session:
        with _multi_seed_hnsw_settings(
            active_session, per_seed_limit, restore=session is not None
        ):
            result = (
                active_session.execute(
                    text(_MULTI_SEED_SQL),
                    {
                        "bliss_seed_paths": bliss_seed_paths,
                        "all_seed_paths": all_seed_paths,
                        "per_seed_limit": per_seed_limit,
                        **playable_media_params(),
                    },
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in result]


__all__ = [
    "get_bliss_candidates",
    "get_multi_seed_bliss_candidates",
    "get_recommend_without_bliss_candidates",
]
