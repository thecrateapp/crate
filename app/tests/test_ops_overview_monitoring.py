from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from crate.observability.alert_state import STATE_KEY, publish_alert_state
from crate.observability.prometheus_adapter import PrometheusUnavailableError
from crate.ops_overview.checks import monitoring
from crate.ops_overview.signals import Signals

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)


def state(age=30, **kw):
    base = {
        "available": True,
        "rules_loaded": 2,
        "firing": [],
        "updated_at": NOW - timedelta(seconds=age),
    }
    base.update(kw)
    return base


def firing(name="CrateAppCollectorMissing", service="crate-api", **kw):
    return {
        "name": name,
        "service": service,
        "severity": "critical",
        "summary": f"{service} is not a Prometheus target",
        "description": "Recreate it with the overlay.",
        **kw,
    }


def test_no_published_state_hides_the_check_on_installs_without_monitoring():
    result = monitoring.check(Signals(), NOW)
    assert result.hidden is True
    assert result.problems == ()


def test_stale_state_is_no_signal_at_three_times_the_cadence():
    assert monitoring.check(Signals(prometheus_alerts=state(age=179)), NOW).figure
    result = monitoring.check(Signals(prometheus_alerts=state(age=181)), NOW)
    assert result.no_signal_reason == "Monitoring state is stale"
    assert result.figure is None and result.problems == ()


def test_unreachable_prometheus_is_no_signal_not_all_clear():
    result = monitoring.check(
        Signals(prometheus_alerts=state(available=False, firing=[firing()])), NOW
    )
    assert result.no_signal_reason == "Prometheus is not answering"
    assert result.problems == ()


def test_no_loaded_rules_is_no_signal_not_all_clear():
    result = monitoring.check(Signals(prometheus_alerts=state(rules_loaded=0)), NOW)
    assert result.no_signal_reason == "No alert rules loaded"
    assert result.figure is None


def test_nothing_firing_is_ok():
    result = monitoring.check(Signals(prometheus_alerts=state()), NOW)
    assert (result.id, result.href) == ("monitoring", "/stack")
    assert result.figure == "No alerts firing"
    assert result.problems == () and result.no_signal_reason is None


def test_each_firing_alert_becomes_a_problem_keyed_by_alert_and_service():
    result = monitoring.check(
        Signals(
            prometheus_alerts=state(
                firing=[
                    firing(),
                    firing("CrateAppCollectorDown", "crate-worker"),
                    firing("OtherAlert", "", severity="warning"),
                ]
            )
        ),
        NOW,
    )
    assert result.figure == "3 firing"
    assert [(p.key, p.severity, p.subsystem, p.href) for p in result.problems] == [
        (
            "monitoring:CrateAppCollectorMissing:crate-api",
            "critical",
            "monitoring",
            "/stack",
        ),
        (
            "monitoring:CrateAppCollectorDown:crate-worker",
            "critical",
            "monitoring",
            "/stack",
        ),
        ("monitoring:OtherAlert", "warning", "monitoring", "/stack"),
    ]
    assert result.problems[0].title == "crate-api is not a Prometheus target"
    assert result.problems[0].detail == "Recreate it with the overlay."


@pytest.mark.parametrize("severity", ["", "info", None])
def test_only_critical_alerts_are_critical(severity):
    result = monitoring.check(
        Signals(prometheus_alerts=state(firing=[firing(severity=severity)])), NOW
    )
    assert result.problems[0].severity == "warning"


def test_long_alert_text_is_cut_and_a_missing_summary_falls_back_to_the_name():
    result = monitoring.check(
        Signals(
            prometheus_alerts=state(
                firing=[
                    firing(summary="s" * 500, description="d" * 900),
                    firing("B", summary=""),
                ]
            )
        ),
        NOW,
    )
    assert len(result.problems[0].title) == monitoring._TITLE_MAX
    assert len(result.problems[0].detail) == monitoring._DETAIL_MAX
    assert result.problems[1].title == "B"


def test_publish_stores_the_alert_state_as_available():
    written = []
    ok = publish_alert_state(
        lambda: {"rules_loaded": 2, "firing": [firing()]},
        write=lambda key, payload: written.append((key, payload)),
    )
    assert ok is True
    assert written == [
        (STATE_KEY, {"available": True, "rules_loaded": 2, "firing": [firing()]})
    ]


def test_publish_overwrites_the_last_state_when_prometheus_does_not_answer():
    written = []

    def fetch():
        raise PrometheusUnavailableError("refused")

    ok = publish_alert_state(
        fetch, write=lambda key, payload: written.append((key, payload))
    )
    assert ok is False
    assert written == [(STATE_KEY, {"available": False})]
