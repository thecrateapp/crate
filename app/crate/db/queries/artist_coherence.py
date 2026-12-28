"""Artists that share facets with a set of anchor artists.

Radio and Music Paths build their candidate pool from similar artists, genres and
audio distance. An artist of the same scene, era and label that none of those
reach (Gorilla Biscuits after Youth of Today, say) never enters the pool, so no
score can pick it. This query adds those artists, ranked by how much of the
anchors' context they share.
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import text

from crate.artist_coherence import DIMENSION_WEIGHTS
from crate.db.tx import optional_scope

_FACET_DIMENSIONS = tuple(
    dimension for dimension in DIMENSION_WEIGHTS if dimension != "genre"
)


def find_facet_neighbour_artists(
    anchor_names: Iterable[str],
    *,
    exclude_names: Iterable[str] = (),
    limit: int = 24,
    min_score: float = 0.35,
    session=None,
) -> list[dict]:
    """Library artists sharing scene, era, label or origin with the anchors.

    Each artist scores, against its closest single anchor, the summed weight of
    the dimensions they share (a dimension counts once however many values
    match). Dimensions shared with different anchors are not combined: an artist
    with one anchor's era and another's label is close to neither. Only artists
    at or above `min_score` are returned, best first, then by name. A shared
    scene alone (0.24) is not enough; a scene plus an era or a label is.
    """
    anchors = list(
        dict.fromkeys(str(name).lower().strip() for name in anchor_names if name)
    )
    if not anchors or limit <= 0:
        return []
    excluded = list(
        dict.fromkeys(
            [*anchors, *(str(name).lower().strip() for name in exclude_names if name)]
        )
    )
    params = {
        "anchors": anchors,
        "excluded": excluded,
        "limit": int(limit),
        "min_score": float(min_score),
        **{
            f"weight_{dimension}": DIMENSION_WEIGHTS[dimension]
            for dimension in _FACET_DIMENSIONS
        },
    }
    weight_case = "\n".join(
        f"WHEN '{dimension}' THEN :weight_{dimension}"
        for dimension in _FACET_DIMENSIONS
    )
    with optional_scope(session) as current:
        rows = (
            current.execute(
                text(
                    f"""
                    WITH anchor_ids AS (
                        SELECT id FROM library_artists WHERE LOWER(name) = ANY(:anchors)
                    ),
                    anchor_facets AS (
                        SELECT DISTINCT a.id AS anchor_id, f.dimension, f.slug
                        FROM artist_facet_assignments f
                        JOIN anchor_ids a ON a.id = f.artist_id
                    ),
                    shared AS (
                        SELECT DISTINCT af.anchor_id, f.artist_id, f.dimension
                        FROM artist_facet_assignments f
                        JOIN anchor_facets af
                          ON af.dimension = f.dimension AND af.slug = f.slug
                    ),
                    per_anchor AS (
                        SELECT anchor_id, artist_id,
                               SUM(CASE dimension {weight_case} ELSE 0 END) AS score
                        FROM shared
                        GROUP BY anchor_id, artist_id
                    )
                    SELECT a.name, MAX(p.score) AS score
                    FROM per_anchor p
                    JOIN library_artists a ON a.id = p.artist_id
                    WHERE NOT (LOWER(a.name) = ANY(:excluded))
                    GROUP BY a.id, a.name
                    HAVING MAX(p.score) >= :min_score
                    ORDER BY score DESC, a.name
                    LIMIT :limit
                    """
                ),
                params,
            )
            .mappings()
            .all()
        )
    return [{"artist": row["name"], "score": float(row["score"])} for row in rows]


__all__ = ["find_facet_neighbour_artists"]
