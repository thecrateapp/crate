"""Shared persistence for reusable facet values and assignment revisions."""

from sqlalchemy import text

from crate.genre_facets import genre_facet_revision


class FacetAssignmentConflict(Exception):
    """The source or its assignments changed after the editor loaded them."""


def select_assigned_facets(
    session, genre_id: int, *, hybrid: bool = False
) -> list[dict]:
    assignment_table = (
        "genre_taxonomy_raw_tag_facets" if hybrid else "genre_taxonomy_node_facets"
    )
    return [
        dict(row)
        for row in session.execute(
            text(f"""
                SELECT facet.dimension, facet.slug, facet.name
                FROM {assignment_table} assignment
                JOIN genre_taxonomy_facet_values facet ON facet.id = assignment.facet_id
                WHERE assignment.genre_id = :genre_id
                ORDER BY facet.dimension, facet.slug
            """),
            {"genre_id": genre_id},
        ).mappings()
    ]


def require_facet_revision(
    session, genre_id: int, expected: str | None, *, hybrid: bool = False
) -> None:
    if expected is not None and expected != genre_facet_revision(
        select_assigned_facets(session, genre_id, hybrid=hybrid)
    ):
        raise FacetAssignmentConflict(
            "Facets changed. Reopen the editor to see the current assignments."
        )


__all__ = [
    "FacetAssignmentConflict",
    "require_facet_revision",
    "select_assigned_facets",
]
