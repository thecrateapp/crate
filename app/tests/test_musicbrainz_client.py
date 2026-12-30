from __future__ import annotations

import io
from urllib.error import HTTPError

import musicbrainzngs
import pytest
from musicbrainzngs import musicbrainz as mb

import crate.musicbrainz_client as client


class _FakeCooldown:
    def __init__(self) -> None:
        self.remaining = 0.0
        self.set_calls: list[float] = []

    def remaining_for(self, provider: str) -> float:
        assert provider == "musicbrainz"
        return self.remaining

    def set(self, provider: str, seconds: float) -> float:
        assert provider == "musicbrainz"
        self.set_calls.append(seconds)
        self.remaining = max(self.remaining, seconds)
        return self.remaining


@pytest.fixture
def harness(monkeypatch):
    cooldown = _FakeCooldown()
    slots: list[tuple[str, float]] = []
    monkeypatch.setattr(client, "provider_cooldown_remaining", cooldown.remaining_for)
    monkeypatch.setattr(client, "set_provider_cooldown", cooldown.set)
    monkeypatch.setattr(
        client,
        "wait_for_provider_slot",
        lambda provider, interval: slots.append((provider, interval)) or 0.0,
    )
    monkeypatch.setattr(client.time, "sleep", lambda _seconds: None)
    return cooldown, slots


def _http_error(code: int, retry_after: str | None = None) -> HTTPError:
    headers = {"Retry-After": retry_after} if retry_after else {}
    return HTTPError(
        "https://musicbrainz.org/ws/2/x", code, "err", headers, io.BytesIO()
    )


def _original_returning(outcomes, calls):
    def original(opener, req, body=None, max_retries=8, retry_delay_delta=2.0):
        calls.append(max_retries)
        outcome = outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise musicbrainzngs.NetworkError("retried 1 times", outcome)
        return outcome

    return original


def test_configure_installs_shared_reader_and_user_agent():
    client.configure_musicbrainz()
    client.configure_musicbrainz()

    assert mb._safe_read is client._shared_safe_read
    assert client._ORIGINAL_SAFE_READ is not client._shared_safe_read
    assert mb._useragent.startswith("Crate/")
    assert "https://cratemusic.app" in mb._useragent


def test_each_attempt_takes_a_shared_slot_and_one_http_try(harness, monkeypatch):
    cooldown, slots = harness
    calls: list[int] = []
    monkeypatch.setattr(
        client,
        "_ORIGINAL_SAFE_READ",
        _original_returning([_http_error(503), b"<ok/>"], calls),
    )

    assert client._shared_safe_read(None, None) == b"<ok/>"
    assert calls == [1, 1]
    assert slots == [("musicbrainz", client.SLOT_INTERVAL_SECONDS)] * 2
    assert cooldown.set_calls == [client.BASE_COOLDOWN_SECONDS]


def test_retry_after_header_sets_the_shared_cooldown(harness, monkeypatch):
    cooldown, _slots = harness
    monkeypatch.setattr(
        client,
        "_ORIGINAL_SAFE_READ",
        _original_returning([_http_error(503, "7"), b"ok"], []),
    )

    client._shared_safe_read(None, None)
    assert cooldown.set_calls == [7.0]


def test_exhausted_attempts_pause_musicbrainz_and_raise(harness, monkeypatch):
    cooldown, slots = harness
    monkeypatch.setattr(
        client,
        "_ORIGINAL_SAFE_READ",
        _original_returning([_http_error(503)] * client.MAX_ATTEMPTS, []),
    )

    with pytest.raises(client.MusicBrainzUnavailable):
        client._shared_safe_read(None, None)
    assert len(slots) == client.MAX_ATTEMPTS
    assert cooldown.set_calls[-1] == client.UNAVAILABLE_COOLDOWN_SECONDS
    assert client.is_musicbrainz_unavailable()


def test_long_cooldown_fails_fast_without_http(harness, monkeypatch):
    cooldown, slots = harness
    cooldown.remaining = client.FAIL_FAST_COOLDOWN_SECONDS + 1
    calls: list[int] = []
    monkeypatch.setattr(
        client, "_ORIGINAL_SAFE_READ", _original_returning([b"x"], calls)
    )

    with pytest.raises(client.MusicBrainzUnavailable):
        client._shared_safe_read(None, None)
    assert calls == []
    assert slots == []


def test_non_retryable_errors_propagate_unchanged(harness, monkeypatch):
    def original(opener, req, body=None, max_retries=8, retry_delay_delta=2.0):
        raise musicbrainzngs.ResponseError(cause=_http_error(404))

    monkeypatch.setattr(client, "_ORIGINAL_SAFE_READ", original)

    with pytest.raises(musicbrainzngs.ResponseError):
        client._shared_safe_read(None, None)


def test_unavailable_is_a_network_error_for_existing_handlers():
    assert issubclass(client.MusicBrainzUnavailable, musicbrainzngs.NetworkError)


def test_new_content_album_mbid_phase_defers_while_musicbrainz_is_down(monkeypatch):
    from crate.task_progress import TaskProgress
    from crate.worker_handlers import enrichment

    monkeypatch.setattr(enrichment, "emit_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(enrichment, "is_musicbrainz_unavailable", lambda: True)

    def _must_not_search(*_args, **_kwargs):
        raise AssertionError("MusicBrainz must not be queried while unavailable")

    monkeypatch.setattr(enrichment, "_find_best_album_release", _must_not_search)
    result: dict = {"steps": {}}
    enrichment._process_new_content_album_mbids(
        "task-1",
        result,
        [{"id": 1, "name": "Parallel Lines", "musicbrainz_albumid": None}],
        "Blondie",
        "",
        {},
        TaskProgress(phase="start", phase_count=8),
    )

    assert result["steps"]["album_mbid"] == "deferred"
