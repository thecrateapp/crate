"""Process-wide MusicBrainz client setup.

MusicBrainz allows one request per second per client IP and throttles clients
without a descriptive User-Agent. ``musicbrainzngs`` rate-limits per process
and, on a 503, retries the same request up to eight times with growing sleeps
outside any shared limit. With several worker processes that turns one refusal
into a burst of retries and keeps every process stuck in back-off.

``configure_musicbrainz`` sets a descriptive User-Agent and routes every HTTP
attempt through the Redis-backed provider slot shared by all Crate processes.
A refused attempt puts the provider in a shared cooldown so the other
processes back off too, instead of each one retrying on its own.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable

import musicbrainzngs
from musicbrainzngs import musicbrainz as _mb

from crate.provider_rate_limits import (
    provider_cooldown_remaining,
    set_provider_cooldown,
    wait_for_provider_slot,
)

log = logging.getLogger(__name__)

PROVIDER = "musicbrainz"
APP_NAME = "Crate"
CONTACT = "https://cratemusic.app"
SLOT_INTERVAL_SECONDS = 1.1
MAX_ATTEMPTS = 4
RETRY_STATUS_CODES = frozenset({500, 502, 503})
BASE_COOLDOWN_SECONDS = 2.0
MAX_COOLDOWN_SECONDS = 60.0
# After every attempt of one request fails, all processes leave MusicBrainz
# alone for this long, and calls made meanwhile fail at once instead of waiting.
UNAVAILABLE_COOLDOWN_SECONDS = 120.0
FAIL_FAST_COOLDOWN_SECONDS = 30.0

_CONFIGURE_LOCK = threading.Lock()
_CONFIGURED = False
_ORIGINAL_SAFE_READ: Callable[..., Any] | None = None


def _app_version() -> str:
    release = (
        os.environ.get("SENTRY_RELEASE", "").strip()
        or os.environ.get("CRATE_RELEASE_SHA", "").strip()
    )
    return release[:12] if release else "dev"


def _retry_after_seconds(exc: BaseException | None) -> float | None:
    headers = getattr(exc, "headers", None)
    if headers is None:
        return None
    raw = headers.get("Retry-After")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return None


def _retryable_status(error: musicbrainzngs.NetworkError) -> int | None:
    cause = getattr(error, "cause", None)
    code = getattr(cause, "code", None)
    if isinstance(code, int) and code in RETRY_STATUS_CODES:
        return code
    return None


class MusicBrainzUnavailable(musicbrainzngs.NetworkError):
    """MusicBrainz keeps refusing requests; callers should defer the work."""


def is_musicbrainz_unavailable() -> bool:
    """True while the shared cooldown says MusicBrainz should not be asked."""
    return provider_cooldown_remaining(PROVIDER) > FAIL_FAST_COOLDOWN_SECONDS


def _wait_for_cooldown() -> None:
    remaining = provider_cooldown_remaining(PROVIDER)
    if remaining > FAIL_FAST_COOLDOWN_SECONDS:
        raise MusicBrainzUnavailable(
            f"MusicBrainz cooldown active for {remaining:.0f}s more"
        )
    if remaining > 0:
        time.sleep(remaining)


def _shared_safe_read(opener, req, body=None, max_retries=8, retry_delay_delta=2.0):
    """Replacement for ``musicbrainzngs.musicbrainz._safe_read``.

    Each attempt waits for the shared cooldown and the shared provider slot,
    then makes exactly one HTTP attempt through the original reader.
    """
    original = _ORIGINAL_SAFE_READ
    if original is None:  # pragma: no cover - configure() always sets it
        raise RuntimeError("MusicBrainz client is not configured")

    last_error: musicbrainzngs.NetworkError | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        _wait_for_cooldown()
        wait_for_provider_slot(PROVIDER, SLOT_INTERVAL_SECONDS)
        try:
            return original(opener, req, body, max_retries=1)
        except musicbrainzngs.NetworkError as error:
            status = _retryable_status(error)
            if status is None:
                raise
            last_error = error
            cooldown = _retry_after_seconds(getattr(error, "cause", None))
            if cooldown is None:
                cooldown = BASE_COOLDOWN_SECONDS * attempt
            set_provider_cooldown(PROVIDER, min(cooldown, MAX_COOLDOWN_SECONDS))
            log.info(
                "MusicBrainz answered %s (attempt %s/%s); shared cooldown %.1fs",
                status,
                attempt,
                MAX_ATTEMPTS,
                cooldown,
            )
    set_provider_cooldown(PROVIDER, UNAVAILABLE_COOLDOWN_SECONDS)
    log.warning(
        "MusicBrainz refused %s attempts; pausing it for %.0fs",
        MAX_ATTEMPTS,
        UNAVAILABLE_COOLDOWN_SECONDS,
    )
    raise MusicBrainzUnavailable(
        f"MusicBrainz refused {MAX_ATTEMPTS} attempts",
        getattr(last_error, "cause", None),
    )


def configure_musicbrainz() -> None:
    """Configure ``musicbrainzngs`` once per process. Safe to call repeatedly."""
    global _CONFIGURED, _ORIGINAL_SAFE_READ
    with _CONFIGURE_LOCK:
        musicbrainzngs.set_useragent(APP_NAME, _app_version(), CONTACT)
        if _CONFIGURED:
            return
        current = _mb._safe_read
        if current is not _shared_safe_read:
            _ORIGINAL_SAFE_READ = current
            _mb._safe_read = _shared_safe_read
        _CONFIGURED = True


configure_musicbrainz()
