from __future__ import annotations

from crate.genre_facets import ARTIST_FACET_DIMENSIONS

# Backslash is PostgreSQL's default LIKE escape; naming it keeps the contract
# explicit next to ``escape_like``.
LIKE_ESCAPE = "ESCAPE '\\'"


def escape_like(value: str) -> str:
    """Make user text literal inside a LIKE/ILIKE pattern."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


FIELD_COLUMNS: dict[str, str] = {
    "genre": "t.genre",
    "artist": "t.artist",
    "album": "a.name",
    "title": "t.title",
    "year": "t.year",
    "format": "t.format",
    "audio_key": "t.audio_key",
    "bpm": "t.bpm",
    "energy": "t.energy",
    "danceability": "t.danceability",
    "valence": "t.valence",
    "acousticness": "t.acousticness",
    "instrumentalness": "t.instrumentalness",
    "loudness": "t.loudness",
    "dynamic_range": "t.dynamic_range",
    "rating": "t.rating",
    "bit_depth": "t.bit_depth",
    "sample_rate": "t.sample_rate",
    "duration": "t.duration",
    "popularity": "t.popularity",
    "facet_scene": "",
    "facet_era": "",
    "facet_origin": "",
    "facet_label": "",
}

TEXT_FIELDS = {
    "genre",
    "artist",
    "album",
    "title",
    "format",
    "audio_key",
    "facet_scene",
    "facet_era",
    "facet_origin",
    "facet_label",
}

FACET_FIELDS: dict[str, str] = {
    f"facet_{dimension}": dimension for dimension in ARTIST_FACET_DIMENSIONS
}

SORT_MAP: dict[str, str] = {
    "random": "RANDOM()",
    "least_played": "COALESCE(play_stats.play_count, 0) ASC, t.id ASC",
    "popularity": (
        "CASE WHEN t.popularity_score IS NULL AND t.lastfm_playcount IS NULL "
        "AND t.lastfm_listeners IS NULL AND t.popularity IS NULL "
        "THEN 1 ELSE 0 END ASC, "
        "COALESCE(t.popularity_score, -1) DESC, "
        "COALESCE(t.lastfm_playcount, 0) DESC, "
        "COALESCE(t.lastfm_listeners, 0) DESC, "
        "COALESCE(t.lastfm_top_rank, 999999) ASC, "
        "COALESCE(t.popularity, 0) DESC, "
        "RANDOM()"
    ),
    "bpm": "t.bpm ASC NULLS LAST",
    "energy": "t.energy DESC NULLS LAST",
    "title": "t.title ASC",
}

LEAST_PLAYED_JOIN = """LEFT JOIN (
    SELECT track_entity_uid, SUM(play_count) AS play_count
    FROM user_track_stats WHERE stat_window='all_time' AND track_entity_uid IS NOT NULL
    GROUP BY track_entity_uid
) play_stats ON play_stats.track_entity_uid=t.entity_uid"""


__all__ = [
    "FIELD_COLUMNS",
    "SORT_MAP",
    "TEXT_FIELDS",
    "FACET_FIELDS",
    "LIKE_ESCAPE",
    "escape_like",
    "LEAST_PLAYED_JOIN",
]
