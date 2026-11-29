import pytest


def test_build_live_activity_payload_prefers_worker_runtime_state(monkeypatch):
    import crate.db.ops_snapshot_builders as ops_snapshot
    import crate.db.ops_snapshot_activity as ops_snapshot_activity

    runtime_state = {
        "engine": "dramatiq",
        "running_count": 2,
        "pending_count": 3,
        "running_tasks": [
            {
                "id": "r1",
                "type": "scan",
                "status": "running",
                "pool": "default",
                "progress": {},
                "created_at": None,
                "started_at": None,
                "updated_at": None,
            }
        ],
        "pending_tasks": [
            {
                "id": "p1",
                "type": "library_sync",
                "status": "pending",
                "pool": "heavy",
                "progress": {},
                "created_at": None,
                "started_at": None,
                "updated_at": None,
            }
        ],
        "recent_tasks": [
            {"id": "r1", "type": "scan", "status": "running", "updated_at": None}
        ],
        "worker_slots": {"max": 6, "active": 2},
        "queue_breakdown": {
            "running": {"fast": 0, "default": 1, "heavy": 1},
            "pending": {"fast": 0, "default": 0, "heavy": 1},
        },
        "db_heavy_gate": {"active": 1, "pending": 1, "blocking": True},
        "scan": {"running": True, "progress": {"phase": "scan"}},
    }

    monkeypatch.setattr(
        ops_snapshot_activity,
        "get_worker_live_state",
        lambda max_age_seconds=30: runtime_state,
    )
    monkeypatch.setattr(
        ops_snapshot_activity,
        "list_tasks",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("list_tasks should not be called")
        ),
    )
    monkeypatch.setattr(ops_snapshot_activity, "get_latest_scan", lambda: None)
    monkeypatch.setattr(ops_snapshot_activity, "get_open_issue_total", lambda: 0)
    monkeypatch.setattr(
        ops_snapshot_activity, "count_import_queue_items", lambda status="pending": 0
    )

    live = ops_snapshot.build_live_activity_payload()
    recent = ops_snapshot.build_recent_activity_payload()
    status = ops_snapshot.build_public_status_payload(live)

    assert live["engine"] == "dramatiq"
    assert len(live["running_tasks"]) == 1
    assert len(live["pending_tasks"]) == 1
    assert live["queue_breakdown"] == runtime_state["queue_breakdown"]
    assert live["db_heavy_gate"] == runtime_state["db_heavy_gate"]
    assert "systems" not in live
    assert recent["tasks"] == [
        {
            "id": "r1",
            "type": "scan",
            "status": "running",
            "created_at": None,
            "updated_at": None,
        }
    ]
    assert status["scanning"] is True
    assert status["progress"] == {"phase": "scan"}


def test_build_analysis_payload_uses_stale_runtime_state_without_recomputing(
    monkeypatch,
):
    import crate.db.ops_snapshot_pipeline as ops_snapshot_pipeline

    calls: list[int | None] = []

    def fake_get_ops_runtime_state(key, *, max_age_seconds=None):
        calls.append(max_age_seconds)
        if max_age_seconds is None:
            return {
                "total": 10,
                "analysis_done": 8,
                "last_fingerprinted": {
                    "title": "Latest fingerprint",
                    "source": "chromaprint-v1",
                },
            }
        return None

    monkeypatch.setattr(
        ops_snapshot_pipeline, "get_ops_runtime_state", fake_get_ops_runtime_state
    )

    payload = ops_snapshot_pipeline.build_analysis_payload()

    assert payload["total"] == 10
    assert payload["analysis_done"] == 8
    assert payload["last_fingerprinted"]["source"] == "chromaprint-v1"
    assert payload["stale"] is True
    assert calls == [180, None]


def test_build_analysis_payload_returns_empty_when_runtime_state_missing(monkeypatch):
    import crate.db.ops_snapshot_pipeline as ops_snapshot_pipeline

    monkeypatch.setattr(
        ops_snapshot_pipeline,
        "get_ops_runtime_state",
        lambda key, *, max_age_seconds=None: None,
    )

    payload = ops_snapshot_pipeline.build_analysis_payload()

    assert payload["unavailable"] is True
    assert payload["stale"] is True
    assert payload["total"] == 0
    assert payload["last_fingerprinted"] == {}


def _overview_state(evaluated_at, **overrides):
    state = {
        "evaluated_at": evaluated_at.isoformat(),
        "verdict": "ok",
        "scope": {"checked": 11, "no_signal": 0},
        "subsystems": [
            {
                "id": "workers",
                "label": "Workers",
                "state": "ok",
                "silenced": False,
                "figure": "3 running",
                "href": "/tasks",
                "reason": None,
            }
        ],
        "problems": [
            {
                "key": "storage:disk_full",
                "subsystem": "storage",
                "severity": "warning",
                "title": "Disk almost full",
                "detail": "92% used",
                "href": "/storage",
                "since": evaluated_at.isoformat(),
                "silenced": None,
                "escalated": False,
            }
        ],
        "pulse": None,
        "history": {"workers": [1, 2, 3]},
        "updated_at": evaluated_at,
    }
    state.update(overrides)
    return state


def test_build_overview_section_none_state_returns_none():
    from datetime import datetime, timezone

    from crate.db.ops_overview_snapshot import build_overview_section

    assert build_overview_section(None, datetime.now(timezone.utc)) is None


def test_build_overview_section_fresh_state_has_no_stall_and_strips_history():
    from datetime import datetime, timedelta, timezone

    from crate.db.ops_overview_snapshot import build_overview_section

    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    state = _overview_state(now - timedelta(seconds=179))

    section = build_overview_section(state, now)

    assert section is not None
    assert "history" not in section
    assert "updated_at" not in section
    assert section["verdict"] == "ok"
    assert [p["key"] for p in section["problems"]] == ["storage:disk_full"]
    assert section["subsystems"][0]["state"] == "ok"
    # input is not mutated
    assert "history" in state


def _stalled_state(evaluated_at):
    state = _overview_state(evaluated_at, verdict="warning")
    state["scope"] = {"checked": 2, "no_signal": 1}
    state["subsystems"] = [
        *state["subsystems"],
        {
            "id": "storage",
            "label": "Storage",
            "state": "warning",
            "silenced": True,
            "figure": "92% used",
            "href": "/storage",
            "reason": None,
        },
        {
            "id": "backups",
            "label": "Backups",
            "state": "no_signal",
            "silenced": False,
            "figure": None,
            "href": "/backups",
            "reason": "No data",
        },
    ]
    state["pulse"] = {"listeners_now": 3, "evaluated_at": evaluated_at.isoformat()}
    return state


def test_build_overview_section_stale_state_keeps_only_the_stall_problem():
    from datetime import datetime, timedelta, timezone

    from crate.db.ops_overview_snapshot import build_overview_section

    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    evaluated_at = now - timedelta(seconds=181)
    state = _stalled_state(evaluated_at)

    section = build_overview_section(state, now)

    assert section["verdict"] == "critical"
    assert section["problems"] == [
        {
            "key": "workers:overview_stalled",
            "subsystem": "workers",
            "severity": "critical",
            "title": "Health evaluation has not run for 3 min",
            "detail": "The worker service loop is not evaluating the system.",
            "href": "/tasks",
            "since": evaluated_at.isoformat(),
            "silenced": None,
            "escalated": False,
        }
    ]
    assert "history" not in section
    assert state["verdict"] == "warning"
    assert state["subsystems"][0]["state"] == "ok"
    assert len(state["problems"]) == 1


def test_build_overview_section_stale_state_marks_workers_critical():
    from datetime import datetime, timedelta, timezone

    from crate.db.ops_overview_snapshot import build_overview_section

    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    section = build_overview_section(_stalled_state(now - timedelta(seconds=181)), now)

    workers = section["subsystems"][0]
    assert workers["id"] == "workers"
    assert workers["state"] == "critical"
    assert workers["silenced"] is False
    assert workers["reason"] is None
    assert workers["figure"] is None


def test_build_overview_section_stale_state_shows_other_subsystems_without_signal():
    from datetime import datetime, timedelta, timezone

    from crate.db.ops_overview_snapshot import build_overview_section

    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    section = build_overview_section(_stalled_state(now - timedelta(seconds=181)), now)

    others = section["subsystems"][1:]
    assert [s["id"] for s in others] == ["storage", "backups"]
    for sub in others:
        assert sub["state"] == "no_signal"
        assert sub["reason"] == "stale input"
        assert sub["silenced"] is False
        assert sub["figure"] is None


def test_build_overview_section_stale_state_recomputes_scope_and_drops_pulse():
    from datetime import datetime, timedelta, timezone

    from crate.db.ops_overview_snapshot import build_overview_section

    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    section = build_overview_section(_stalled_state(now - timedelta(seconds=181)), now)

    assert section["scope"] == {"checked": 1, "no_signal": 2}
    assert section["pulse"] is None


@pytest.mark.parametrize("evaluated_at", [None, "not-a-date"])
def test_build_overview_section_missing_or_bad_evaluated_at_is_stalled(evaluated_at):
    from datetime import datetime, timezone

    from crate.db.ops_overview_snapshot import build_overview_section

    now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    state = _overview_state(now)
    state["evaluated_at"] = evaluated_at

    section = build_overview_section(state, now)

    assert section["problems"][0]["key"] == "workers:overview_stalled"
    assert section["verdict"] == "critical"


def _patch_snapshot_deps(monkeypatch, overview_state):
    import crate.db.ops_snapshot_pipeline as pipeline

    monkeypatch.setattr(pipeline, "get_worker_live_state", lambda: {})
    monkeypatch.setattr(pipeline, "get_latest_scan", lambda: None)
    monkeypatch.setattr(
        pipeline, "count_import_queue_items", lambda status="pending": 0
    )
    monkeypatch.setattr(pipeline, "get_library_stats", lambda include_formats=False: {})
    monkeypatch.setattr(pipeline, "get_overview_stat_summary", lambda: {})
    monkeypatch.setattr(pipeline, "get_track_distribution_summary", lambda: {})
    monkeypatch.setattr(pipeline, "build_stats_payload", lambda **kw: {})
    monkeypatch.setattr(pipeline, "build_analytics_payload", lambda **kw: {})
    monkeypatch.setattr(pipeline, "build_live_activity_payload", lambda wl: {})
    monkeypatch.setattr(pipeline, "build_recent_activity_payload", lambda **kw: {})
    monkeypatch.setattr(pipeline, "build_analysis_payload", lambda: {})
    monkeypatch.setattr(pipeline, "build_public_status_payload", lambda *a, **kw: {})
    monkeypatch.setattr(pipeline, "get_issue_counts", lambda: {})
    monkeypatch.setattr(pipeline, "build_upcoming_shows_payload", lambda: [])
    monkeypatch.setattr(pipeline, "build_runtime_payload", lambda: {})
    monkeypatch.setattr(pipeline, "build_eventing_payload", lambda: {})
    monkeypatch.setattr(pipeline, "set_ops_runtime_state", lambda *a, **kw: None)

    def fake_state(key, *, max_age_seconds=None):
        assert key == "system_overview"
        return overview_state

    monkeypatch.setattr(pipeline, "get_ops_runtime_state", fake_state)
    return pipeline


def test_build_ops_snapshot_payload_includes_overview(monkeypatch):
    from datetime import datetime, timezone

    pipeline = _patch_snapshot_deps(
        monkeypatch, _overview_state(datetime.now(timezone.utc))
    )

    payload = pipeline.build_ops_snapshot_payload()

    assert payload["overview"]["verdict"] == "ok"
    assert payload["overview"]["problems"][0]["key"] == "storage:disk_full"
    assert "history" not in payload["overview"]


def test_build_ops_snapshot_payload_overview_none_without_state(monkeypatch):
    pipeline = _patch_snapshot_deps(monkeypatch, None)

    payload = pipeline.build_ops_snapshot_payload()

    assert payload["overview"] is None


def test_ops_snapshot_endpoint_keeps_overview_field(test_app):
    from datetime import datetime, timezone
    from unittest.mock import patch

    from crate.db.ops_overview_snapshot import build_overview_section

    section = build_overview_section(
        _overview_state(datetime.now(timezone.utc)), datetime.now(timezone.utc)
    )
    snapshot = {
        "snapshot": {
            "scope": "ops:dashboard",
            "subject_key": "global",
            "generated_at": "2026-11-29T12:00:00+00:00",
            "built_at": "2026-11-29T12:00:00+00:00",
            "stale_after": "2026-11-29T12:01:00+00:00",
            "stale": False,
            "version": 1,
        },
        "status": {"scanning": False, "issue_count": 0},
        "stats": {"artists": 0, "albums": 0, "tracks": 0},
        "analytics": {},
        "live": {"worker_slots": {"max": 1, "active": 0}},
        "recent": {"pending_imports": 0},
        "analysis": {},
        "overview": section,
    }
    with patch("crate.api.admin_ops.get_cached_ops_snapshot", return_value=snapshot):
        resp = test_app.get("/api/admin/ops-snapshot")

    assert resp.status_code == 200, resp.text
    overview = resp.json()["overview"]
    assert overview["problems"][0]["key"] == "storage:disk_full"
    assert overview["subsystems"][0]["id"] == "workers"
    assert "history" not in overview


def test_ops_snapshot_max_age_outlives_the_overview_event_heartbeat(monkeypatch):
    import crate.db.ops_snapshot as ops_snapshot
    from crate.ops_overview.service import EVENT_HEARTBEAT_SECONDS

    seen = {}
    monkeypatch.setattr(
        ops_snapshot, "get_or_build_ui_snapshot", lambda **kw: seen.update(kw) or {}
    )

    ops_snapshot.get_cached_ops_snapshot()

    assert seen["max_age_seconds"] == 150
    assert EVENT_HEARTBEAT_SECONDS == 110
    # One full 60 s evaluation of slack, minus jitter, past the heartbeat.
    assert seen["max_age_seconds"] - EVENT_HEARTBEAT_SECONDS >= 40
