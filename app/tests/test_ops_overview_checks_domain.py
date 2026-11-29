from __future__ import annotations

from datetime import datetime, timedelta, timezone

from crate.ops_overview.checks import (
    acquisition,
    backups,
    errors,
    federation,
    library,
    playback,
)
from crate.ops_overview.signals import Signals

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def ago(**kw):
    return NOW - timedelta(**kw)


def keys(result):
    return [p.key for p in result.problems]


# errors
def summary(**kw):
    base = {
        "configured": True,
        "last_synced_at": None,
        "sync": {"status": "ok", "last_success_at": ago(seconds=60).isoformat()},
        "open": 5,
        "critical_open": 0,
        "untriaged": 0,
        "new_24h": 0,
        "regressed_24h": 0,
    }
    base.update(kw)
    return base


def test_errors_missing_and_unconfigured():
    r = errors.check(Signals(), NOW)
    assert r.no_signal_reason == "No data" and r.figure is None
    r = errors.check(Signals(error_summary=summary(configured=False)), NOW)
    assert r.no_signal_reason == "Error Inbox not configured" and r.figure is None


def synced(seconds):
    return {"status": "ok", "last_success_at": ago(seconds=seconds).isoformat()}


def test_errors_clean_inbox_with_a_recent_sync_is_ok():
    # Zero unresolved issues: no row is stamped, so last_synced_at stays empty.
    r = errors.check(
        Signals(error_summary=summary(open=0, last_synced_at=None, sync=synced(30))),
        NOW,
    )
    assert r.no_signal_reason is None
    assert r.problems == () and r.figure == "0 open · 0 critical"


def test_errors_sync_boundary_is_no_signal_past_900_s():
    fresh = errors.check(Signals(error_summary=summary(sync=synced(899))), NOW)
    assert fresh.no_signal_reason is None and fresh.figure == "5 open · 0 critical"
    stale = errors.check(
        Signals(error_summary=summary(sync=synced(901), critical_open=2)), NOW
    )
    assert stale.no_signal_reason == "stale input"
    assert stale.problems == () and stale.figure is None


def test_errors_without_a_successful_sync_is_no_signal():
    recent_rows = ago(seconds=10).isoformat()
    for sync in (None, {"status": "failed", "last_success_at": None}):
        r = errors.check(
            Signals(error_summary=summary(sync=sync, last_synced_at=recent_rows)), NOW
        )
        assert r.no_signal_reason == "stale input"


def test_errors_ok_figure():
    r = errors.check(Signals(error_summary=summary(open=7)), NOW)
    assert r.problems == () and r.figure == "7 open · 0 critical"
    assert (r.id, r.href) == ("errors", "/errors")


def test_errors_critical_and_untriaged():
    r = errors.check(
        Signals(
            error_summary=summary(
                critical_open=2, untriaged=3, new_24h=4, regressed_24h=1
            )
        ),
        NOW,
    )
    assert keys(r) == ["errors:critical", "errors:untriaged"]
    assert r.problems[0].severity == "critical"
    assert r.problems[0].title == "2 critical errors open"
    assert r.problems[0].detail == "Open the Error Inbox to triage."
    assert r.problems[1].severity == "warning"
    assert r.problems[1].title == "4 new and 1 regressed errors in 24 h"
    assert r.problems[1].detail == "Not triaged yet."


def test_errors_untriaged_needs_recent_activity():
    r = errors.check(Signals(error_summary=summary(untriaged=3)), NOW)
    assert r.problems == ()


# backups
def entry(key, level, title="T", text="X"):
    return {"key": key, "level": level, "title": title, "text": text}


def alerts(*open_, age=30):
    return {
        "updated_at": ago(seconds=age),
        "open": list(open_),
        "open_count": len(open_),
    }


def test_backups_missing_and_stale():
    assert backups.check(Signals(), NOW).no_signal_reason == "No data"
    r = backups.check(Signals(backup_alerts=alerts(age=901)), NOW)
    assert r.no_signal_reason and r.figure is None
    assert (
        backups.check(Signals(backup_alerts=alerts(age=899)), NOW).no_signal_reason
        is None
    )


def test_backups_ok():
    r = backups.check(Signals(backup_alerts=alerts()), NOW)
    assert r.problems == () and r.figure == "No open alerts"
    assert (r.id, r.href) == ("backups", "/backups")


def test_backups_level_mapping():
    r = backups.check(
        Signals(
            backup_alerts=alerts(
                entry("destination_failing:local", "danger", "Dest failing", "boom"),
                entry("copy_late:12", "warning", "Copy late", "slow"),
            )
        ),
        NOW,
    )
    assert keys(r) == ["backups:destination_failing:local", "backups:copy_late:12"]
    assert [p.severity for p in r.problems] == ["critical", "warning"]
    assert (r.problems[1].title, r.problems[1].detail) == ("Copy late", "slow")
    assert r.figure == "2 open alerts"


# playback
def test_playback_missing():
    assert playback.check(Signals(), NOW).no_signal_reason == "No data"
    assert playback.check(Signals(playback={}), NOW).no_signal_reason == "No data"


def test_playback_ok_and_problems():
    r = playback.check(
        Signals(
            playback={
                "stats": {"failed": 0, "pending_stale": 0, "coverage_percent": 97.5}
            }
        ),
        NOW,
    )
    assert r.problems == () and r.figure == "97.5 % ready"
    r = playback.check(
        Signals(
            playback={
                "stats": {"failed": 3, "pending_stale": 2, "coverage_percent": 90}
            }
        ),
        NOW,
    )
    assert keys(r) == ["playback:failed", "playback:stuck"]
    assert r.problems[0].title == "3 stream variants failed"
    assert r.problems[0].detail == "Those tracks fall back to direct streaming."
    assert r.problems[1].title == "2 prepares stuck"
    assert r.problems[1].detail == "Playback preparation is not progressing."
    assert r.figure == "90 % ready"
    assert (r.id, r.href) == ("playback", "/playback")


def test_playback_missing_numbers_do_not_render_none():
    r = playback.check(Signals(playback={"stats": {"failed": None}}), NOW)
    assert r.problems == () and r.figure is None


# library
def analysis(**kw):
    base = {
        "updated_at": ago(seconds=30),
        "total": 200,
        "analysis_done": 100,
        "analysis_pending": 0,
        "analysis_active": 0,
        "analysis_failed": 0,
        "bliss_failed": 0,
        "last_analyzed": {"updated_at": ago(minutes=5)},
    }
    base.update(kw)
    return base


def test_library_missing_and_stale():
    assert library.check(Signals(), NOW).no_signal_reason == "No data"
    r = library.check(
        Signals(analysis_status=analysis(updated_at=ago(seconds=361))), NOW
    )
    assert r.no_signal_reason and r.figure is None


def test_library_figure_floor_and_issues():
    r = library.check(
        Signals(
            analysis_status=analysis(total=3, analysis_done=2),
            issue_counts={"a": 2, "b": 3},
        ),
        NOW,
    )
    assert r.figure == "analysis 66 % · 5 open issues"
    assert (r.id, r.href) == ("library", "/analysis")


def test_library_figure_none_when_total_zero():
    r = library.check(Signals(analysis_status=analysis(total=0, analysis_done=0)), NOW)
    assert r.figure is None and r.no_signal_reason is None


def test_library_figure_without_issue_counts_omits_issues():
    r = library.check(Signals(analysis_status=analysis()), NOW)
    assert r.figure == "analysis 50 %"


def test_library_failures():
    r = library.check(
        Signals(analysis_status=analysis(analysis_failed=4, bliss_failed=2)), NOW
    )
    assert keys(r) == ["library:analysis_failed", "library:bliss_failed"]
    assert r.problems[0].title == "4 tracks failed analysis"
    assert r.problems[1].title == "2 tracks failed Bliss analysis"
    assert (
        r.problems[0].detail
        == r.problems[1].detail
        == "See Analysis for the affected tracks."
    )


def test_library_stall_boundary():
    def stalled(minutes):
        a = analysis(
            analysis_pending=9, last_analyzed={"updated_at": ago(minutes=minutes)}
        )
        return library.check(Signals(analysis_status=a), NOW)

    assert keys(stalled(59)) == []
    r = stalled(61)
    assert keys(r) == ["library:analysis_stalled"]
    assert r.problems[0].title == "Analysis backlog not moving"
    assert r.problems[0].detail == "9 tracks pending; last analyzed 1 h ago."


def test_library_not_stalled_when_active_or_no_backlog():
    old = {"updated_at": ago(hours=3)}
    a = analysis(analysis_pending=9, analysis_active=1, last_analyzed=old)
    assert library.check(Signals(analysis_status=a), NOW).problems == ()
    a = analysis(analysis_pending=0, last_analyzed=old)
    assert library.check(Signals(analysis_status=a), NOW).problems == ()
    a = analysis(analysis_pending=5, last_analyzed=None)
    assert library.check(Signals(analysis_status=a), NOW).problems == ()


# federation
def test_federation_missing():
    r = federation.check(Signals(), NOW)
    assert r.no_signal_reason == "No federation data" and not r.hidden


def test_federation_hidden_states():
    for state in ("unconfigured_singleton", "disabled", "healthy_singleton"):
        r = federation.check(
            Signals(
                federation={"state": state, "peer_count": 0},
                key_health={"status": "degraded", "reason": "x"},
            ),
            NOW,
        )
        assert r.hidden and r.problems == (), state


def test_federation_healthy():
    r = federation.check(
        Signals(
            federation={
                "state": "healthy",
                "peer_count": 3,
                "healthy_peer_count": 3,
                "unhealthy_peer_count": 0,
            }
        ),
        NOW,
    )
    assert not r.hidden and r.problems == () and r.figure == "3/3 healthy"
    assert (r.id, r.href) == ("federation", "/federation")


def test_federation_degraded_and_keys():
    r = federation.check(
        Signals(
            federation={
                "state": "degraded",
                "peer_count": 4,
                "healthy_peer_count": 3,
                "unhealthy_peer_count": 1,
            },
            key_health={"status": "degraded", "reason": "Key expires soon"},
        ),
        NOW,
    )
    assert keys(r) == ["federation:peers", "federation:keys"]
    assert r.problems[0].title == "1 of 4 peers unhealthy"
    assert r.problems[0].detail == "Federated catalog and streams may be incomplete."
    assert r.problems[1].title == "Federation keys degraded"
    assert r.problems[1].detail == "Key expires soon"
    assert r.figure == "3/4 healthy"


def test_federation_unavailable_and_missing_key_health():
    r = federation.check(
        Signals(
            federation={
                "state": "unavailable",
                "peer_count": 2,
                "healthy_peer_count": 0,
                "unhealthy_peer_count": 2,
            }
        ),
        NOW,
    )
    assert keys(r) == ["federation:peers"]


# acquisition
def test_acquisition_missing():
    r = acquisition.check(Signals(), NOW)
    assert r.no_signal_reason == "No import data" and r.figure is None


def test_acquisition_ok():
    r = acquisition.check(Signals(imports_pending=0), NOW)
    assert r.problems == () and r.figure == "0 pending"
    assert (r.id, r.href) == ("acquisition", "/imports")


def test_acquisition_stale_boundary():
    week = timedelta(days=7)
    just_under = acquisition.check(
        Signals(
            imports_pending=4,
            oldest_pending_import_at=NOW - week + timedelta(minutes=1),
        ),
        NOW,
    )
    assert just_under.problems == ()
    over = acquisition.check(
        Signals(
            imports_pending=4,
            oldest_pending_import_at=NOW - week - timedelta(minutes=1),
        ),
        NOW,
    )
    assert keys(over) == ["acquisition:stale_imports"]
    assert over.problems[0].title == "4 staged imports waiting, oldest 7 d"
    assert over.problems[0].detail == "Review them in Staged Imports."
    assert over.figure == "4 pending"
