"""Ticketmaster Discovery API client for upcoming artist events/shows.

Free tier: 5000 calls/day, 5 req/sec.
Docs: https://developer.ticketmaster.com/products-and-docs/apis/discovery-api/v2/
"""

import os
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

import requests

from crate.db.cache_settings import get_setting
from crate.db.cache_store import get_cache, set_cache
from crate.provider_rate_limits import (
    provider_cooldown_remaining,
    set_provider_cooldown,
    wait_for_provider_slot,
)
from crate.show_filters import is_tribute_candidate, normalize_show_name

log = logging.getLogger(__name__)

API_BASE = "https://app.ticketmaster.com/discovery/v2"
CACHE_TTL_SECONDS = 604800
MIN_REQUEST_INTERVAL_SECONDS = float(
    os.environ.get("CRATE_TICKETMASTER_MIN_REQUEST_INTERVAL_SECONDS", "0.25")
)
MAX_RETRIES = 2
WORKER_TIMEOUT_SECONDS = 10.0
# A person is waiting on an interactive lookup: one short attempt, no sleeping.
INTERACTIVE_TIMEOUT_SECONDS = 5.0
# After a 429 Ticketmaster is left alone at least this long, for every process.
RATE_LIMIT_COOLDOWN_FLOOR_SECONDS = 30.0

_INTERACTIVE: ContextVar[bool] = ContextVar(
    "crate_ticketmaster_interactive", default=False
)


@contextmanager
def interactive_requests() -> Iterator[None]:
    """Mark Ticketmaster calls made inside the block as latency-sensitive.

    Request handlers use it so a rate-limited provider costs one short attempt
    instead of retry sleeps. Workers do not, and keep their patient retries.
    """
    token = _INTERACTIVE.set(True)
    try:
        yield
    finally:
        _INTERACTIVE.reset(token)


def _api_key() -> str:
    return get_setting(
        "ticketmaster_api_key", os.environ.get("TICKETMASTER_API_KEY", "")
    )


def is_configured() -> bool:
    return bool(_api_key())


def _throttle_ticketmaster_request() -> None:
    # The slot is reserved in Redis (shared by the API and every worker) and the
    # sleep happens after the reservation, so no process-wide lock is held while
    # a caller waits for its turn.
    if MIN_REQUEST_INTERVAL_SECONDS <= 0:
        return
    wait_for_provider_slot("ticketmaster", MIN_REQUEST_INTERVAL_SECONDS)


def _retry_after_seconds(response: requests.Response, attempt: int) -> float:
    fallback = 2.0 * (attempt + 1)
    retry_after = (getattr(response, "headers", {}) or {}).get("Retry-After")
    try:
        return float(retry_after) if retry_after else fallback
    except (TypeError, ValueError):
        return fallback


def _ticketmaster_get(path: str, params: dict) -> requests.Response | None:
    if provider_cooldown_remaining("ticketmaster") > 0:
        return None

    interactive = _INTERACTIVE.get()
    attempts = 1 if interactive else MAX_RETRIES + 1
    timeout = INTERACTIVE_TIMEOUT_SECONDS if interactive else WORKER_TIMEOUT_SECONDS
    last_response: requests.Response | None = None
    for attempt in range(attempts):
        _throttle_ticketmaster_request()
        response = requests.get(f"{API_BASE}/{path}", params=params, timeout=timeout)
        last_response = response
        if response.status_code != 429:
            return response
        wait_seconds = _retry_after_seconds(response, attempt)
        if attempt == attempts - 1:
            cooldown = max(wait_seconds, RATE_LIMIT_COOLDOWN_FLOOR_SECONDS)
            set_provider_cooldown("ticketmaster", cooldown)
            log.warning("Ticketmaster rate limited; backing off for %.0fs", cooldown)
            break
        log.warning("Ticketmaster rate limited; retrying in %.1fs", wait_seconds)
        time.sleep(min(wait_seconds, 10.0))
    return last_response


def _normalize_artist_name(value: str) -> str:
    return normalize_show_name(value)


def _is_tribute_candidate(value: str) -> bool:
    return is_tribute_candidate(value)


def _artist_names_match(candidate: str, target: str) -> bool:
    candidate_norm = _normalize_artist_name(candidate)
    target_norm = _normalize_artist_name(target)
    if not candidate_norm or not target_norm:
        return False
    if candidate_norm == target_norm:
        return True
    return candidate_norm.removeprefix("the ") == target_norm.removeprefix("the ")


def _matching_attractions(raw_attractions: list[dict], artist_name: str) -> list[dict]:
    matches: list[dict] = []
    for attraction in raw_attractions:
        name = str(attraction.get("name") or "")
        if _is_tribute_candidate(name):
            continue
        if _artist_names_match(name, artist_name):
            matches.append(attraction)
    return matches


def _search_attractions(artist_name: str) -> list[dict]:
    key = _api_key()
    if not key:
        return []

    cache_key = f"ticketmaster:attractions:v2:{_normalize_artist_name(artist_name)}"
    cached = get_cache(cache_key)
    if cached is not None:
        return cached

    try:
        resp = _ticketmaster_get(
            "attractions.json",
            params={
                "apikey": key,
                "keyword": artist_name,
                "classificationName": "music",
                "size": 20,
                "sort": "relevance,desc",
            },
        )
        if resp is None or resp.status_code != 200:
            return []
        raw_attractions = resp.json().get("_embedded", {}).get("attractions", [])
        attractions = _matching_attractions(raw_attractions, artist_name)
        set_cache(cache_key, attractions, ttl=CACHE_TTL_SECONDS)
        return attractions
    except Exception:
        log.debug(
            "Ticketmaster attraction lookup failed for %s", artist_name, exc_info=True
        )
        return []


def _event_matches_artist(event: dict, artist_name: str) -> bool:
    attractions = event.get("_embedded", {}).get("attractions", [])
    return bool(_matching_attractions(attractions, artist_name))


def _event_has_tribute_signal(event: dict) -> bool:
    attraction_names = [
        str(attraction.get("name") or "")
        for attraction in event.get("_embedded", {}).get("attractions", [])
    ]
    return any(
        _is_tribute_candidate(value)
        for value in [str(event.get("name") or ""), *attraction_names]
        if value
    )


def _location_cache_part(
    *, latitude: float | None, longitude: float | None, radius_km: int | None
) -> str:
    if latitude is None or longitude is None:
        return "global"
    return f"{latitude:.3f}:{longitude:.3f}:{radius_km or 0}"


def search_events(
    artist_name: str,
    country_code: str = "",
    size: int = 10,
    latitude: float | None = None,
    longitude: float | None = None,
    radius_km: int | None = None,
) -> list[dict]:
    """Search upcoming music events for an artist.

    Args:
        artist_name: Artist/attraction name to search for.
        country_code: ISO 2-letter country code to filter (e.g. 'ES', 'US', 'GB'). Empty = worldwide.
        size: Max results (1-200).
        latitude/longitude/radius_km: Optional local search filter.

    Returns list of normalized event dicts.
    """
    key = _api_key()
    if not key:
        return []

    requested_size = max(1, min(size, 200))
    normalized_country = country_code.strip().upper()
    cache_key = (
        "ticketmaster:events:v3:"
        f"{_normalize_artist_name(artist_name)}:{normalized_country}:"
        f"{requested_size}:{_location_cache_part(latitude=latitude, longitude=longitude, radius_km=radius_km)}"
    )
    cached = get_cache(cache_key)
    if cached is not None:
        return cached

    try:
        attractions = _search_attractions(artist_name)
        attraction_ids = [
            str(attraction.get("id") or "").strip()
            for attraction in attractions
            if attraction.get("id")
        ]
        params = {
            "apikey": key,
            "classificationName": "music",
            "size": requested_size,
            "sort": "date,asc",
        }
        if attraction_ids:
            params["attractionId"] = ",".join(attraction_ids[:10])
        else:
            params["keyword"] = artist_name
        if normalized_country:
            params["countryCode"] = normalized_country
        if latitude is not None and longitude is not None:
            params["latlong"] = f"{latitude:.6f},{longitude:.6f}"
            params["radius"] = str(max(1, radius_km or 60))
            params["unit"] = "km"

        resp = _ticketmaster_get("events.json", params=params)
        if resp is None or resp.status_code != 200:
            status_code = resp.status_code if resp is not None else 0
            log.debug("Ticketmaster %d for %s", status_code, artist_name)
            return []

        data = resp.json()
        raw_events = data.get("_embedded", {}).get("events", [])

        events = []
        seen_ids: set[str] = set()
        for e in raw_events:
            if _event_has_tribute_signal(e):
                continue
            if not _event_matches_artist(e, artist_name):
                continue
            event_id = str(e.get("id") or "").strip()
            if event_id and event_id in seen_ids:
                continue
            if event_id:
                seen_ids.add(event_id)

            venue_data = (e.get("_embedded", {}).get("venues") or [{}])[0]
            dates = e.get("dates", {})
            start = dates.get("start", {})

            # Validate coordinates
            lat = venue_data.get("location", {}).get("latitude")
            lon = venue_data.get("location", {}).get("longitude")
            try:
                lat_f = float(lat) if lat else None
                lon_f = float(lon) if lon else None
                if lat_f is not None and (lat_f < -90 or lat_f > 90):
                    lat = lon = None
                if lon_f is not None and (lon_f < -180 or lon_f > 180):
                    lat = lon = None
            except (ValueError, TypeError):
                lat = lon = None

            event = {
                "id": e.get("id", ""),
                "name": e.get("name", ""),
                "date": start.get("localDate")
                or (start.get("dateTime", "")[:10] if start.get("dateTime") else ""),
                "local_date": start.get("localDate", ""),
                "local_time": start.get("localTime", ""),
                "venue": venue_data.get("name", ""),
                "address_line1": venue_data.get("address", {}).get("line1", ""),
                "city": venue_data.get("city", {}).get("name", ""),
                "region": venue_data.get("state", {}).get("name", ""),
                "postal_code": venue_data.get("postalCode", ""),
                "country": venue_data.get("country", {}).get("name", ""),
                "country_code": venue_data.get("country", {}).get("countryCode", ""),
                "latitude": lat,
                "longitude": lon,
                "url": e.get("url", ""),
                "image": _best_image(e.get("images", [])),
                "price_range": _price_range(e.get("priceRanges", [])),
                "status": dates.get("status", {}).get("code", ""),
                "lineup": [a.get("name", "") for a in attractions],
            }
            events.append(event)

        # Cache for 7 days (shows don't change often)
        set_cache(cache_key, events, ttl=CACHE_TTL_SECONDS)
        return events

    except Exception:
        log.debug("Ticketmaster failed for %s", artist_name, exc_info=True)
        return []


def get_next_show(artist_name: str, country_code: str = "") -> dict | None:
    """Get the next upcoming show. Returns None if no shows."""
    events = search_events(artist_name, country_code=country_code, size=1)
    return events[0] if events else None


def get_upcoming_shows(
    artist_name: str,
    country_code: str = "",
    limit: int = 10,
    latitude: float | None = None,
    longitude: float | None = None,
    radius_km: int | None = None,
) -> list[dict]:
    """Get upcoming shows, limited to N."""
    return search_events(
        artist_name,
        country_code=country_code,
        size=limit,
        latitude=latitude,
        longitude=longitude,
        radius_km=radius_km,
    )


def _best_image(images: list[dict]) -> str:
    """Pick the best image from Ticketmaster image array (prefer 16:9 ratio, larger)."""
    if not images:
        return ""
    # Prefer 16_9 ratio images
    for img in images:
        if img.get("ratio") == "16_9" and img.get("width", 0) >= 640:
            return img.get("url", "")
    # Fallback to largest
    images_sorted = sorted(images, key=lambda i: i.get("width", 0), reverse=True)
    return images_sorted[0].get("url", "") if images_sorted else ""


def _price_range(ranges: list[dict]) -> dict | None:
    """Extract price range from event."""
    if not ranges:
        return None
    r = ranges[0]
    return {
        "min": r.get("min"),
        "max": r.get("max"),
        "currency": r.get("currency", ""),
    }
