"""Cover image path for scenes and labels (migration 184)."""

from __future__ import annotations


def create_entity_covers_v184_schema(cur) -> None:
    cur.execute("ALTER TABLE scenes ADD COLUMN IF NOT EXISTS cover_path TEXT")
    cur.execute("ALTER TABLE labels ADD COLUMN IF NOT EXISTS cover_path TEXT")


def drop_entity_covers_v184_schema(cur) -> None:
    cur.execute("ALTER TABLE scenes DROP COLUMN IF EXISTS cover_path")
    cur.execute("ALTER TABLE labels DROP COLUMN IF EXISTS cover_path")
