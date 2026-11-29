from datetime import datetime, timedelta, timezone

from crate.ops_overview.evaluate import evaluate
from crate.ops_overview.model import (
    Problem,
    Silence,
    SubsystemResult,
    is_stale,
    safe_check,
)

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def _p(key, sev, sub="s"):
    return Problem(key, sub, sev, "t", "d", "/h")


def _r(id, *problems, **kw):
    return SubsystemResult(id, id.title(), "/" + id, "fig", tuple(problems), **kw)


def _ev(results, previous=None, silences=(), pulse=None, history=None):
    return evaluate(
        results,
        previous=previous,
        silences=silences,
        pulse=pulse,
        now=NOW,
        history=history,
    )


def test_verdict_takes_worst():
    payload, _ = _ev(
        [_r("a", _p("a:1", "warning", "a")), _r("b", _p("b:1", "critical", "b"))]
    )
    assert payload["verdict"] == "critical"
    assert [p["key"] for p in payload["problems"]] == ["b:1", "a:1"]


def test_all_silenced_verdict_ok_state_real():
    sil = Silence("a:1", "warning", None, 3)
    payload, _ = _ev([_r("a", _p("a:1", "warning", "a"))], silences=[sil])
    assert payload["verdict"] == "ok"
    sub = payload["subsystems"][0]
    assert sub["state"] == "warning" and sub["silenced"] is True


def test_scope_counts():
    payload, _ = _ev([_r("a"), _r("b"), _r("c", no_signal_reason="no data")])
    assert payload["scope"] == {"checked": 2, "no_signal": 1}
    c = payload["subsystems"][2]
    assert c["state"] == "no_signal" and c["reason"] == "no data"
    assert payload["subsystems"][0]["reason"] is None
    assert set(c) == {"id", "label", "state", "silenced", "figure", "href", "reason"}


def test_hidden_excluded():
    payload, _ = _ev([_r("a"), _r("h", hidden=True, no_signal_reason="x")])
    assert [s["id"] for s in payload["subsystems"]] == ["a"]
    assert payload["scope"] == {"checked": 1, "no_signal": 0}


def test_ordering_critical_first_then_older_since():
    old = (NOW - timedelta(hours=2)).isoformat()
    older = (NOW - timedelta(hours=5)).isoformat()
    prev = {
        "problems": [{"key": "w:old", "since": old}, {"key": "w:older", "since": older}]
    }
    payload, _ = _ev(
        [
            _r(
                "w",
                _p("w:old", "warning", "w"),
                _p("w:older", "warning", "w"),
                _p("w:crit", "critical", "w"),
            )
        ],
        previous=prev,
    )
    assert [p["key"] for p in payload["problems"]] == ["w:crit", "w:older", "w:old"]


def test_since_restarts_when_a_problem_returns():
    since = (NOW - timedelta(hours=3)).isoformat()
    prev = {"problems": [{"key": "a:kept", "since": since}]}
    payload, _ = _ev(
        [_r("a", _p("a:kept", "warning", "a"), _p("a:new", "warning", "a"))],
        previous=prev,
    )
    by = {p["key"]: p for p in payload["problems"]}
    assert by["a:kept"]["since"] == since
    assert by["a:new"]["since"] == NOW.isoformat()
    # the problem disappears, then returns: previous no longer holds it
    payload2, _ = _ev(
        [_r("a", _p("a:kept", "warning", "a"))], previous={"problems": []}
    )
    assert payload2["problems"][0]["since"] == NOW.isoformat()


def test_top_level_shape_and_passthrough():
    payload, delete = _ev([_r("a")], pulse={"x": 1})
    assert set(payload) == {
        "evaluated_at",
        "verdict",
        "scope",
        "subsystems",
        "problems",
        "pulse",
        "history",
    }
    assert payload["evaluated_at"] == NOW.isoformat()
    assert payload["pulse"] == {"x": 1} and payload["history"] == {}
    assert delete == []


def test_delete_keys_returned():
    sil = Silence("gone", "warning", None, 1)
    _, delete = _ev([_r("a")], silences=[sil])
    assert delete == ["gone"]


def test_safe_check_error():
    def boom():
        raise RuntimeError("x")

    r = safe_check(boom, id="a", label="A", href="/a")
    assert r.no_signal_reason == "evaluation error" and r.id == "a"


def test_is_stale():
    assert is_stale(None, 60, NOW)
    assert not is_stale(NOW - timedelta(seconds=179), 60, NOW)
    assert is_stale(NOW - timedelta(seconds=181), 60, NOW)
    assert is_stale((NOW - timedelta(seconds=181)).isoformat(), 60, NOW)
    assert is_stale("garbage", 60, NOW)
