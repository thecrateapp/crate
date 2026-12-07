"""What Crate has stored about the catalog service, for the Admin Stack inspector.

Read from ``library_artist_catalog_state`` (about a thousand rows, one per library
artist), never from ``library_tracks`` and never by calling the service.
"""

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import read_scope

_STATUSES = ("found", "not_found", "mismatch", "pending", "error")


def brain_stack_facts(*, session: Session | None = None) -> dict | None:
    """Return the last version seen, the last sweep time and the counts by state.

    ``None`` means nothing has been stored yet, so there is nothing to show.
    """

    def _impl(current: Session) -> dict | None:
        by_status: dict[str, int] = dict.fromkeys(_STATUSES, 0)
        rows = current.execute(
            text(
                "SELECT status, COUNT(*) AS total, MAX(checked_at) AS checked_at "
                "FROM library_artist_catalog_state GROUP BY status"
            )
        ).mappings()
        last_checked_at = None
        stored = 0
        for row in rows:
            by_status[str(row["status"])] = int(row["total"])
            stored += int(row["total"])
            if last_checked_at is None or row["checked_at"] > last_checked_at:
                last_checked_at = row["checked_at"]
        if not stored:
            return None
        version = current.execute(
            text(
                "SELECT catalog_version FROM library_artist_catalog_state "
                "WHERE catalog_version IS NOT NULL "
                "ORDER BY checked_at DESC, artist_id LIMIT 1"
            )
        ).scalar_one_or_none()
        return {
            "catalog_version": version,
            "last_checked_at": last_checked_at,
            "by_status": by_status,
        }

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


__all__ = ["brain_stack_facts"]
