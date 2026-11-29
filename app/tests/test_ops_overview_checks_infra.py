from __future__ import annotations

from datetime import datetime, timedelta, timezone

from crate.ops_overview.checks import api, events, services, storage, workers
from crate.ops_overview.model import format_age
from crate.ops_overview.signals import Signals

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def ago(**kw):
    return NOW - timedelta(**kw)


def keys(result):
    return [p.key for p in result.problems]


def svc(name, state="running", health=None):
    return {
        "service": name,
        "container_name": f"x-{name}-1",
        "runtime_state": state,
        "health": health,
    }


def stack(*entries):
    return {"inventory": {"services": list(entries)}}


def health(*breaches, availability="available", age=30):
    return {
        "availability": availability,
        "updated_at": ago(seconds=age),
        "breaches": list(breaches),
    }


def test_format_age():
    assert [format_age(s) for s in (5, 59, 60, 3599, 3600, 86399, 86400 * 4)] == [
        "5 s",
        "59 s",
        "1 min",
        "59 min",
        "1 h",
        "23 h",
        "4 d",
    ]


# services
def test_services_no_signal_without_stack():
    r = services.check(Signals(), NOW)
    assert r.no_signal_reason == "Docker unreachable" and r.problems == ()


def test_services_stopped_core_and_non_core():
    r = services.check(
        Signals(
            stack=stack(
                svc("crate-api", "exited"), svc("slskd", "exited"), svc("crate-ui")
            ),
            services_down_before=frozenset({"crate-api", "slskd"}),
        ),
        NOW,
    )
    by = {p.key: p for p in r.problems}
    assert by["services:stopped:crate-api"].severity == "critical"
    assert by["services:stopped:crate-api"].detail == "Features that depend on it fail."
    assert by["services:stopped:slskd"].severity == "warning"
    assert by["services:stopped:slskd"].detail == "Its feature is unavailable."
    assert by["services:stopped:slskd"].title == "slskd is not running"
    assert r.figure == "1/3 running"


def test_services_first_stop_waits_for_a_second_evaluation():
    # A container recreated by a deploy is briefly not running; one sighting is not a problem.
    r = services.check(
        Signals(
            stack=stack(
                svc("crate-api", "exited"), svc("slskd", "exited"), svc("crate-ui")
            )
        ),
        NOW,
    )
    assert r.problems == ()
    assert r.figure == "1/3 running"


def test_services_stop_reported_only_for_services_down_twice():
    r = services.check(
        Signals(
            stack=stack(svc("crate-api", "exited"), svc("slskd", "exited")),
            services_down_before=frozenset({"slskd", "crate-worker"}),
        ),
        NOW,
    )
    assert keys(r) == ["services:stopped:slskd"]


def test_down_services_lists_names_not_running():
    signals = Signals(
        stack=stack(
            svc("slskd", "exited"), svc("crate-ui"), svc("crate-api", "restarting")
        )
    )
    assert services.down_services(signals) == ["crate-api", "slskd"]
    assert services.down_services(Signals()) == []


def test_services_unhealthy():
    r = services.check(Signals(stack=stack(svc("crate-api", health="unhealthy"))), NOW)
    assert keys(r) == ["services:unhealthy:crate-api"]
    assert r.problems[0].severity == "warning"
    assert r.problems[0].title == "crate-api reports unhealthy"


def test_absent_profile_services_are_not_reported():
    r = services.check(Signals(stack=stack(svc("crate-api"), svc("crate-worker"))), NOW)
    assert r.problems == ()


# workers
def live(updated=None, **extra):
    return {
        "updated_at": updated or ago(seconds=5),
        "running_count": 2,
        "pending_count": 3,
        **extra,
    }


def test_worker_heartbeat_boundary():
    assert (
        workers.check(Signals(worker_live=live(ago(seconds=179))), NOW).problems == ()
    )
    r = workers.check(Signals(worker_live=live(ago(seconds=181))), NOW)
    assert keys(r) == ["workers:heartbeat"] and r.problems[0].severity == "critical"
    assert r.problems[0].title == "Worker has not reported for 3 min"


def test_worker_heartbeat_missing_and_iso_string():
    assert keys(workers.check(Signals(), NOW)) == ["workers:heartbeat"]
    assert (
        workers.check(
            Signals(worker_live=live(ago(seconds=5).isoformat())), NOW
        ).problems
        == ()
    )


def test_worker_queue_depth_breach():
    h = health(
        {
            "name": "Worker queue depth",
            "value": 85.0,
            "threshold": 50,
            "severity": "warning",
        }
    )
    r = workers.check(Signals(worker_live=live(), health=h), NOW)
    assert keys(r) == ["workers:queue_depth"]
    assert r.problems[0].title == "85 tasks waiting"
    assert r.problems[0].detail == "Above the threshold of 50."
    assert r.figure == "2 running · 3 waiting"


def test_worker_oldest_pending_boundary():
    def sig(minutes):
        return Signals(
            worker_live=live(
                queue_breakdown={
                    "oldest_pending": {"heavy": {"created_at": ago(minutes=minutes)}}
                }
            )
        )

    assert workers.check(sig(29), NOW).problems == ()
    r = workers.check(sig(31), NOW)
    assert keys(r) == ["workers:oldest_pending:heavy"]
    assert r.problems[0].title == "Oldest heavy task waiting for 31 min"


def test_worker_failed_boundary():
    assert (
        workers.check(Signals(worker_live=live(), failed_tasks_1h=10), NOW).problems
        == ()
    )
    r = workers.check(Signals(worker_live=live(), failed_tasks_1h=11), NOW)
    assert (
        keys(r) == ["workers:failed_1h"]
        and r.problems[0].title == "11 tasks failed in the last hour"
    )


# events
def ev(redis=True, dead=0, odead=0, oldest=0):
    return {
        "domain_events": {"redis_connected": redis, "dead_letter": dead},
        "outbox": {"dead_letter": odead, "oldest_pending_seconds": oldest},
    }


def test_events_no_signal():
    assert events.check(Signals(), NOW).no_signal_reason


def test_events_redis_disconnected():
    r = events.check(Signals(eventing=ev(redis=False)), NOW)
    assert keys(r) == ["events:redis"] and r.problems[0].severity == "critical"


def test_events_dead_letter_sum():
    r = events.check(Signals(eventing=ev(dead=2, odead=3)), NOW)
    assert keys(r) == ["events:dead_letter"]
    assert r.problems[0].title == "5 events in dead letter"
    assert r.figure == "5 dead letters"


def test_events_outbox_boundary():
    assert events.check(Signals(eventing=ev(oldest=300)), NOW).problems == ()
    r = events.check(Signals(eventing=ev(oldest=301)), NOW)
    assert (
        keys(r) == ["events:outbox_age"]
        and r.problems[0].title == "Outbox backlog of 5 min"
    )


def test_events_lag_growing():
    assert keys(
        events.check(Signals(eventing=ev(), events_lag_history=(1, 2, 3, 4, 5)), NOW)
    ) == ["events:lag_growing"]
    assert (
        events.check(
            Signals(eventing=ev(), events_lag_history=(1, 2, 2, 4, 5)), NOW
        ).problems
        == ()
    )
    assert (
        events.check(
            Signals(eventing=ev(), events_lag_history=(1, 2, 3, 4)), NOW
        ).problems
        == ()
    )


# api
def test_api_no_signal_cases():
    for h in (
        None,
        health(availability="unavailable"),
        health(availability="stale"),
        health(age=361),
    ):
        assert api.check(Signals(health=h), NOW).no_signal_reason


def test_api_breaches():
    h = health(
        {
            "name": "API error rate",
            "value": 7.5,
            "threshold": 5,
            "severity": "critical",
        },
        {
            "name": "API max latency",
            "value": 1200.0,
            "threshold": 1000,
            "severity": "warning",
        },
    )
    r = api.check(Signals(health=h), NOW)
    by = {p.key: p for p in r.problems}
    assert (
        by["api:error_rate"].severity == "critical"
        and by["api:error_rate"].title == "API error rate at 7.5 %"
    )
    assert by["api:latency"].title == "API max latency 1200 ms"
    assert by["api:latency"].detail == "Above the threshold of 1000 ms."
    assert r.figure == "2 breaches"
    assert api.check(Signals(health=health()), NOW).figure == "Within thresholds"


def test_partial_health_still_reports_breaches():
    h = health(
        {
            "name": "API error rate",
            "value": 9.0,
            "threshold": 5,
            "severity": "critical",
        },
        availability="partial",
    )
    r = api.check(Signals(health=h), NOW)
    assert r.problems and r.problems[0].severity == "critical"


# storage
def disks(**days):
    return {
        name: {"percent": p, "free_gb": f, "days_until_full": d}
        for name, (p, f, d) in {
            "music": (97.0, 12.0, None),
            "data": (50.0, 500.0, days.get("data")),
            "cache": (10.0, 90.0, None),
        }.items()
    }


def test_storage_no_signal_when_health_stale():
    assert storage.check(
        Signals(health=health(age=400), storage=disks()), NOW
    ).no_signal_reason


def test_storage_disk_breaches():
    h = health(
        {
            "name": "Music disk emergency",
            "value": 97.0,
            "threshold": 95,
            "severity": "critical",
        },
        {
            "name": "Data disk warning",
            "value": 50.0,
            "threshold": 45,
            "severity": "warning",
        },
    )
    r = storage.check(Signals(health=h, storage=disks()), NOW)
    by = {p.key: p for p in r.problems}
    assert by["storage:disk:music"].severity == "critical"
    assert by["storage:disk:music"].title == "Music disk at 97 %"
    assert by["storage:disk:music"].detail == "Free space: 12 GB."
    assert by["storage:disk:data"].severity == "warning"
    assert r.figure == "music 97 %"


def test_storage_filling_boundary():
    assert (
        storage.check(Signals(health=health(), storage=disks(data=14.0)), NOW).problems
        == ()
    )
    r = storage.check(Signals(health=health(), storage=disks(data=13.6)), NOW)
    assert keys(r) == ["storage:filling:data"]
    assert r.problems[0].title == "Data disk full in about 13 days"


def test_storage_filling_skipped_when_breached():
    h = health(
        {
            "name": "Data disk warning",
            "value": 50.0,
            "threshold": 45,
            "severity": "warning",
        }
    )
    assert keys(storage.check(Signals(health=h, storage=disks(data=3.0)), NOW)) == [
        "storage:disk:data"
    ]


# stale signals are never shown as current
def test_worker_figure_none_when_heartbeat_stale():
    r = workers.check(Signals(worker_live=live(ago(seconds=181))), NOW)
    assert r.figure is None and keys(r) == ["workers:heartbeat"]


def test_worker_queue_depth_ignored_when_health_not_usable():
    breach = {
        "name": "Worker queue depth",
        "value": 85.0,
        "threshold": 50,
        "severity": "warning",
    }
    for h in (
        health(breach, age=400),
        health(breach, availability="unavailable"),
        health(breach, availability="stale"),
    ):
        r = workers.check(Signals(worker_live=live(), health=h), NOW)
        assert r.problems == ()


def test_storage_none_is_no_signal():
    r = storage.check(Signals(health=health(), storage=None), NOW)
    assert r.no_signal_reason == "No storage data" and r.problems == ()


def _copy(result):
    return [text for p in result.problems for text in (p.title, p.detail)]


def test_missing_breach_numbers_never_render_none():
    h = health(
        {"name": "API error rate", "value": None, "threshold": None},
        {"name": "API max latency", "value": None, "threshold": None},
        {"name": "Worker queue depth", "value": None, "threshold": None},
        {"name": "Music disk critical", "value": None, "threshold": None},
    )
    api_result = api.check(Signals(health=h), NOW)
    worker_result = workers.check(Signals(worker_live=live(), health=h), NOW)
    storage_result = storage.check(
        Signals(health=h, storage={"music": {"percent": None, "free_gb": None}}), NOW
    )

    assert keys(api_result) == ["api:error_rate", "api:latency"]
    assert keys(worker_result) == ["workers:queue_depth"]
    assert keys(storage_result) == ["storage:disk:music"]
    copy = _copy(api_result) + _copy(worker_result) + _copy(storage_result)
    assert all("None" not in text for text in copy), copy
    assert _copy(api_result) == [
        "API error rate above its threshold",
        "Requests are failing.",
        "API max latency above its threshold",
        "Requests are slow.",
    ]
    assert _copy(worker_result) == [
        "Task queue above its threshold",
        "Tasks are waiting longer than usual.",
    ]
    assert _copy(storage_result) == ["Music disk space is low", "Free space is low."]


def test_storage_breach_percent_falls_back_to_the_breach_value():
    h = health({"name": "Music disk warning", "value": 88.0, "threshold": 85})
    r = storage.check(
        Signals(health=h, storage={"music": {"percent": None, "free_gb": 30.0}}), NOW
    )
    assert r.problems[0].title == "Music disk at 88 %"
