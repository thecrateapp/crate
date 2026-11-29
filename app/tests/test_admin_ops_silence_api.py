"""Silence endpoints for known overview problems."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

RUNTIME = "ops.runtime.manage"
KEY = "storage:disk_full"
ID_KEY = "backups:copy_late:3f2a9c"


def _state(now: datetime) -> dict:
    def problem(key, subsystem):
        return {
            "key": key,
            "subsystem": subsystem,
            "severity": "warning",
            "title": "Problem",
            "detail": "detail",
            "href": "/x",
            "since": now.isoformat(),
            "silenced": None,
            "escalated": False,
        }

    def sub(sid):
        return {
            "id": sid,
            "label": sid,
            "state": "warning",
            "silenced": False,
            "figure": None,
            "href": "/x",
            "reason": None,
        }

    return {
        "evaluated_at": now.isoformat(),
        "verdict": "warning",
        "scope": {"checked": 2, "no_signal": 0},
        "subsystems": [sub("storage"), sub("backups")],
        "problems": [problem(KEY, "storage"), problem(ID_KEY, "backups")],
        "pulse": None,
        "history": {},
    }


@pytest.fixture
def api_without_overview(pg_db, test_app, monkeypatch):
    """Authenticated client with no stored overview yet."""
    session = {"caps": {RUNTIME}}

    async def resolve_user(self, request):
        from crate.db.tx import read_scope

        with read_scope() as s:
            uid = s.execute(text("SELECT min(id) FROM users")).scalar_one()
        return {"id": uid, "role": "user", "username": "ops"}

    monkeypatch.setattr("crate.api.auth.AuthMiddleware.resolve_user", resolve_user)
    monkeypatch.setattr(
        "crate.api.permissions.has_capability",
        lambda user, cap: bool(user) and cap in session["caps"],
    )
    test_app.session = session
    return test_app


@pytest.fixture
def api(api_without_overview):
    from crate.db.repositories.ops_overview_state import save_overview

    save_overview(_state(datetime.now(timezone.utc)), delete_silence_keys=[])
    return api_without_overview


def _stored_problem(key: str) -> dict:
    from crate.db.ops_runtime import get_ops_runtime_state

    state = get_ops_runtime_state("system_overview")
    return next(p for p in state["problems"] if p["key"] == key)


def _silence_row(key: str):
    from crate.db.repositories.ops_problem_silences import list_problem_silences

    return next((r for r in list_problem_silences() if r["problem_key"] == key), None)


def test_silence_requires_runtime_manage(api):
    api.session["caps"] = set()
    resp = api.post(f"/api/admin/ops/problems/{KEY}/silence", json={"duration": "24h"})
    assert resp.status_code == 403
    assert api.delete(f"/api/admin/ops/problems/{KEY}/silence").status_code == 403


def test_silence_unknown_problem_is_404(api):
    resp = api.post(
        "/api/admin/ops/problems/nope:missing/silence", json={"duration": "24h"}
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Unknown problem"


def test_silence_rejects_unknown_duration(api):
    resp = api.post(f"/api/admin/ops/problems/{KEY}/silence", json={"duration": "1y"})
    assert resp.status_code == 422


def test_silence_accepts_keys_with_colons_and_ids(api):
    resp = api.post(
        f"/api/admin/ops/problems/{ID_KEY}/silence", json={"duration": "7d"}
    )
    assert resp.status_code == 204
    assert _silence_row(ID_KEY)["silenced_severity"] == "warning"
    assert _stored_problem(ID_KEY)["silenced"] is not None


def test_silence_24h_sets_until_about_a_day_ahead(api):
    resp = api.post(f"/api/admin/ops/problems/{KEY}/silence", json={"duration": "24h"})
    assert resp.status_code == 204
    until = datetime.fromisoformat(_stored_problem(KEY)["silenced"]["until"])
    delta = until - datetime.now(timezone.utc)
    assert timedelta(hours=23, minutes=55) < delta < timedelta(hours=24, minutes=1)


def test_silence_until_change_stores_null_until(api):
    resp = api.post(
        f"/api/admin/ops/problems/{KEY}/silence", json={"duration": "until_change"}
    )
    assert resp.status_code == 204
    assert _silence_row(KEY)["until"] is None
    assert _stored_problem(KEY)["silenced"]["until"] is None


def test_delete_clears_the_silence_and_is_idempotent(api):
    api.post(f"/api/admin/ops/problems/{KEY}/silence", json={"duration": "24h"})
    assert api.delete(f"/api/admin/ops/problems/{KEY}/silence").status_code == 204
    assert _silence_row(KEY) is None
    assert _stored_problem(KEY)["silenced"] is None
    assert api.delete(f"/api/admin/ops/problems/{KEY}/silence").status_code == 204


def _snapshot_with_stored_overview() -> dict:
    from crate.db.ops_overview_snapshot import build_overview_section
    from crate.db.ops_runtime import get_ops_runtime_state

    now = datetime.now(timezone.utc)
    return {
        "snapshot": {
            "scope": "ops",
            "subject_key": "dashboard",
            "built_at": now.isoformat(),
            "stale_after": now.isoformat(),
            "stale": False,
            "version": 1,
        },
        "status": {"scanning": False, "issue_count": 0},
        "stats": {"artists": 0, "albums": 0, "tracks": 0},
        "analytics": {},
        "live": {"worker_slots": {"max": 1, "active": 0}},
        "recent": {"pending_imports": 0},
        "analysis": {},
        "overview": build_overview_section(
            get_ops_runtime_state("system_overview"), now
        ),
    }


def test_ops_snapshot_serves_a_silenced_problem(api, monkeypatch):
    resp = api.post(f"/api/admin/ops/problems/{KEY}/silence", json={"duration": "24h"})
    assert resp.status_code == 204
    monkeypatch.setattr(
        "crate.api.admin_ops.get_cached_ops_snapshot",
        lambda fresh=False: _snapshot_with_stored_overview(),
    )

    resp = api.get("/api/admin/ops-snapshot")

    assert resp.status_code == 200, resp.text
    problem = next(p for p in resp.json()["overview"]["problems"] if p["key"] == KEY)
    assert isinstance(problem["silenced"]["by"], int)
    assert problem["silenced"]["by"] == _silence_row(KEY)["created_by"]


def test_silence_without_a_stored_overview_is_404(api_without_overview):
    resp = api_without_overview.post(
        f"/api/admin/ops/problems/{KEY}/silence", json={"duration": "24h"}
    )
    assert resp.status_code == 404
    assert _silence_row(KEY) is None


def test_ops_snapshot_without_a_stored_overview_serves_null(api_without_overview):
    resp = api_without_overview.get("/api/admin/ops-snapshot?fresh=true")

    assert resp.status_code == 200, resp.text
    assert resp.json()["overview"] is None


def test_delete_of_an_unknown_key_is_an_idempotent_204(api):
    resp = api.delete("/api/admin/ops/problems/nope:missing/silence")
    assert resp.status_code == 204
    assert _stored_problem(KEY)["silenced"] is None
