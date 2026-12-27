from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from importlib import import_module
from types import SimpleNamespace

import pytest

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def _runtime_states():
    return {
        "health": {"availability": "available", "breaches": [], "updated_at": NOW},
        "worker_live": {
            "running_count": 1,
            "pending_count": 2,
            "queue_breakdown": {},
            "updated_at": NOW,
        },
        "analysis_status": {
            "total": 10,
            "analysis_done": 10,
            "analysis_pending": 0,
            "analysis_failed": 0,
            "bliss_failed": 0,
            "updated_at": NOW,
        },
        "backup_alerts": {"open": [], "updated_at": NOW},
        "imports_pending": {"count": 4, "updated_at": NOW},
    }


@pytest.fixture
def sources(monkeypatch):
    """Healthy fakes for every collector source; playback reports 2 failed variants."""
    from crate.ops_overview import collect

    calls = {"playback": 0, "plays": []}
    states = _runtime_states()

    def playback(*, limit=20):
        calls["playback"] += 1
        assert limit == 1
        return {"stats": {"failed": 2, "pending_stale": 0, "coverage_percent": 90.0}}

    def plays(start, end):
        calls["plays"].append((start, end))
        return 7

    fakes = {
        "get_ops_runtime_state": lambda key, **_kw: (
            dict(states[key]) if key in states else None
        ),
        "get_issue_counts": lambda: {"missing_cover": 3},
        "build_eventing_payload": lambda: {
            "domain_events": {"redis_connected": True, "dead_letter": 0, "lag": 5},
            "outbox": {"dead_letter": 0, "oldest_pending_seconds": 0},
        },
        "get_cached_stack_surface": lambda **_kw: {
            "stack": {"available": True, "total": 1, "running": 1, "containers": []},
            "inventory": {
                "availability": "available",
                "services": [{"service": "crate-api", "runtime_state": "running"}],
            },
        },
        "collect_storage_health": lambda: {
            "music": {"percent": 40.0, "days_until_full": None}
        },
        "count_failed_tasks_since": lambda since: 0,
        "inbox_summary": lambda **_kw: {
            "configured": True,
            "sync": {"status": "ok", "last_success_at": NOW.isoformat()},
            "open": 0,
            "critical_open": 0,
            "untriaged": 0,
            "new_24h": 0,
            "regressed_24h": 0,
        },
        "federation_health_snapshot": lambda: {"state": "unconfigured_singleton"},
        "get_key_material_health": lambda: {"status": "unconfigured", "reason": "x"},
        "oldest_pending_import_at": lambda: NOW - timedelta(days=1),
        "get_playback_delivery_snapshot": playback,
        "count_recent_active_users": lambda window_minutes=5: 3,
        "count_recent_streams": lambda window_minutes=3: 2,
        "count_play_events_between": plays,
        "count_imported_since": lambda since: 9,
    }
    for name, fake in fakes.items():
        monkeypatch.setattr(collect, name, fake)
    return SimpleNamespace(collect=collect, calls=calls, states=states)


def _outbox_events(event_type):
    from sqlalchemy import text

    from crate.db.tx import read_scope

    with read_scope() as session:
        rows = session.execute(
            text(
                "SELECT event_type, scope, subject_key, payload_json "
                "FROM domain_event_outbox WHERE event_type = :t"
            ),
            {"t": event_type},
        ).mappings()
        return [dict(row) for row in rows]


def _subsystem(payload, sid):
    return next(s for s in payload["subsystems"] if s["id"] == sid)


def test_run_overview_evaluation_persists_state_event_and_prunes_expired_silence(
    pg_db, sources
):
    from crate.db.ops_runtime import get_ops_runtime_state
    from crate.db.repositories.ops_problem_silences import (
        list_problem_silences,
        upsert_problem_silence,
    )
    from crate.ops_overview.service import run_overview_evaluation

    upsert_problem_silence(
        "playback:failed",
        silenced_severity="warning",
        until=NOW - timedelta(minutes=1),
        created_by=None,
    )

    payload = run_overview_evaluation(NOW, include_slow=True)

    assert payload["evaluated_at"] == NOW.isoformat()
    assert payload["verdict"] == "warning"
    assert [p["key"] for p in payload["problems"]] == ["playback:failed"]
    assert payload["problems"][0]["silenced"] is None
    stored = get_ops_runtime_state("system_overview")
    assert stored["verdict"] == "warning"
    assert stored["evaluated_at"] == NOW.isoformat()
    assert stored["history"]["events_lag"] == [5]
    assert isinstance(stored["history"]["services_down"], list)
    assert stored["history"]["last_event_at"] == NOW.isoformat()
    assert len(stored["history"]["content_hash"]) == 64

    events = _outbox_events("ops.overview.evaluated")
    assert len(events) == 1
    assert events[0]["scope"] == "ops"
    assert events[0]["subject_key"] == "dashboard"
    assert events[0]["payload_json"] == {"verdict": "warning"}
    assert list_problem_silences() == []


def test_non_slow_run_reuses_previous_playback_result_and_pulse(pg_db, sources):
    from crate.ops_overview.service import run_overview_evaluation

    first = run_overview_evaluation(NOW, include_slow=True)
    later = NOW + timedelta(seconds=60)
    second = run_overview_evaluation(later, include_slow=False)

    assert sources.calls["playback"] == 1
    assert _subsystem(second, "playback") == _subsystem(first, "playback")
    assert _subsystem(second, "library") == _subsystem(first, "library")
    problem = next(p for p in second["problems"] if p["key"] == "playback:failed")
    assert problem["since"] == NOW.isoformat()
    assert second["pulse"] == first["pulse"]
    assert second["evaluated_at"] == later.isoformat()
    assert second["history"]["events_lag"] == [5, 5]


def test_non_slow_run_without_previous_payload_runs_slow_checks(monkeypatch, sources):
    from crate.ops_overview import service

    monkeypatch.setattr(service, "get_ops_runtime_state", lambda key: None)
    monkeypatch.setattr(service, "list_problem_silences", lambda: [])
    monkeypatch.setattr(service, "save_overview", lambda payload, **kw: None)

    payload = service.run_overview_evaluation(NOW, include_slow=False)

    assert sources.calls["playback"] == 1
    assert _subsystem(payload, "playback")["state"] == "warning"
    assert payload["pulse"]["listeners_now"] == 3


def test_unchanged_overview_within_heartbeat_emits_no_event(pg_db, sources):
    from crate.db.ops_runtime import get_ops_runtime_state
    from crate.ops_overview.service import run_overview_evaluation

    run_overview_evaluation(NOW, include_slow=True)
    later = NOW + timedelta(seconds=109)
    run_overview_evaluation(later, include_slow=False)

    assert len(_outbox_events("ops.overview.evaluated")) == 1
    stored = get_ops_runtime_state("system_overview")
    # The state is still written every evaluation.
    assert stored["evaluated_at"] == later.isoformat()
    assert stored["history"]["last_event_at"] == NOW.isoformat()


def test_changed_overview_emits_an_event(pg_db, sources, monkeypatch):
    from crate.ops_overview.service import run_overview_evaluation

    run_overview_evaluation(NOW, include_slow=True)
    monkeypatch.setattr(
        sources.collect,
        "inbox_summary",
        lambda **_kw: {
            "configured": True,
            "sync": {"status": "ok", "last_success_at": NOW.isoformat()},
            "open": 1,
            "critical_open": 1,
            "untriaged": 0,
            "new_24h": 0,
            "regressed_24h": 0,
        },
    )
    run_overview_evaluation(NOW + timedelta(seconds=60), include_slow=False)

    events = _outbox_events("ops.overview.evaluated")
    assert [e["payload_json"]["verdict"] for e in events] == ["warning", "critical"]


def test_unchanged_overview_emits_a_heartbeat_event_after_110_s(pg_db, sources):
    from crate.db.ops_runtime import get_ops_runtime_state
    from crate.ops_overview.service import run_overview_evaluation

    run_overview_evaluation(NOW, include_slow=True)
    run_overview_evaluation(NOW + timedelta(seconds=60), include_slow=False)
    assert len(_outbox_events("ops.overview.evaluated")) == 1

    beat = NOW + timedelta(seconds=110)
    run_overview_evaluation(beat, include_slow=False)

    assert len(_outbox_events("ops.overview.evaluated")) == 2
    stored = get_ops_runtime_state("system_overview")
    assert stored["history"]["last_event_at"] == beat.isoformat()


def test_overview_content_hash_ignores_evaluation_time_and_history():
    from crate.ops_overview.service import overview_content_hash

    base = {
        "evaluated_at": "a",
        "verdict": "ok",
        "scope": {"checked": 1, "no_signal": 0},
        "subsystems": [],
        "problems": [],
        "pulse": None,
        "history": {"events_lag": [1]},
    }
    same = {**base, "evaluated_at": "b", "history": {"events_lag": [2]}}
    changed = {**base, "verdict": "warning"}

    assert overview_content_hash(base) == overview_content_hash(same)
    assert overview_content_hash(base) != overview_content_hash(changed)


def test_failing_source_leaves_its_subsystem_without_signal(monkeypatch, sources):
    from crate.ops_overview import service

    saved = []

    def broken(**_kw):
        raise RuntimeError("inbox down")

    monkeypatch.setattr(sources.collect, "inbox_summary", broken)
    monkeypatch.setattr(service, "get_ops_runtime_state", lambda key: None)
    monkeypatch.setattr(service, "list_problem_silences", lambda: [])
    monkeypatch.setattr(
        service,
        "save_overview",
        lambda payload, *, delete_silence_keys, emit_event: saved.append(
            (payload, delete_silence_keys, emit_event)
        ),
    )

    payload = service.run_overview_evaluation(NOW, include_slow=True)

    assert _subsystem(payload, "errors")["state"] == "no_signal"
    assert _subsystem(payload, "services")["state"] == "ok"
    assert _subsystem(payload, "workers")["state"] == "ok"
    assert _subsystem(payload, "playback")["state"] == "warning"
    assert payload["scope"]["no_signal"] == 1
    assert saved and saved[0][0] is payload
    assert saved[0][2] is True


def test_unavailable_docker_surface_is_no_signal(monkeypatch, sources):
    from crate.ops_overview import collect

    monkeypatch.setattr(
        collect,
        "get_cached_stack_surface",
        lambda **_kw: {
            "stack": {"available": False, "total": 0, "running": 0, "containers": []},
            "inventory": {"availability": "unavailable", "services": []},
        },
    )
    signals = collect.collect_signals(NOW, include_slow=False, previous=None)
    assert signals.stack is None
    assert signals.playback is None
    assert signals.imports_pending == 4
    assert signals.failed_tasks_1h == 0


@pytest.mark.parametrize(("stale", "served"), [(True, False), (False, True)])
def test_stale_docker_surface_is_no_signal(monkeypatch, sources, stale, served):
    from crate.ops_overview import collect
    from crate.ops_overview.checks import services

    surface = {
        "stack": {"available": True, "total": 1, "running": 1, "containers": []},
        "inventory": {
            "availability": "available",
            "services": [{"service": "crate-api", "runtime_state": "running"}],
        },
        "snapshot": {"scope": "ops:stack", "stale": stale},
    }
    monkeypatch.setattr(collect, "get_cached_stack_surface", lambda **_kw: surface)

    signals = collect.collect_signals(NOW, include_slow=False, previous=None)

    assert (signals.stack is surface) is served
    result = services.check(signals, NOW)
    assert (result.no_signal_reason is not None) is stale


def test_events_lag_history_keeps_four_previous_entries_plus_current(sources):
    previous = {"history": {"events_lag": [1, 2, 3, 4, 5]}}
    signals = sources.collect.collect_signals(
        NOW, include_slow=False, previous=previous
    )
    assert signals.events_lag_history == (2, 3, 4, 5, 5)


def test_services_down_before_comes_from_previous_history(sources):
    previous = {"history": {"services_down": ["slskd", "crate-api"]}}
    signals = sources.collect.collect_signals(
        NOW, include_slow=False, previous=previous
    )
    assert signals.services_down_before == frozenset({"slskd", "crate-api"})
    assert (
        sources.collect.collect_signals(
            NOW, include_slow=False, previous=None
        ).services_down_before
        == frozenset()
    )


def test_reapply_silences_marks_problem_silenced_and_changes_verdict(pg_db, sources):
    from crate.db.ops_runtime import get_ops_runtime_state
    from crate.db.repositories.ops_problem_silences import upsert_problem_silence
    from crate.ops_overview.service import reapply_silences, run_overview_evaluation

    assert reapply_silences(NOW) is None

    run_overview_evaluation(NOW, include_slow=True)
    upsert_problem_silence(
        "playback:failed",
        silenced_severity="warning",
        until=NOW + timedelta(hours=24),
        created_by=None,
    )

    payload = reapply_silences(NOW + timedelta(seconds=5))

    assert payload["verdict"] == "ok"
    problem = payload["problems"][0]
    assert problem["key"] == "playback:failed"
    assert problem["silenced"] == {
        "until": (NOW + timedelta(hours=24)).isoformat(),
        "by": None,
    }
    assert _subsystem(payload, "playback")["silenced"] is True
    assert payload["evaluated_at"] == NOW.isoformat()
    stored = get_ops_runtime_state("system_overview")
    assert stored["verdict"] == "ok"
    assert len(_outbox_events("ops.overview.evaluated")) == 2


def test_pulse_plays_typical_is_rounded_mean_of_same_weekday_windows(
    monkeypatch, sources
):
    from crate.ops_overview import collect

    counts = {1: 10, 2: 11, 3: 0, 4: 12}

    def plays(start, end):
        if end == NOW:
            assert start == NOW - timedelta(hours=24)
            return 30
        k = (NOW - end).days // 7
        assert end == NOW - timedelta(days=7 * k)
        assert start == end - timedelta(hours=24)
        return counts[k]

    monkeypatch.setattr(collect, "count_play_events_between", plays)
    pulse = collect.collect_pulse(NOW)
    assert pulse == {
        "listeners_now": 3,
        "streams_now": 2,
        "plays_24h": 30,
        "plays_typical": 8,
        "imports_24h": 9,
        "evaluated_at": NOW.isoformat(),
    }


def test_pulse_plays_typical_is_none_when_all_windows_are_empty(monkeypatch, sources):
    from crate.ops_overview import collect

    monkeypatch.setattr(
        collect,
        "count_play_events_between",
        lambda start, end: 5 if end == NOW else 0,
    )
    pulse = collect.collect_pulse(NOW)
    assert pulse["plays_24h"] == 5
    assert pulse["plays_typical"] is None


# worker service loop


class _TickEvent:
    def __init__(self, ticks, clock):
        self.ticks = ticks
        self.clock = clock
        self.index = 0

    def is_set(self):
        return self.index >= len(self.ticks)

    def wait(self, timeout):
        self.index += 1
        if not self.is_set():
            self.clock["now"] = self.ticks[self.index]


@pytest.fixture
def service_loop(monkeypatch):
    from crate import metrics, worker

    clock = {"now": 0.0}
    runtime_writes = []

    class Watcher:
        def __init__(self, *_args):
            pass

        def start(self):
            pass

    dependencies = [
        ("crate.library_sync", "LibrarySync", lambda config: SimpleNamespace()),
        ("crate.library_watcher", "LibraryWatcher", Watcher),
        ("crate.jam_auto_dj", "run_auto_dj_once", lambda: None),
        ("crate.scheduler", "check_and_create_scheduled_tasks", lambda: None),
        (
            "crate.importer",
            "ImportQueue",
            lambda config: SimpleNamespace(refresh_pending_state=lambda: []),
        ),
        ("crate.config", "load_config", lambda: {}),
        (
            "crate.db.import_queue_mutations",
            "release_orphaned_import_claims",
            lambda: None,
        ),
        (
            "crate.db.ops_runtime",
            "set_ops_runtime_state",
            lambda key, payload, **kw: runtime_writes.append((key, payload)),
        ),
        ("crate.resource_governor", "build_governor_surface", lambda: {}),
        (
            "crate.alerting",
            "evaluate_health",
            lambda: SimpleNamespace(snapshot=lambda: {}),
        ),
        (
            "crate.media_worker_progress",
            "bridge_media_worker_task_events",
            lambda **kwargs: None,
        ),
        ("crate.db.jobs.analysis", "backfill_pipeline_read_models", lambda **kw: {}),
        ("crate.metrics", "flush_to_postgres", lambda: None),
        ("crate.metrics", "prune_history", lambda limit=1000: 0),
    ]
    for module_name, name, replacement in dependencies:
        monkeypatch.setattr(
            import_module(module_name), name, replacement, raising=False
        )
    monkeypatch.setattr(worker, "cleanup_zombie_tasks", lambda **kwargs: None)
    monkeypatch.setattr(worker, "redispatch_stale_pending_tasks", lambda **kwargs: None)
    monkeypatch.setattr(worker, "set_cache", lambda *args, **kwargs: None)
    monkeypatch.setattr(worker, "_refresh_analysis_runtime_state", lambda: None)
    monkeypatch.setattr(worker, "_run_periodic_cleanup", lambda config: None)
    monkeypatch.setattr(worker, "_recover_stale_work", lambda: None)
    monkeypatch.setattr(worker, "_wake_smart_mix_backfill", lambda: None)
    monkeypatch.setattr(
        worker,
        "get_task_activity_snapshot",
        lambda **kwargs: {
            "running_tasks": [],
            "pending_tasks": [],
            "recent_tasks": [],
            "running_count": 0,
            "pending_count": 0,
        },
    )

    class ImmediateThread:
        def __init__(self, *, target, args=(), kwargs=None, daemon=None, name=None):
            self.target = target

        def start(self):
            self.target()

        def is_alive(self):
            return False

    monkeypatch.setattr(worker.threading, "Thread", ImmediateThread)
    monkeypatch.setattr(metrics, "record", lambda *args, **kwargs: None)
    monkeypatch.setattr(time, "time", lambda: clock["now"])
    return SimpleNamespace(worker=worker, clock=clock, runtime_writes=runtime_writes)


def _run_loop(loop, ticks):
    loop.clock["now"] = ticks[0]
    loop.worker._run_service_loop({}, _TickEvent(ticks, loop.clock))


def test_worker_live_payload_no_longer_carries_hard_coded_systems(
    service_loop, monkeypatch
):
    from crate.ops_overview import service

    monkeypatch.setattr(service, "run_overview_evaluation", lambda now, **kw: {})
    _run_loop(service_loop, [1000.0])

    worker_live = [p for key, p in service_loop.runtime_writes if key == "worker_live"]
    assert worker_live
    assert "systems" not in worker_live[0]


def test_service_loop_evaluates_overview_every_minute_and_slow_checks_every_five(
    service_loop, monkeypatch
):
    from crate.ops_overview import service

    runs = []

    def record(now, *, include_slow):
        runs.append((now, include_slow))
        return {}

    monkeypatch.setattr(service, "run_overview_evaluation", record)
    _run_loop(service_loop, [1000.0, 1030.0, 1061.0, 1122.0, 1301.0])

    assert [slow for _now, slow in runs] == [True, False, False, True]
    assert all(
        now.tzinfo is not None and now.utcoffset() == timedelta(0) for now, _ in runs
    )


def test_service_loop_survives_overview_failure_and_retries_slow_checks(
    service_loop, monkeypatch, caplog
):
    from crate.ops_overview import service

    runs = []

    def flaky(now, *, include_slow):
        runs.append(include_slow)
        if len(runs) == 1:
            raise RuntimeError("overview broke")
        return {}

    monkeypatch.setattr(service, "run_overview_evaluation", flaky)
    with caplog.at_level("WARNING", logger="crate.worker"):
        _run_loop(service_loop, [1000.0, 1061.0, 1122.0])

    assert runs == [True, True, False]
    assert any(
        "overview" in record.getMessage().lower() and record.exc_info
        for record in caplog.records
    )


def test_worker_live_reader_drops_legacy_hard_coded_systems(monkeypatch):
    from crate.db import ops_runtime_views

    monkeypatch.setattr(
        ops_runtime_views,
        "get_ops_runtime_state",
        lambda key, **_kw: {
            "engine": "dramatiq",
            "running_tasks": [],
            "pending_tasks": [],
            "worker_slots": {"max": 4, "active": 0},
            "systems": {"postgres": True, "watcher": True},
        },
    )
    state = ops_runtime_views.get_worker_live_state()
    assert state is not None
    assert "systems" not in state


def _evaluate_without_db(monkeypatch):
    from crate.ops_overview import service

    monkeypatch.setattr(service, "get_ops_runtime_state", lambda key: None)
    monkeypatch.setattr(service, "list_problem_silences", lambda: [])
    monkeypatch.setattr(service, "save_overview", lambda payload, **kw: None)
    return service.run_overview_evaluation(NOW, include_slow=True)


def test_monitoring_is_hidden_until_the_projector_publishes_alert_state(
    monkeypatch, sources
):
    payload = _evaluate_without_db(monkeypatch)

    assert not [s for s in payload["subsystems"] if s["id"] == "monitoring"]


def test_a_firing_prometheus_alert_reaches_the_overview_as_a_critical_problem(
    monkeypatch, sources
):
    sources.states["prometheus_alerts"] = {
        "available": True,
        "rules_loaded": 2,
        "firing": [
            {
                "name": "CrateAppCollectorMissing",
                "service": "crate-api",
                "severity": "critical",
                "summary": "crate-api is not a Prometheus target",
                "description": "Recreate it with the app-metrics overlay.",
            }
        ],
        "updated_at": NOW,
    }

    payload = _evaluate_without_db(monkeypatch)

    assert payload["verdict"] == "critical"
    assert _subsystem(payload, "monitoring")["state"] == "critical"
    problem = next(p for p in payload["problems"] if p["subsystem"] == "monitoring")
    assert problem["key"] == "monitoring:CrateAppCollectorMissing:crate-api"
    assert problem["href"] == "/stack"
