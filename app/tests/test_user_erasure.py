from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from crate.db.repositories.user_erasure import (
    REDACTED_TARGET,
    erase_user,
    list_users_due_for_erasure,
)
from crate.db.tx import transaction_scope
from crate.worker_handlers import user_erasure as handler


def _make_user(s, email: str, *, status: str = "deleted", days_ago: int = 40) -> int:
    deleted_at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return int(
        s.execute(
            text(
                """
                INSERT INTO users (email, username, status, deleted_at, created_at)
                VALUES (:email, :email, :status, :deleted_at, now())
                RETURNING id
                """
            ),
            {
                "email": email,
                "status": status,
                "deleted_at": deleted_at if status == "deleted" else None,
            },
        ).scalar_one()
    )


def _referencing_columns(s) -> list[tuple[str, str]]:
    rows = s.execute(
        text(
            """
            SELECT cl.relname, a.attname
            FROM pg_constraint pc
            JOIN pg_class cl ON cl.oid = pc.conrelid
            JOIN pg_class tgt ON tgt.oid = pc.confrelid
            JOIN pg_attribute a ON a.attrelid = pc.conrelid AND a.attnum = ANY(pc.conkey)
            WHERE tgt.relname = 'users' AND pc.contype = 'f'
            ORDER BY 1, 2
            """
        )
    ).all()
    return [(r[0], r[1]) for r in rows]


def test_due_users_respect_the_retention_window(pg_db):
    with transaction_scope() as s:
        old = _make_user(s, "old@example.test", days_ago=40)
        recent = _make_user(s, "recent@example.test", days_ago=5)
        active = _make_user(s, "active@example.test", status="active")
        due = list_users_due_for_erasure(retention_days=30, session=s)
        assert old in due
        assert recent not in due
        assert active not in due
        assert recent in list_users_due_for_erasure(retention_days=0, session=s)


def test_erase_user_ignores_accounts_that_are_not_deleted(pg_db):
    with transaction_scope() as s:
        active = _make_user(s, "keep@example.test", status="active")
    assert erase_user(active) is None
    with transaction_scope() as s:
        assert (
            s.execute(
                text("SELECT count(*) FROM users WHERE id = :id"), {"id": active}
            ).scalar_one()
            == 1
        )


def test_erase_user_leaves_no_foreign_key_references(pg_db):
    """Every column that references users must be empty for the erased id.

    The list comes from the database, so a table added later with a blocking
    foreign key fails here instead of failing in production.
    """
    with transaction_scope() as s:
        uid = _make_user(s, "erase@example.test")
        s.execute(
            text(
                "INSERT INTO playlists (name, user_id, created_at, updated_at) "
                "VALUES ('private', :id, now(), now())"
            ),
            {"id": uid},
        )
        s.execute(
            text(
                "INSERT INTO audit_log (timestamp, action, target_type, target_name, "
                "details_json, user_id) VALUES (now(), 'delete_user', 'user', "
                ":email, '{}', :id)"
            ),
            {"id": uid, "email": "erase@example.test"},
        )
        s.execute(
            text(
                "INSERT INTO sessions (id, user_id, created_at, expires_at, last_seen_ip) "
                "VALUES ('s-erase', :id, now(), now() + interval '1 day', '203.0.113.9')"
            ),
            {"id": uid},
        )

    result = erase_user(uid)
    assert result is not None
    assert result["playlists_deleted"] == 1

    with transaction_scope() as s:
        for table, column in _referencing_columns(s):
            remaining = s.execute(
                text(f"SELECT count(*) FROM {table} WHERE {column} = :id"),
                {"id": uid},
            ).scalar_one()
            assert remaining == 0, f"{table}.{column} still references the user"
        assert (
            s.execute(
                text("SELECT count(*) FROM users WHERE id = :id"), {"id": uid}
            ).scalar_one()
            == 0
        )
        target = s.execute(
            text(
                "SELECT target_name FROM audit_log "
                "WHERE action = 'delete_user' AND target_type = 'user'"
            )
        ).scalar_one()
        assert target == REDACTED_TARGET


def test_shared_playlists_survive_without_an_owner(pg_db):
    with transaction_scope() as s:
        owner = _make_user(s, "owner@example.test")
        member = _make_user(s, "member@example.test", status="active")
        playlist_id = s.execute(
            text(
                "INSERT INTO playlists (name, user_id, is_collaborative, created_at, updated_at) "
                "VALUES ('shared', :id, true, now(), now()) RETURNING id"
            ),
            {"id": owner},
        ).scalar_one()
        s.execute(
            text(
                "INSERT INTO playlist_members (playlist_id, user_id, role, created_at) "
                "VALUES (:p, :u, 'editor', now())"
            ),
            {"p": playlist_id, "u": member},
        )

    result = erase_user(owner)
    assert result is not None
    assert result["playlists_kept_shared"] == 1
    with transaction_scope() as s:
        owner_of_playlist = s.execute(
            text("SELECT user_id FROM playlists WHERE id = :id"), {"id": playlist_id}
        ).one()
        assert owner_of_playlist[0] is None


def test_handler_sweep_erases_only_users_past_retention(pg_db, monkeypatch):
    monkeypatch.setattr(handler, "retention_days", lambda: 30)
    with transaction_scope() as s:
        old = _make_user(s, "old2@example.test", days_ago=45)
        recent = _make_user(s, "recent2@example.test", days_ago=3)

    result = handler._handle_erase_deleted_users("t1", {}, {})
    assert result["erased"] == 1

    with transaction_scope() as s:
        ids = {
            r[0]
            for r in s.execute(
                text("SELECT id FROM users WHERE id IN (:a, :b)"),
                {"a": old, "b": recent},
            )
        }
    assert ids == {recent}


def test_handler_purges_one_user_regardless_of_window(pg_db):
    with transaction_scope() as s:
        uid = _make_user(s, "now@example.test", days_ago=0)
    result = handler._handle_erase_deleted_users("t2", {"user_id": uid}, {})
    assert result["erased"] == 1


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, 30), ("", 30), ("7", 7), ("0", 0), ("-1", None), ("abc", 30)],
)
def test_retention_setting_parsing(monkeypatch, raw, expected):
    monkeypatch.setattr(handler, "get_setting", lambda key, default=None: raw)
    assert handler.retention_days() == expected


def test_sweep_is_disabled_when_retention_is_negative(monkeypatch):
    monkeypatch.setattr(handler, "retention_days", lambda: None)
    assert handler._handle_erase_deleted_users("t3", {}, {}) == {
        "erased": 0,
        "skipped": "retention_disabled",
    }
