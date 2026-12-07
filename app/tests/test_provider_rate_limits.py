"""Cooldown helpers shared by every caller of a rate-limited provider."""

import pytest

from crate import provider_rate_limits as limits


class FakeRedis:
    def __init__(self):
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, px=None):
        self.values[key] = str(value)
        if px is not None:
            self.ttls[key] = px
        return True


@pytest.fixture(autouse=True)
def isolated_state(monkeypatch):
    monkeypatch.setattr(limits, "_FALLBACK_COOLDOWN_UNTIL", {})
    monkeypatch.setattr(limits, "get_redis", lambda: None)


def test_no_cooldown_by_default():
    assert limits.provider_cooldown_remaining("ticketmaster") == 0.0


def test_cooldown_counts_down_and_expires(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(limits.time, "time", lambda: now[0])

    limits.set_provider_cooldown("ticketmaster", 30)
    assert limits.provider_cooldown_remaining("ticketmaster") == pytest.approx(30)

    now[0] += 12
    assert limits.provider_cooldown_remaining("ticketmaster") == pytest.approx(18)

    now[0] += 30
    assert limits.provider_cooldown_remaining("ticketmaster") == 0.0


def test_cooldown_is_per_provider():
    limits.set_provider_cooldown("setlistfm", 60)

    assert limits.provider_cooldown_remaining("setlistfm") > 0
    assert limits.provider_cooldown_remaining("ticketmaster") == 0.0


def test_provider_names_are_normalised():
    limits.set_provider_cooldown(" SetlistFM ", 60)

    assert limits.provider_cooldown_remaining("setlistfm") > 0


def test_cooldown_never_shortens_a_longer_one(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(limits.time, "time", lambda: now[0])

    limits.set_provider_cooldown("ticketmaster", 120)
    limits.set_provider_cooldown("ticketmaster", 5)

    assert limits.provider_cooldown_remaining("ticketmaster") == pytest.approx(120)


def test_cooldown_is_capped(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(limits.time, "time", lambda: now[0])

    limits.set_provider_cooldown("ticketmaster", 10 * 24 * 3600)

    assert limits.provider_cooldown_remaining("ticketmaster") == pytest.approx(
        limits.COOLDOWN_MAX_SECONDS
    )


@pytest.mark.parametrize("seconds", [0, -5, None, float("nan")])
def test_empty_or_invalid_cooldowns_are_ignored(seconds):
    assert limits.set_provider_cooldown("ticketmaster", seconds) == 0.0
    assert limits.provider_cooldown_remaining("ticketmaster") == 0.0


def test_cooldown_is_shared_through_redis(monkeypatch):
    redis = FakeRedis()
    now = [1000.0]
    monkeypatch.setattr(limits.time, "time", lambda: now[0])
    monkeypatch.setattr(limits, "get_redis", lambda: redis)

    limits.set_provider_cooldown("ticketmaster", 45)

    # Another process (a different fallback dict) still sees it.
    monkeypatch.setattr(limits, "_FALLBACK_COOLDOWN_UNTIL", {})
    assert limits.provider_cooldown_remaining("ticketmaster") == pytest.approx(45)
    assert redis.ttls["rate:provider:cooldown:ticketmaster"] >= 45_000


def test_redis_errors_fall_back_to_the_process(monkeypatch):
    class BrokenRedis:
        def get(self, key):
            raise RuntimeError("redis down")

        def set(self, *args, **kwargs):
            raise RuntimeError("redis down")

    monkeypatch.setattr(limits, "get_redis", lambda: BrokenRedis())

    limits.set_provider_cooldown("ticketmaster", 30)

    assert limits.provider_cooldown_remaining("ticketmaster") > 0
