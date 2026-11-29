from datetime import datetime, timedelta, timezone

from crate.ops_overview.model import Problem, Silence
from crate.ops_overview.silences import apply_silences

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def _p(key="storage:disk:/music", severity="warning"):
    return Problem(key, "storage", severity, "t", "d", "/h")


def test_future_until_applies():
    s = Silence("storage:disk:/music", "warning", NOW + timedelta(hours=1), 7)
    out, delete = apply_silences([_p()], [s], NOW)
    assert out[0]["silenced"] == {
        "until": (NOW + timedelta(hours=1)).isoformat(),
        "by": 7,
    }
    assert out[0]["escalated"] is False
    assert delete == []


def test_past_until_does_not_apply_and_is_deleted():
    s = Silence("storage:disk:/music", "warning", NOW - timedelta(seconds=1), 7)
    out, delete = apply_silences([_p()], [s], NOW)
    assert out[0]["silenced"] is None
    assert delete == ["storage:disk:/music"]


def test_escalation_unsilences_and_keeps_row():
    s = Silence("storage:disk:/music", "warning", NOW + timedelta(hours=1), 7)
    out, delete = apply_silences([_p(severity="critical")], [s], NOW)
    assert out[0]["escalated"] is True
    assert out[0]["silenced"] is None
    assert delete == []


def test_until_change_deleted_when_problem_absent():
    s = Silence("gone:key", "warning", None, 1)
    out, delete = apply_silences([_p()], [s], NOW)
    assert delete == ["gone:key"]
    assert out[0]["silenced"] is None


def test_until_change_applies_when_present():
    s = Silence("storage:disk:/music", "warning", None, None)
    out, delete = apply_silences([_p()], [s], NOW)
    assert out[0]["silenced"] == {"until": None, "by": None}
    assert delete == []


def test_dict_shape():
    out, _ = apply_silences([_p()], [], NOW)
    assert set(out[0]) == {
        "key",
        "subsystem",
        "severity",
        "title",
        "detail",
        "href",
        "silenced",
        "escalated",
    }
