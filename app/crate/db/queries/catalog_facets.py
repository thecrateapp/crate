"""Read catalog facets, their review state and the batches that wrote them."""

from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import read_scope

_STATUSES = ("found", "not_found", "mismatch", "pending", "error")


def artists_for_sweep(
    after_id: int, limit: int, *, session: Session | None = None
) -> list[dict]:
    """Return the next ``limit`` artists after ``after_id``, by id.

    ``mbid`` may be ``None``: the sweep decides what to do with artists the
    catalog cannot look up by identifier.
    """

    def _impl(current: Session) -> list[dict]:
        rows = current.execute(
            text("""
                SELECT id, name, mbid
                FROM library_artists
                WHERE id > :after_id
                ORDER BY id
                LIMIT :limit
            """),
            {"after_id": after_id, "limit": limit},
        ).mappings()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def artists_by_ids(
    artist_ids: Sequence[int], *, session: Session | None = None
) -> list[dict]:
    """Return the given artists (``id``, ``name``, ``mbid``), by id.

    Unknown ids are left out and repeated ids are returned once.
    """
    ids = list(dict.fromkeys(int(artist_id) for artist_id in artist_ids))
    if not ids:
        return []

    def _impl(current: Session) -> list[dict]:
        rows = current.execute(
            text("""
                SELECT id, name, mbid
                FROM library_artists
                WHERE id = ANY(:artist_ids)
                ORDER BY id
            """),
            {"artist_ids": ids},
        ).mappings()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def catalog_rows(
    artist_ids: Sequence[int], *, session: Session | None = None
) -> dict[int, list[dict]]:
    """Return every stored catalog row (active or not) for the given artists."""
    ids = list(dict.fromkeys(int(artist_id) for artist_id in artist_ids))
    if not ids:
        return {}

    def _impl(current: Session) -> dict[int, list[dict]]:
        rows = current.execute(
            text("""
                SELECT artist_id, dimension, slug, name, confidence, sources, role,
                       label_mbid, active, catalog_version, batch_id, updated_at
                FROM library_artist_catalog_facets
                WHERE artist_id = ANY(:artist_ids)
                ORDER BY artist_id, dimension, slug
            """),
            {"artist_ids": ids},
        ).mappings()
        grouped: dict[int, list[dict]] = {}
        for row in rows:
            grouped.setdefault(int(row["artist_id"]), []).append(dict(row))
        return grouped

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


_CURATED_SQL = (
    "SELECT artist_id, dimension, slug FROM library_artist_facets "
    "WHERE artist_id = ANY(:ids)"
)
_REJECTED_SQL = (
    "SELECT artist_id, dimension, slug FROM library_artist_catalog_rejections "
    "WHERE artist_id = ANY(:ids)"
)


def _value_sets(
    sql: str, artist_ids: Sequence[int], current: Session
) -> dict[int, set[tuple[str, str]]]:
    ids = list(dict.fromkeys(int(artist_id) for artist_id in artist_ids))
    if not ids:
        return {}
    rows = current.execute(text(sql), {"ids": ids}).mappings()
    values: dict[int, set[tuple[str, str]]] = {}
    for row in rows:
        values.setdefault(int(row["artist_id"]), set()).add(
            (str(row["dimension"]), str(row["slug"]))
        )
    return values


def curated_values(
    artist_ids: Sequence[int], *, session: Session | None = None
) -> dict[int, set[tuple[str, str]]]:
    """Return the ``(dimension, slug)`` pairs people approved (never catalog rows)."""
    if session is not None:
        return _value_sets(_CURATED_SQL, artist_ids, session)
    with read_scope() as current:
        return _value_sets(_CURATED_SQL, artist_ids, current)


def rejected_values(
    artist_ids: Sequence[int], *, session: Session | None = None
) -> dict[int, set[tuple[str, str]]]:
    """Return the ``(dimension, slug)`` pairs a person rejected for each artist."""
    if session is not None:
        return _value_sets(_REJECTED_SQL, artist_ids, session)
    with read_scope() as current:
        return _value_sets(_REJECTED_SQL, artist_ids, current)


def canonical_values(
    pairs: Sequence[tuple[str, str]], *, session: Session | None = None
) -> dict[tuple[str, str], tuple[str, str]]:
    """Map each ``(dimension, slug)`` that is a merged alias to its canonical value.

    Only aliases appear in the answer: a pair that is already canonical, or that
    Crate knows nothing about, is left out. The value is the canonical
    ``(slug, name)``.
    """
    if not pairs:
        return {}

    def _impl(current: Session) -> dict[tuple[str, str], tuple[str, str]]:
        rows = current.execute(
            text("""
                SELECT alias.dimension, alias.alias_slug, value.slug, value.name
                FROM genre_taxonomy_facet_aliases alias
                JOIN genre_taxonomy_facet_values value ON value.id = alias.facet_id
                WHERE (alias.dimension || ':' || alias.alias_slug) = ANY(:keys)
            """),
            {"keys": [f"{dimension}:{slug}" for dimension, slug in pairs]},
        )
        return {(row[0], row[1]): (row[2], row[3]) for row in rows}

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def canonical_slugs(
    pairs: Sequence[tuple[str, str]], *, session: Session | None = None
) -> dict[tuple[str, str], str]:
    """Like ``canonical_values``, keeping only the canonical slug."""
    return {
        key: value[0] for key, value in canonical_values(pairs, session=session).items()
    }


def states(
    status: str, limit: int, offset: int, *, session: Session | None = None
) -> list[dict]:
    """List the artists whose catalog lookup ended in ``status``, newest check first."""

    def _impl(current: Session) -> list[dict]:
        rows = current.execute(
            text("""
                SELECT state.artist_id, artist.name, artist.mbid, state.status,
                       state.name_match, state.catalog_version, state.checked_at,
                       state.error_code
                FROM library_artist_catalog_state state
                JOIN library_artists artist ON artist.id = state.artist_id
                WHERE state.status = :status
                ORDER BY state.checked_at DESC, state.artist_id
                LIMIT :limit OFFSET :offset
            """),
            {"status": status, "limit": limit, "offset": offset},
        ).mappings()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def previewed_batch_exists(
    catalog_version: str, *, session: Session | None = None
) -> bool:
    """Whether a batch of ``catalog_version`` is still waiting for review."""

    def _impl(current: Session) -> bool:
        return bool(
            current.execute(
                text("""
                    SELECT EXISTS (
                        SELECT 1 FROM catalog_facet_batches
                        WHERE status = 'previewed'
                          AND catalog_version = :catalog_version
                    )
                """),
                {"catalog_version": catalog_version},
            ).scalar_one()
        )

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def batch(batch_id: int, *, session: Session | None = None) -> dict:
    """Return one batch, or ``{}`` when it does not exist."""

    def _impl(current: Session) -> dict:
        row = (
            current.execute(
                text("""
                    SELECT id, kind, mode, status, catalog_version, created_at,
                           applied_at, undone_at, summary
                    FROM catalog_facet_batches
                    WHERE id = :id
                """),
                {"id": batch_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row is not None else {}

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def batches(
    limit: int, *, offset: int = 0, session: Session | None = None
) -> list[dict]:
    """List the newest batches first, skipping the first ``offset``."""

    def _impl(current: Session) -> list[dict]:
        rows = current.execute(
            text("""
                SELECT id, kind, mode, status, catalog_version, created_at,
                       applied_at, undone_at, summary
                FROM catalog_facet_batches
                ORDER BY id DESC
                LIMIT :limit OFFSET :offset
            """),
            {"limit": limit, "offset": offset},
        ).mappings()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def batch_change_counts(
    batch_ids: Sequence[int], *, session: Session | None = None
) -> dict[int, dict[str, dict[str, int]]]:
    """Count the recorded changes of each batch by dimension and action.

    Batches without changes (a policy batch, an unknown id) are left out.
    """
    ids = list(dict.fromkeys(int(batch_id) for batch_id in batch_ids))
    if not ids:
        return {}

    def _impl(current: Session) -> dict[int, dict[str, dict[str, int]]]:
        rows = current.execute(
            text("""
                SELECT batch_id, dimension, action, COUNT(*) AS total
                FROM catalog_facet_batch_changes
                WHERE batch_id = ANY(:batch_ids)
                GROUP BY batch_id, dimension, action
            """),
            {"batch_ids": ids},
        ).mappings()
        counts: dict[int, dict[str, dict[str, int]]] = {}
        for row in rows:
            by_dimension = counts.setdefault(int(row["batch_id"]), {})
            by_dimension.setdefault(str(row["dimension"]), {})[str(row["action"])] = (
                int(row["total"])
            )
        return counts

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def facet_counts(*, session: Session | None = None) -> dict[str, dict[str, int]]:
    """Count the stored catalog rows, active or not, by dimension and confidence."""

    def _impl(current: Session) -> dict[str, dict[str, int]]:
        rows = current.execute(
            text("""
                SELECT dimension, confidence, COUNT(*) AS total
                FROM library_artist_catalog_facets
                GROUP BY dimension, confidence
            """)
        ).mappings()
        counts: dict[str, dict[str, int]] = {}
        for row in rows:
            counts.setdefault(str(row["dimension"]), {})[str(row["confidence"])] = int(
                row["total"]
            )
        return counts

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def batch_changes(
    batch_id: int, limit: int, offset: int, *, session: Session | None = None
) -> list[dict]:
    """Page through the recorded changes of a batch, with the artist's name."""

    def _impl(current: Session) -> list[dict]:
        rows = current.execute(
            text("""
                SELECT change.artist_id, artist.name AS artist_name, change.dimension,
                       change.slug, change.action, change.before, change.after
                FROM catalog_facet_batch_changes change
                LEFT JOIN library_artists artist ON artist.id = change.artist_id
                WHERE change.batch_id = :batch_id
                ORDER BY change.artist_id, change.dimension, change.slug
                LIMIT :limit OFFSET :offset
            """),
            {"batch_id": batch_id, "limit": limit, "offset": offset},
        ).mappings()
        return [dict(row) for row in rows]

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def status_counts(*, session: Session | None = None) -> dict:
    """Return counts of lookup states, catalog rows and rejections."""

    def _impl(current: Session) -> dict:
        state_rows = current.execute(
            text(
                "SELECT status, COUNT(*) AS total "
                "FROM library_artist_catalog_state GROUP BY status"
            )
        ).mappings()
        by_status: dict[str, int] = dict.fromkeys(_STATUSES, 0)
        for row in state_rows:
            by_status[str(row["status"])] = int(row["total"])
        facets = (
            current.execute(
                text("""
                    SELECT COUNT(*) FILTER (WHERE active) AS active,
                           COUNT(*) FILTER (WHERE NOT active) AS inactive
                    FROM library_artist_catalog_facets
                """)
            )
            .mappings()
            .one()
        )
        rejections = current.execute(
            text("SELECT COUNT(*) FROM library_artist_catalog_rejections")
        ).scalar_one()
        return {
            "states": by_status,
            "facets": {
                "active": int(facets["active"]),
                "inactive": int(facets["inactive"]),
            },
            "rejections": int(rejections),
        }

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


__all__ = [
    "artists_by_ids",
    "artists_for_sweep",
    "batch",
    "batch_change_counts",
    "batch_changes",
    "batches",
    "canonical_slugs",
    "canonical_values",
    "catalog_rows",
    "curated_values",
    "facet_counts",
    "previewed_batch_exists",
    "rejected_values",
    "states",
    "status_counts",
]
