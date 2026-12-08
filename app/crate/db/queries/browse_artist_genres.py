from __future__ import annotations

from sqlalchemy import text

from crate.db.tx import read_scope


def get_artist_list_genres(artist_name: str) -> list[str]:
    with read_scope() as session:
        rows = (
            session.execute(
                text(
                    "SELECT g.name FROM artist_genres ag JOIN genres g ON ag.genre_id = g.id "
                    "WHERE ag.artist_name = :artist_name ORDER BY ag.weight DESC LIMIT 5"
                ),
                {"artist_name": artist_name},
            )
            .mappings()
            .all()
        )
        return [row["name"] for row in rows]


def get_artist_list_genres_map(
    artist_names: list[str], limit: int = 5
) -> dict[str, list[str]]:
    if not artist_names:
        return {}

    with read_scope() as session:
        rows = (
            session.execute(
                text(
                    """
                WITH ranked AS (
                    SELECT
                        ag.artist_name,
                        g.name,
                        ROW_NUMBER() OVER (
                            PARTITION BY ag.artist_name
                            ORDER BY ag.weight DESC NULLS LAST, g.name ASC
                        ) AS genre_rank
                    FROM artist_genres ag
                    JOIN genres g ON ag.genre_id = g.id
                    WHERE ag.artist_name = ANY(:artist_names)
                )
                SELECT artist_name, name
                FROM ranked
                WHERE genre_rank <= :limit
                ORDER BY artist_name ASC, genre_rank ASC
                """
                ),
                {"artist_names": artist_names, "limit": limit},
            )
            .mappings()
            .all()
        )

    genre_map = {artist_name: [] for artist_name in artist_names}
    for row in rows:
        genre_map.setdefault(row["artist_name"], []).append(row["name"])
    return genre_map


def get_artist_genres_by_name(artist_name: str, limit: int = 5) -> list[str]:
    with read_scope() as session:
        rows = (
            session.execute(
                text(
                    """
                SELECT g.name
                FROM artist_genres ag
                JOIN genres g ON g.id = ag.genre_id
                WHERE ag.artist_name = :artist_name
                ORDER BY ag.weight DESC
                LIMIT :limit
                """
                ),
                {"artist_name": artist_name, "limit": limit},
            )
            .mappings()
            .all()
        )
        return [row["name"] for row in rows]


def get_artist_canonical_genres_by_name(artist_name: str, limit: int = 30) -> list[str]:
    """Return taxonomy-resolved genre names, deduplicated by canonical node."""
    with read_scope() as session:
        rows = (
            session.execute(
                text("""
                    SELECT canonical_name
                    FROM (
                        SELECT COALESCE(node.name, genre.name) AS canonical_name,
                               COALESCE(node.slug, genre.slug) AS canonical_slug,
                               MAX(assignment.weight) AS weight
                        FROM artist_genres assignment
                        JOIN genres genre ON genre.id = assignment.genre_id
                        LEFT JOIN genre_taxonomy_aliases alias
                          ON alias.alias_slug = genre.slug
                        LEFT JOIN genre_taxonomy_nodes node
                          ON node.id = alias.genre_id
                        WHERE assignment.artist_name = :artist_name
                        GROUP BY COALESCE(node.name, genre.name),
                                 COALESCE(node.slug, genre.slug)
                    ) resolved
                    ORDER BY weight DESC NULLS LAST, canonical_name
                    LIMIT :limit
                """),
                {"artist_name": artist_name, "limit": limit},
            )
            .mappings()
            .all()
        )
        return [row["canonical_name"] for row in rows]


def _artist_top_genres(session, artist_name: str) -> list[str]:
    rows = (
        session.execute(
            text(
                "SELECT g.name FROM artist_genres ag JOIN genres g ON ag.genre_id = g.id "
                "WHERE ag.artist_name = :artist_name ORDER BY ag.weight DESC"
            ),
            {"artist_name": artist_name},
        )
        .mappings()
        .all()
    )
    return [row["name"] for row in rows]


def _artist_genre_profile(session, artist_name: str, limit: int) -> list[dict]:
    rows = (
        session.execute(
            text(
                """
            SELECT g.name, g.slug, ag.weight, ag.source
            FROM artist_genres ag
            JOIN genres g ON g.id = ag.genre_id
            WHERE ag.artist_name = :artist_name
            ORDER BY ag.weight DESC NULLS LAST, g.name ASC
            LIMIT :limit
            """
            ),
            {"artist_name": artist_name, "limit": limit},
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


def get_artist_top_genres(artist_name: str) -> list[str]:
    with read_scope() as session:
        return _artist_top_genres(session, artist_name)


def get_artist_genre_profile(artist_name: str, limit: int = 100) -> list[dict]:
    with read_scope() as session:
        return _artist_genre_profile(session, artist_name, limit)


def get_artist_genre_page_data(
    artist_name: str, artist_id: int | None, *, profile_limit: int = 100
) -> dict:
    """Read the artist page's genres, genre profile and facets in one scope."""
    from crate.db.jobs.entity_enrichment import latest_entity_suggestion
    from crate.db.queries.artist_facets import get_artist_facets
    from crate.db.queries.entities import get_artist_entities

    with read_scope() as session:
        entities = (
            get_artist_entities(artist_id, session=session)
            if isinstance(artist_id, int)
            else {"scenes": [], "labels": []}
        )
        return {
            **entities,
            "entity_suggestion_task_id": (
                latest_entity_suggestion(artist_id, session=session)
                if isinstance(artist_id, int)
                else None
            ),
            "top_genres": _artist_top_genres(session, artist_name),
            "genre_rows": _artist_genre_profile(session, artist_name, profile_limit),
            "facets": (
                get_artist_facets(artist_id, session=session)
                if isinstance(artist_id, int)
                else []
            ),
        }


def get_all_artist_genre_map(
    artist_names: list[str] | None = None, limit: int | None = None
) -> dict[str, list[str]]:
    if artist_names is not None and not artist_names:
        return {}

    genre_map: dict[str, list[str]] = {}
    where_sql = ""
    params: dict[str, object] = {}
    if artist_names is not None:
        where_sql = "WHERE ag.artist_name = ANY(:artist_names)"
        params["artist_names"] = artist_names

    if limit is not None:
        params["limit"] = limit
        query = f"""
            WITH ranked AS (
                SELECT
                    ag.artist_name,
                    g.name,
                    ROW_NUMBER() OVER (
                        PARTITION BY ag.artist_name
                        ORDER BY ag.weight DESC NULLS LAST, g.name ASC
                    ) AS genre_rank
                FROM artist_genres ag
                JOIN genres g ON ag.genre_id = g.id
                {where_sql}
            )
            SELECT artist_name, name
            FROM ranked
            WHERE genre_rank <= :limit
            ORDER BY artist_name ASC, genre_rank ASC
        """
    else:
        query = f"""
            SELECT ag.artist_name, g.name
            FROM artist_genres ag
            JOIN genres g ON ag.genre_id = g.id
            {where_sql}
            ORDER BY ag.artist_name ASC, ag.weight DESC NULLS LAST, g.name ASC
        """

    with read_scope() as session:
        rows = session.execute(text(query), params).mappings().all()
        for row in rows:
            genre_map.setdefault(row["artist_name"], []).append(row["name"])
    return genre_map


def get_all_artist_genre_map_for_shows() -> dict[str, list[str]]:
    """Same query as get_all_artist_genre_map, used in upcoming endpoint."""
    return get_all_artist_genre_map()


__all__ = [
    "get_all_artist_genre_map",
    "get_all_artist_genre_map_for_shows",
    "get_artist_canonical_genres_by_name",
    "get_artist_genre_page_data",
    "get_artist_genre_profile",
    "get_artist_genres_by_name",
    "get_artist_list_genres",
    "get_artist_list_genres_map",
    "get_artist_top_genres",
]
