"""Small Redis-backed rate limit helpers for external providers."""

from __future__ import annotations

import logging
import threading
import time

from crate.db.cache_runtime import get_redis

log = logging.getLogger(__name__)

_FALLBACK_LOCK = threading.Lock()
_FALLBACK_NEXT_AT: dict[str, float] = {}

_RESERVE_SLOT_SCRIPT = """
local current = tonumber(redis.call("GET", KEYS[1]) or "0")
local now = tonumber(ARGV[1])
local interval = tonumber(ARGV[2])
local ttl = tonumber(ARGV[3])
local allowed = now
if current > now then
  allowed = current
end
redis.call("SET", KEYS[1], tostring(allowed + interval), "PX", ttl)
return allowed - now
"""


class ProviderRateLimited(RuntimeError):
    """An external provider refused a request because Crate hit its rate limit.

    This is an expected external condition, not a Crate defect. Tasks keep their
    usual failure and retry semantics, but Sentry never reports it as an error
    event (``crate.observability.sentry.filter_sentry_event`` drops it).
    """

    provider: str = "unknown"
    retry_after_seconds: float | None = None


def _fallback_wait(key: str, interval_seconds: float) -> float:
    now = time.time()
    with _FALLBACK_LOCK:
        allowed = max(now, _FALLBACK_NEXT_AT.get(key, 0.0))
        _FALLBACK_NEXT_AT[key] = allowed + interval_seconds
    return max(0.0, allowed - now)


def reserve_provider_slot(provider: str, interval_seconds: float) -> float:
    """Reserve the next provider slot and return how long the caller should wait."""
    interval = max(0.0, float(interval_seconds or 0.0))
    if interval <= 0:
        return 0.0

    key = f"rate:provider:{provider.strip().lower()}"
    redis_client = get_redis()
    if redis_client is not None:
        try:
            now_ms = int(time.time() * 1000)
            interval_ms = max(1, int(interval * 1000))
            ttl_ms = max(interval_ms * 2, interval_ms + 60000)
            wait_ms = redis_client.eval(
                _RESERVE_SLOT_SCRIPT,
                1,
                key,
                now_ms,
                interval_ms,
                ttl_ms,
            )
            return max(0.0, float(wait_ms or 0) / 1000.0)
        except Exception:
            log.debug(
                "Redis provider rate limiter failed for %s", provider, exc_info=True
            )

    return _fallback_wait(key, interval)


def wait_for_provider_slot(provider: str, interval_seconds: float) -> float:
    """Block until the caller owns the next provider slot."""
    wait_seconds = reserve_provider_slot(provider, interval_seconds)
    if wait_seconds > 0:
        time.sleep(wait_seconds)
    return wait_seconds


# A provider that answered 429 gets left alone for a while, for every process:
# the API, the workers and the scheduler share one Redis key. Without it each
# caller keeps asking, the provider keeps refusing, and a request that waits for
# the answer can stay open for tens of seconds.
COOLDOWN_MAX_SECONDS = 3600.0
_FALLBACK_COOLDOWN_UNTIL: dict[str, float] = {}


def _cooldown_key(provider: str) -> str:
    return f"rate:provider:cooldown:{provider.strip().lower()}"


def _redis_cooldown_until(key: str) -> float | None:
    redis_client = get_redis()
    if redis_client is None:
        return None
    try:
        raw = redis_client.get(key)
        return float(raw) / 1000.0 if raw else 0.0
    except Exception:
        log.debug("Redis provider cooldown read failed for %s", key, exc_info=True)
        return None


def provider_cooldown_remaining(provider: str) -> float:
    """Seconds left before the provider may be asked again; 0 when it may."""
    key = _cooldown_key(provider)
    now = time.time()
    until = _FALLBACK_COOLDOWN_UNTIL.get(key, 0.0)
    shared = _redis_cooldown_until(key)
    if shared:
        until = max(until, shared)
    return max(0.0, until - now)


def set_provider_cooldown(provider: str, seconds: float | None) -> float:
    """Keep every caller away from ``provider`` for ``seconds``.

    A longer cooldown is never shortened by a later, shorter one. Returns the
    seconds now remaining, or 0 when ``seconds`` is not a positive number.
    """
    if seconds is None:
        return 0.0
    try:
        wait = min(float(seconds), COOLDOWN_MAX_SECONDS)
    except (TypeError, ValueError):
        return 0.0
    if not wait > 0:
        return 0.0

    key = _cooldown_key(provider)
    until = max(time.time() + wait, _FALLBACK_COOLDOWN_UNTIL.get(key, 0.0))
    _FALLBACK_COOLDOWN_UNTIL[key] = until

    redis_client = get_redis()
    if redis_client is not None:
        try:
            shared = _redis_cooldown_until(key) or 0.0
            until = max(until, shared)
            ttl_ms = max(1000, int((until - time.time()) * 1000) + 1000)
            redis_client.set(key, str(int(until * 1000)), px=ttl_ms)
        except Exception:
            log.debug("Redis provider cooldown write failed for %s", key, exc_info=True)
    return max(0.0, until - time.time())


__all__ = [
    "COOLDOWN_MAX_SECONDS",
    "ProviderRateLimited",
    "provider_cooldown_remaining",
    "reserve_provider_slot",
    "set_provider_cooldown",
    "wait_for_provider_slot",
]
