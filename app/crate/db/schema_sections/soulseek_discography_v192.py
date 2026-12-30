"""Soulseek discography batches and their per-release items (migration 192).

A batch is one artist's discography download, driven by the ``soulseek_discography``
task. There are no foreign keys to ``library_artists`` / ``library_albums``: those rows
are renamed and resynced, and a batch is a historical record. The partial unique index
allows a single live batch per MusicBrainz artist.
"""

from __future__ import annotations


def create_soulseek_discography_v192_schema(cur) -> None:
    cur.execute("""
        CREATE TABLE IF NOT EXISTS soulseek_discography_batches (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            artist_name TEXT NOT NULL,
            artist_mbid TEXT NOT NULL,
            library_artist_id BIGINT,
            status TEXT NOT NULL,
            task_id TEXT,
            created_by INTEGER,
            next_search_at TIMESTAMPTZ,
            last_dispatched_at TIMESTAMPTZ,
            error TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    cur.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_soulseek_discography_batches_active_artist
        ON soulseek_discography_batches (artist_mbid)
        WHERE status IN ('searching', 'review', 'downloading')
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS soulseek_discography_items (
            id BIGSERIAL PRIMARY KEY,
            batch_id UUID NOT NULL
                REFERENCES soulseek_discography_batches(id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            release_group_mbid TEXT NOT NULL,
            title TEXT NOT NULL,
            primary_type TEXT,
            secondary_types JSONB NOT NULL DEFAULT '[]',
            first_release_date TEXT,
            local_album_id INTEGER,
            upgrade BOOLEAN NOT NULL DEFAULT false,
            status TEXT NOT NULL,
            edition_track_counts JSONB,
            search_id TEXT,
            search_started_at TIMESTAMPTZ,
            search_query_index SMALLINT NOT NULL DEFAULT 0,
            candidates JSONB NOT NULL DEFAULT '[]',
            selected_candidate SMALLINT,
            download_task_id TEXT,
            result JSONB,
            error TEXT,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (batch_id, release_group_mbid)
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_soulseek_discography_items_batch_status
        ON soulseek_discography_items (batch_id, status, position)
    """)


def drop_soulseek_discography_v192_schema(cur) -> None:
    cur.execute("DROP TABLE IF EXISTS soulseek_discography_items")
    cur.execute("DROP TABLE IF EXISTS soulseek_discography_batches")
