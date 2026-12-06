"""Erase a deleted account and the personal data that keeps no foreign key to it.

Deleting an account in the API only marks it ``deleted``, which lets an admin
restore it and gives the contributions cleanup its user row. This module is the
second step: once the retention window has passed, or an admin purges the
account, ``erase_user`` removes the row and everything that references it.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from crate.db.repositories.auth_user_admin import delete_user
from crate.db.tx import optional_scope

DEFAULT_RETENTION_DAYS = 30
RETENTION_SETTING = "deleted_account_retention_days"
REDACTED_TARGET = "[deleted user]"

# Columns with no foreign key to ``users`` that still hold a user id.
_NULLABLE_USER_COLUMNS: tuple[tuple[str, str], ...] = (
    ("audit_log", "user_id"),
    ("federation_audit_events", "actor_user_id"),
    ("federation_import_requests", "requested_by_user_id"),
    ("federation_import_requests", "approved_by_user_id"),
    ("federation_peer_grants", "created_by"),
    ("global_catalog_match_decisions", "admin_user_id"),
)


def list_users_due_for_erasure(
    *,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    limit: int = 50,
    now: datetime | None = None,
    session=None,
) -> list[int]:
    """Ids of deleted accounts whose retention window has passed, oldest first."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(
        days=max(int(retention_days), 0)
    )
    with optional_scope(session) as s:
        rows = s.execute(
            text(
                """
                SELECT id FROM users
                WHERE status = 'deleted' AND deleted_at IS NOT NULL
                  AND deleted_at <= :cutoff
                ORDER BY deleted_at, id
                LIMIT :limit
                """
            ),
            {"cutoff": cutoff, "limit": max(int(limit), 1)},
        ).scalars()
        return [int(row) for row in rows]


def erase_user(user_id: int, *, session=None) -> dict | None:
    """Erase a user that is already marked deleted. Returns None when it is not."""
    with optional_scope(session) as s:
        row = (
            s.execute(
                text("SELECT id, email, status FROM users WHERE id = :id FOR UPDATE"),
                {"id": user_id},
            )
            .mappings()
            .first()
        )
        if row is None or row["status"] != "deleted":
            return None
        email = row["email"]

        # Playlists: other members keep a shared playlist, the rest go with the owner.
        shared_result = s.execute(
            text(
                """
                UPDATE playlists p SET user_id = NULL
                WHERE p.user_id = :id AND EXISTS (
                    SELECT 1 FROM playlist_members m
                    WHERE m.playlist_id = p.id AND m.user_id <> :id
                )
                """
            ),
            {"id": user_id},
        )
        removed_result = s.execute(
            text("DELETE FROM playlists WHERE user_id = :id"), {"id": user_id}
        )
        shared = getattr(shared_result, "rowcount", 0)
        removed = getattr(removed_result, "rowcount", 0)
        s.execute(
            text(
                "UPDATE playlists SET managed_by_user_id = NULL "
                "WHERE managed_by_user_id = :id"
            ),
            {"id": user_id},
        )

        # The audit trail stays, without the person in it.
        s.execute(
            text(
                "UPDATE audit_log SET target_name = :redacted "
                "WHERE target_type = 'user' AND target_name = :email"
            ),
            {"redacted": REDACTED_TARGET, "email": email},
        )
        for table, column in _NULLABLE_USER_COLUMNS:
            s.execute(
                text(f"UPDATE {table} SET {column} = NULL WHERE {column} = :id"),
                {"id": user_id},
            )
        s.execute(
            text("DELETE FROM federation_stream_tickets WHERE local_user_id = :id"),
            {"id": user_id},
        )
        s.execute(
            text("DELETE FROM auth_invites WHERE lower(email) = lower(:email)"),
            {"email": email},
        )
        s.execute(
            text(
                "DELETE FROM ui_snapshots "
                "WHERE subject_key = :key AND scope LIKE 'home:%'"
            ),
            {"key": str(user_id)},
        )

        delete_user(user_id, session=s)
        return {
            "user_id": user_id,
            "playlists_deleted": int(removed or 0),
            "playlists_kept_shared": int(shared or 0),
        }


__all__ = [
    "DEFAULT_RETENTION_DAYS",
    "REDACTED_TARGET",
    "RETENTION_SETTING",
    "erase_user",
    "list_users_due_for_erasure",
]
