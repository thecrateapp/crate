"""check_new_releases works in bounded batches and never holds a worker for hours."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from crate.worker_handlers import RUN_AGAIN_AFTER_KEY
from crate.worker_handlers import acquisition
from crate.worker_handlers.acquisition import (
    NEW_RELEASE_MUSICBRAINZ_RETRY_SECONDS,
    _handle_check_new_releases,
)

MODULE = "crate.worker_handlers.acquisition"


class Library:
    """Artists as get_library_artists returns them, updated by the marks."""

    def __init__(self, names, *, checked_at=None):
        self.rows = {
            name: {
                "name": name,
                "mbid": f"mbid-{name}",
                "latest_release_date": "2026-01-01",
                "new_releases_checked_at": checked_at,
            }
            for name in names
        }
        self.marked: list[str] = []

    def list(self, per_page=10000):
        rows = [dict(row) for row in self.rows.values()]
        return rows, len(rows)

    def mark(self, name, checked_at=None):
        self.marked.append(name)
        self.rows[name]["new_releases_checked_at"] = checked_at


@pytest.fixture
def library(monkeypatch):
    lib = Library(["A", "B", "C"])
    cache: dict = {}
    monkeypatch.setattr(f"{MODULE}.is_cancelled", lambda _task_id: False)
    monkeypatch.setattr(f"{MODULE}.get_library_artists", lib.list)
    monkeypatch.setattr(f"{MODULE}.mark_artist_new_releases_checked", lib.mark)
    monkeypatch.setattr(f"{MODULE}.get_setting", lambda *_a, **_kw: "false")
    monkeypatch.setattr(f"{MODULE}.emit_progress", lambda *_a, **_kw: None)
    monkeypatch.setattr(f"{MODULE}.get_cache", lambda key: cache.get(key))
    monkeypatch.setattr(
        f"{MODULE}.set_cache",
        lambda key, value, ttl=None: cache.__setitem__(key, value),
    )
    monkeypatch.setattr(f"{MODULE}.delete_cache", lambda key: cache.pop(key, None))
    monkeypatch.setattr(f"{MODULE}.time.sleep", lambda _seconds: None)
    monkeypatch.setattr(f"{MODULE}._musicbrainz_unavailable", lambda: False)
    lib.cache = cache
    return lib


def _mb(calls, releases=None):
    def get_releases(mbid):
        calls.append(mbid)
        return list(releases or [])

    return get_releases


def test_small_library_finishes_in_one_batch(library):
    calls: list[str] = []
    with patch("crate.musicbrainz_ext.get_artist_releases", _mb(calls)):
        result = _handle_check_new_releases("task-1", {}, {})

    assert result == {"checked": 3, "skipped_recent": 0, "new_releases": 0}
    assert calls == ["mbid-A", "mbid-B", "mbid-C"]
    assert library.cache == {}


def test_batch_budget_gives_the_worker_back_and_resumes(library, monkeypatch):
    monkeypatch.setattr(acquisition, "NEW_RELEASE_BATCH_SECONDS", 0)
    calls: list[str] = []
    with patch("crate.musicbrainz_ext.get_artist_releases", _mb(calls)):
        first = _handle_check_new_releases("task-1", {}, {})
        assert RUN_AGAIN_AFTER_KEY in first
        assert first[RUN_AGAIN_AFTER_KEY] == acquisition.NEW_RELEASE_CONTINUE_SECONDS
        assert calls == ["mbid-A"]
        assert library.cache  # totals and start kept for the next batch

        second = _handle_check_new_releases("task-1", {}, {})
        assert RUN_AGAIN_AFTER_KEY in second
        final = _handle_check_new_releases("task-1", {}, {})

    # Every artist asked exactly once across the batches; totals accumulate.
    assert calls == ["mbid-A", "mbid-B", "mbid-C"]
    assert final == {"checked": 3, "skipped_recent": 0, "new_releases": 0}
    assert library.cache == {}


def test_forced_run_does_not_recheck_artists_of_earlier_batches(library, monkeypatch):
    long_ago = datetime.now(timezone.utc) - timedelta(minutes=5)
    for row in library.rows.values():
        row["new_releases_checked_at"] = long_ago
    monkeypatch.setattr(acquisition, "NEW_RELEASE_BATCH_SECONDS", 0)
    calls: list[str] = []
    with patch("crate.musicbrainz_ext.get_artist_releases", _mb(calls)):
        results = [
            _handle_check_new_releases("task-f", {"force": True}, {}) for _ in range(3)
        ]

    # force ignores the 12h TTL, yet the run still ends: each artist once.
    assert calls == ["mbid-A", "mbid-B", "mbid-C"]
    assert results[-1] == {"checked": 3, "skipped_recent": 0, "new_releases": 0}


def test_recently_checked_artists_are_skipped_without_force(library):
    recent = datetime.now(timezone.utc) - timedelta(hours=1)
    library.rows["B"]["new_releases_checked_at"] = recent
    calls: list[str] = []
    with patch("crate.musicbrainz_ext.get_artist_releases", _mb(calls)):
        result = _handle_check_new_releases("task-1", {}, {})

    assert calls == ["mbid-A", "mbid-C"]
    assert result == {"checked": 2, "skipped_recent": 1, "new_releases": 0}


def test_recent_artists_are_counted_once_across_batches(library, monkeypatch):
    recent = datetime.now(timezone.utc) - timedelta(hours=1)
    library.rows["A"]["new_releases_checked_at"] = recent
    monkeypatch.setattr(acquisition, "NEW_RELEASE_BATCH_SECONDS", 0)
    calls: list[str] = []
    results = []
    with patch("crate.musicbrainz_ext.get_artist_releases", _mb(calls)):
        while not results or RUN_AGAIN_AFTER_KEY in results[-1]:
            results.append(_handle_check_new_releases("task-1", {}, {}))

    # A is skipped by both batches but counted once.
    assert len(results) == 2
    assert calls == ["mbid-B", "mbid-C"]
    assert results[-1] == {"checked": 2, "skipped_recent": 1, "new_releases": 0}


def test_musicbrainz_cooldown_waits_without_marking_artists(library, monkeypatch):
    monkeypatch.setattr(f"{MODULE}._musicbrainz_unavailable", lambda: True)
    calls: list[str] = []
    with patch("crate.musicbrainz_ext.get_artist_releases", _mb(calls)):
        result = _handle_check_new_releases("task-1", {}, {})

    assert result[RUN_AGAIN_AFTER_KEY] == NEW_RELEASE_MUSICBRAINZ_RETRY_SECONDS
    assert calls == []
    assert library.marked == []


def test_empty_answer_during_cooldown_leaves_the_artist_unchecked(library, monkeypatch):
    """get_artist_releases swallows errors and answers []: when the cooldown
    started on that call, the artist is not marked and the run waits."""
    state = {"down": False}

    def get_releases(mbid):
        state["down"] = True
        return []

    monkeypatch.setattr(f"{MODULE}._musicbrainz_unavailable", lambda: state["down"])
    with patch("crate.musicbrainz_ext.get_artist_releases", get_releases):
        result = _handle_check_new_releases("task-1", {}, {})

    assert result[RUN_AGAIN_AFTER_KEY] == NEW_RELEASE_MUSICBRAINZ_RETRY_SECONDS
    assert library.marked == []


def test_failure_outside_a_cooldown_still_marks_the_artist(library):
    def get_releases(mbid):
        raise RuntimeError("boom")

    with (
        patch("crate.musicbrainz_ext.get_artist_releases", get_releases),
        patch(f"{MODULE}.update_artist_latest_release_date"),
    ):
        # get_artist_releases never raises in production; a failure inside the
        # artist check keeps the previous behaviour.
        result = _handle_check_new_releases("task-1", {}, {})

    # Not counted as checked, but marked so the next run does not retry at once.
    assert result == {"checked": 0, "skipped_recent": 0, "new_releases": 0}
    assert library.marked == ["A", "B", "C"]


def test_new_releases_keep_the_auto_download_path(library, monkeypatch):
    registered = []

    def register(task_id, name, release, today, known_date, auto_download):
        registered.append((name, release["title"], auto_download))
        return 1, False

    monkeypatch.setattr(f"{MODULE}._register_new_release", register)
    monkeypatch.setattr(f"{MODULE}.update_artist_latest_release_date", lambda *_a: None)
    monkeypatch.setattr(f"{MODULE}.get_setting", lambda *_a, **_kw: "true")
    release = {"title": "New", "first_release_date": "2026-12-01"}
    with patch("crate.musicbrainz_ext.get_artist_releases", lambda _mbid: [release]):
        result = _handle_check_new_releases("task-1", {}, {})

    # The auto-download setting reaches _register_new_release unchanged.
    assert registered == [("A", "New", True), ("B", "New", True), ("C", "New", True)]
    assert result == {"checked": 3, "skipped_recent": 0, "new_releases": 3}


def test_cancellation_ends_the_run_and_clears_its_state(library, monkeypatch):
    monkeypatch.setattr(f"{MODULE}.is_cancelled", lambda _task_id: True)
    library.cache["new_releases:run:task-1"] = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "checked": 2,
        "new_releases": 1,
    }
    with patch("crate.musicbrainz_ext.get_artist_releases", _mb([])):
        result = _handle_check_new_releases("task-1", {}, {})

    assert result == {"checked": 2, "skipped_recent": 0, "new_releases": 1}
    assert library.cache == {}


def test_musicbrainz_check_without_the_shared_client_allows_requests(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "crate.musicbrainz_client":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    assert acquisition._musicbrainz_unavailable() is False


def test_time_limit_covers_one_batch_not_the_whole_library():
    from crate.actors import TASK_POOL_CONFIG

    config = TASK_POOL_CONFIG["check_new_releases"]
    assert config.queue == "maintenance"
    assert acquisition.NEW_RELEASE_BATCH_SECONDS < config.time_limit_seconds <= 1800


def test_scheduler_does_not_pile_runs_while_one_waits_between_batches():
    """Between batches the task row is pending, so the 12h schedule skips."""
    from crate.scheduler import should_run

    with (
        patch("crate.scheduler.get_setting", return_value=None),
        patch(
            "crate.scheduler.list_tasks",
            side_effect=lambda status, **_kw: (
                [{"id": "t", "status": "pending"}] if status == "pending" else []
            ),
        ),
    ):
        assert should_run("check_new_releases", {"check_new_releases": 43200}) is False
