"""Ticketmaster must back off on 429 instead of holding a request open.

Production saw ``/api/artists/by-entity/{uid}/shows`` stay open for ~25 s: on a
cache miss it called Ticketmaster synchronously, slept through 429 retries and
did so behind a process-wide lock. These tests pin the behaviour that replaced
it: one attempt for interactive callers, a shared cooldown after a 429, and an
endpoint that answers immediately while the provider is cooling down.
"""

from unittest.mock import patch

import pytest

from crate import ticketmaster
from crate.provider_rate_limits import (
    provider_cooldown_remaining,
    set_provider_cooldown,
)


class _Response:
    def __init__(self, status_code: int, headers: dict | None = None):
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        return {}


@pytest.fixture(autouse=True)
def provider_waits(monkeypatch):
    """Record sleeps and throttle slots instead of really waiting."""
    waits = SimpleWaits()
    monkeypatch.setattr(ticketmaster.time, "sleep", waits.sleeps.append)
    monkeypatch.setattr(
        ticketmaster,
        "wait_for_provider_slot",
        lambda provider, interval: waits.slots.append((provider, interval)) or 0.0,
    )
    return waits


class SimpleWaits:
    def __init__(self) -> None:
        self.sleeps: list[float] = []
        self.slots: list[tuple[str, float]] = []


def test_interactive_request_makes_one_attempt_and_never_sleeps(
    monkeypatch, provider_waits
):
    calls: list[float] = []

    def rate_limited(url, params=None, timeout=None):
        calls.append(timeout)
        return _Response(429, {"Retry-After": "45"})

    monkeypatch.setattr(ticketmaster.requests, "get", rate_limited)

    with ticketmaster.interactive_requests():
        response = ticketmaster._ticketmaster_get("events.json", {})

    assert response is not None and response.status_code == 429
    assert len(calls) == 1
    assert calls[0] <= ticketmaster.INTERACTIVE_TIMEOUT_SECONDS
    assert provider_waits.sleeps == []
    assert provider_cooldown_remaining("ticketmaster") == pytest.approx(45, abs=2)


def test_cooldown_has_a_floor_when_ticketmaster_sends_no_retry_after(monkeypatch):
    monkeypatch.setattr(ticketmaster.requests, "get", lambda *a, **k: _Response(429))

    with ticketmaster.interactive_requests():
        ticketmaster._ticketmaster_get("events.json", {})

    assert (
        provider_cooldown_remaining("ticketmaster")
        >= ticketmaster.RATE_LIMIT_COOLDOWN_FLOOR_SECONDS - 2
    )


def test_ticketmaster_is_not_called_during_cooldown(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Ticketmaster was called during its cooldown")

    monkeypatch.setattr(ticketmaster.requests, "get", forbidden)
    set_provider_cooldown("ticketmaster", 60)

    assert ticketmaster._ticketmaster_get("events.json", {}) is None


def test_worker_requests_still_retry_then_start_a_cooldown(monkeypatch):
    calls: list[int] = []

    def rate_limited(url, params=None, timeout=None):
        calls.append(1)
        return _Response(429, {"Retry-After": "1"})

    monkeypatch.setattr(ticketmaster.requests, "get", rate_limited)

    response = ticketmaster._ticketmaster_get("events.json", {})

    assert response is not None and response.status_code == 429
    assert len(calls) == ticketmaster.MAX_RETRIES + 1
    assert provider_cooldown_remaining("ticketmaster") > 0


def test_a_successful_response_does_not_start_a_cooldown(monkeypatch):
    monkeypatch.setattr(ticketmaster.requests, "get", lambda *a, **k: _Response(200))

    with ticketmaster.interactive_requests():
        response = ticketmaster._ticketmaster_get("events.json", {})

    assert response is not None and response.status_code == 200
    assert provider_cooldown_remaining("ticketmaster") == 0


def test_interactive_mode_does_not_leak_outside_its_block():
    assert ticketmaster._INTERACTIVE.get() is False
    with ticketmaster.interactive_requests():
        assert ticketmaster._INTERACTIVE.get() is True
    assert ticketmaster._INTERACTIVE.get() is False


def test_throttle_uses_the_shared_provider_slot(monkeypatch, provider_waits):
    monkeypatch.setattr(ticketmaster, "MIN_REQUEST_INTERVAL_SECONDS", 0.25)

    ticketmaster._throttle_ticketmaster_request()

    assert provider_waits.slots == [("ticketmaster", 0.25)]


def _call_shows_endpoint(
    *, cooldown: float = 0.0, live_events=None, cooldown_after: float = 0.0
):
    from crate.api.browse_artist import api_artist_shows

    live_calls: list[bool] = []

    def live(name, country_code="", limit=10, **_kwargs):
        live_calls.append(ticketmaster._INTERACTIVE.get())
        if cooldown_after:
            set_provider_cooldown("ticketmaster", cooldown_after)
        return live_events or []

    if cooldown:
        set_provider_cooldown("ticketmaster", cooldown)

    with (
        patch("crate.api.browse_artist._require_auth", return_value={"id": 1}),
        patch("crate.api.browse_artist._library_artist_ref", return_value=None),
        patch("crate.api.browse_artist.get_artist_genres_by_name", return_value=[]),
        patch("crate.api.browse_artist.db_get_shows", return_value=[]),
        patch("crate.setlistfm.get_cached_probable_setlist", return_value=[]),
        patch("crate.setlistfm.queue_probable_setlist_refresh", return_value=None),
        patch("crate.ticketmaster.is_configured", return_value=True),
        patch("crate.ticketmaster.get_upcoming_shows", side_effect=live),
    ):
        body = api_artist_shows(object(), "Pixies")
    return body, live_calls


def test_shows_endpoint_answers_immediately_during_cooldown():
    body, live_calls = _call_shows_endpoint(cooldown=60)

    assert body == {"events": [], "configured": True, "source": "rate_limited"}
    assert live_calls == []


def test_shows_endpoint_looks_up_live_shows_in_interactive_mode():
    live = [{"id": "e1", "date": "2027-01-01", "venue": "Razzmatazz"}]

    body, live_calls = _call_shows_endpoint(live_events=live)

    assert body["source"] == "live"
    assert [event["id"] for event in body["events"]] == ["e1"]
    assert live_calls == [True]


def test_shows_endpoint_reports_rate_limited_when_the_lookup_hit_a_429():
    body, live_calls = _call_shows_endpoint(cooldown_after=45)

    assert body == {"events": [], "configured": True, "source": "rate_limited"}
    assert live_calls == [True]


def test_shows_endpoint_keeps_live_source_for_a_genuinely_empty_answer():
    body, _ = _call_shows_endpoint()

    assert body == {"events": [], "configured": True, "source": "live"}
