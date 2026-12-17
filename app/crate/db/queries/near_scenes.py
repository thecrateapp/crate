"""Near what you hear: reviewed scenes next to the scenes a user plays.

Candidates are the broader scene of each heard scene, its narrower scenes, its
siblings (same ``broader_id``) and the scenes that share a ``scene_labels`` anchor
with it. Heard and unreviewed scenes are excluded, and so are candidates that share
no artist with the heard scenes. Candidates rank by how many distinct artists they
share with the heard scenes, then by name.

``artist_scene_assignments`` is a view (stored rows UNION ALL a tag-derived branch)
that cannot use an index on ``scene_id``, so the membership of the heard scenes and
of every candidate is read once, in the MATERIALIZED ``members`` CTE, as
``summarize_related_entities`` does.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import nullcontext

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import read_scope

NEAR_SCENES_LIMIT = 8

_NEAR_SCENES_SQL = """
    WITH heard AS (
        SELECT scene.id, scene.broader_id
        FROM scenes scene
        WHERE scene.id = ANY(:ids)
    ), candidates AS (
        SELECT heard.broader_id AS id FROM heard WHERE heard.broader_id IS NOT NULL
        UNION
        SELECT narrower.id FROM scenes narrower JOIN heard ON narrower.broader_id = heard.id
        UNION
        SELECT sibling.id FROM scenes sibling
        JOIN heard ON sibling.broader_id = heard.broader_id
        UNION
        SELECT anchored.scene_id FROM scene_labels mine
        JOIN scene_labels anchored ON anchored.label_id = mine.label_id
        WHERE mine.scene_id = ANY(:ids)
    ), eligible AS (
        SELECT scene.id, scene.slug, scene.name
        FROM scenes scene
        JOIN candidates ON candidates.id = scene.id
        WHERE scene.reviewed AND NOT (scene.id = ANY(:ids))
    ), members AS MATERIALIZED (
        SELECT DISTINCT assignment.scene_id, assignment.artist_id
        FROM artist_scene_assignments assignment
        WHERE assignment.scene_id = ANY(:ids)
           OR assignment.scene_id IN (SELECT id FROM eligible)
    ), heard_artists AS (
        SELECT DISTINCT members.artist_id FROM members WHERE members.scene_id = ANY(:ids)
    )
    SELECT eligible.id AS scene_id, eligible.slug,
           count(DISTINCT heard_artists.artist_id) AS shared_artists
    FROM eligible
    JOIN members ON members.scene_id = eligible.id
    JOIN heard_artists ON heard_artists.artist_id = members.artist_id
    GROUP BY eligible.id, eligible.slug, eligible.name
    ORDER BY shared_artists DESC, eligible.name, eligible.slug
    LIMIT :limit
"""


def near_scenes(
    heard_scene_ids: Sequence[int],
    *,
    limit: int = NEAR_SCENES_LIMIT,
    session: Session | None = None,
) -> list[dict]:
    """Up to ``limit`` reviewed scenes near ``heard_scene_ids``, closest first.

    Each row is ``{scene_id, slug, shared_artists}`` with ``shared_artists >= 1``. The
    read runs in a savepoint, so a failure leaves a caller's shared session usable
    for its other reads.
    """
    ids = sorted({int(scene_id) for scene_id in heard_scene_ids})
    if not ids or limit <= 0:
        return []
    scope = nullcontext(session) if session is not None else read_scope()
    with scope as current:
        with current.begin_nested():
            rows = (
                current.execute(text(_NEAR_SCENES_SQL), {"ids": ids, "limit": limit})
                .mappings()
                .all()
            )
    return [
        {
            "scene_id": int(row["scene_id"]),
            "slug": str(row["slug"]),
            "shared_artists": int(row["shared_artists"]),
        }
        for row in rows
    ]


__all__ = ["NEAR_SCENES_LIMIT", "near_scenes"]
