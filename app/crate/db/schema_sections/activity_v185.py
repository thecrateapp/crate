"""Per-user scene and label listening rollups (migration 185).

Same windows and metric columns as ``user_genre_stats``, keyed by the entity
id so renames and merges leave no stale rows, plus ``artist_count`` (distinct
heard member artists). Built by ``jobs/user_listening_projections.py``.
"""

from __future__ import annotations

_FACET_KINDS = ("scene", "label")


def create_user_facet_stats_v185_schema(cur) -> None:
    for kind in _FACET_KINDS:
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS user_{kind}_stats (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                stat_window TEXT NOT NULL,
                {kind}_id INTEGER NOT NULL REFERENCES {kind}s(id) ON DELETE CASCADE,
                play_count INTEGER NOT NULL DEFAULT 0,
                complete_play_count INTEGER NOT NULL DEFAULT 0,
                minutes_listened DOUBLE PRECISION NOT NULL DEFAULT 0,
                first_played_at TIMESTAMPTZ,
                last_played_at TIMESTAMPTZ,
                artist_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, stat_window, {kind}_id)
            )
        """)
        cur.execute(
            f"CREATE INDEX IF NOT EXISTS idx_user_{kind}_stats_lookup "
            f"ON user_{kind}_stats(user_id, stat_window, play_count DESC)"
        )


def drop_user_facet_stats_v185_schema(cur) -> None:
    for kind in reversed(_FACET_KINDS):
        cur.execute(f"DROP TABLE IF EXISTS user_{kind}_stats")


__all__ = ["create_user_facet_stats_v185_schema", "drop_user_facet_stats_v185_schema"]
