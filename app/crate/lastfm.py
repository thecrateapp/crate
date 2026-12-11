import os
import re
import logging
import time
from urllib.parse import quote

import requests

import musicbrainzngs

from crate.db.cache_musicbrainz import get_mb_cache, set_mb_cache
from crate.db.cache_store import get_cache, set_cache
from crate.artist_bio import normalize_artist_bio
from crate.observability.sentry import capture_provider_access_error
from crate.slugs import slugify

LASTFM_BASE = "http://ws.audioscrobbler.com/2.0/"
FANART_BASE = "https://webservice.fanart.tv/v3/music/"
LASTFM_PLACEHOLDER_HASH = "2a96cbd8b46e442fc41c2b86b821562f"
# Languages tried, in order, when Last.fm has no English biography. Many
# artists in this library only have a wiki in Spanish.
BIO_FALLBACK_LANGS = ("es",)
log = logging.getLogger(__name__)


# Last.fm error codes that mean the key itself is refused (10 invalid key, 26
# suspended key, 33 key owner needs an active Pro subscription), as opposed to a
# transient failure for one artist.
_ACCESS_ERROR_CODES = frozenset({10, 26, 33})
_ACCESS_ALERT_INTERVAL_SECONDS = 600
_access_alerted_at: dict[int, float] = {}


def _report_access_error(resp: requests.Response) -> None:
    """Make a refused API key visible instead of a silent empty lookup.

    Every call site treats a failed lookup as "no data", so a rejected key used
    to look like artists without a Last.fm page. Alert at most once per interval
    and error code so a bulk enrichment does not flood logs or Sentry.
    """
    status = getattr(resp, "status_code", None)
    if not isinstance(status, int) or status < 400:
        return
    code: int | None = None
    message = ""
    try:
        body = resp.json()
        if isinstance(body, dict):
            raw_code = body.get("error")
            code = raw_code if isinstance(raw_code, int) else None
            message = str(body.get("message") or "")
    except Exception:
        pass
    if code not in _ACCESS_ERROR_CODES and status not in (401, 403):
        return

    key = code if code is not None else status
    now = time.monotonic()
    last = _access_alerted_at.get(key)
    if last is not None and now - last < _ACCESS_ALERT_INTERVAL_SECONDS:
        return
    _access_alerted_at[key] = now
    log.error(
        "Last.fm refused the API key (HTTP %s, error %s): %s",
        status,
        code,
        message or "no message",
    )
    capture_provider_access_error("lastfm", str(key), message or f"HTTP {status}")


def _artist_match_key(value: str | None) -> str:
    return slugify(value or "", fallback="")


def _lastfm_key() -> str | None:
    return os.environ.get("LASTFM_APIKEY")


def _fanart_key() -> str | None:
    return os.environ.get("FANART_API_KEY")


def get_artist_info(artist_name: str) -> dict | None:
    """Get artist info from Last.fm with cache."""
    cached = get_cached_artist_info(artist_name)
    if cached:
        return cached

    api_key = _lastfm_key()
    if not api_key:
        return None

    try:
        resp = requests.get(
            LASTFM_BASE,
            params={
                "method": "artist.getinfo",
                "artist": artist_name,
                "api_key": api_key,
                "format": "json",
            },
            timeout=10,
        )
        _report_access_error(resp)
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        log.debug("Last.fm lookup failed for %s", artist_name)
        return None

    artist = data.get("artist")
    if not artist:
        return None

    bio = artist.get("bio", {}) or {}
    bio_content = bio.get("content") or bio.get("summary", "")
    bio_content = normalize_artist_bio(bio_content)
    if not bio_content:
        bio_content = fetch_localized_bio(artist_name, api_key=api_key)

    image_url = _lastfm_image_url(artist.get("image", []))

    tags = [t["name"] for t in artist.get("tags", {}).get("tag", [])]
    # Get similar artists from dedicated endpoint (more results than artist.getinfo)
    similar = _get_similar_artists(artist_name, limit=30)
    stats = artist.get("stats", {})

    result = {
        "bio": bio_content,
        "tags": tags,
        "similar": similar,
        "listeners": int(stats.get("listeners", 0)),
        "playcount": int(stats.get("playcount", 0)),
        "image_url": image_url,
        "url": artist.get("url", ""),
    }

    set_cache(_artist_info_cache_key(artist_name), result)
    return result


def fetch_localized_bio(
    artist_name: str,
    *,
    api_key: str,
    langs: tuple[str, ...] = BIO_FALLBACK_LANGS,
) -> str:
    """Return the first non-empty Last.fm biography among ``langs``.

    Last.fm answers ``artist.getinfo`` with only a "Read more" link when the
    English wiki is empty, even if another language has one. A failed lookup
    yields an empty string, so the rest of the profile is still used.
    """
    for lang in langs:
        try:
            resp = requests.get(
                LASTFM_BASE,
                params={
                    "method": "artist.getinfo",
                    "artist": artist_name,
                    "lang": lang,
                    "api_key": api_key,
                    "format": "json",
                },
                timeout=10,
            )
            _report_access_error(resp)
            resp.raise_for_status()
            artist = resp.json().get("artist") or {}
        except Exception:
            log.debug("Last.fm %s bio lookup failed for %s", lang, artist_name)
            continue
        bio = artist.get("bio") or {}
        content = normalize_artist_bio(bio.get("content") or bio.get("summary") or "")
        if content:
            return content
    return ""


def _artist_info_cache_key(artist_name: str) -> str:
    # v4: entries cached before the localized bio fallback lack it.
    return f"lastfm:artist:v4:{artist_name.lower()}"


def get_cached_artist_info(artist_name: str) -> dict | None:
    cache_key = _artist_info_cache_key(artist_name)
    cached = get_cache(cache_key, max_age_seconds=86400)  # 24h
    if not cached or not isinstance(cached, dict):
        return None
    result = dict(cached)
    result["bio"] = normalize_artist_bio(result.get("bio"))
    return result


def _top_tracks_cache_key(artist_name: str, limit: int) -> str:
    return f"lastfm:toptracks:{artist_name.lower()}:{limit}"


def get_cached_top_tracks(artist_name: str, limit: int = 20) -> list[dict] | None:
    cache_key = _top_tracks_cache_key(artist_name, limit)
    cached = get_cache(cache_key, max_age_seconds=86400)
    if not cached:
        return None
    return cached.get("tracks")


def get_top_tracks(artist_name: str, limit: int = 20) -> list[dict] | None:
    """Get top tracks from Last.fm."""
    cached = get_cached_top_tracks(artist_name, limit)
    if cached:
        return cached

    api_key = _lastfm_key()
    if not api_key:
        return None

    try:
        resp = requests.get(
            LASTFM_BASE,
            params={
                "method": "artist.gettoptracks",
                "artist": artist_name,
                "api_key": api_key,
                "format": "json",
                "limit": limit,
            },
            timeout=10,
        )
        _report_access_error(resp)
        resp.raise_for_status()
        data = resp.json()

        raw_tracks = data.get("toptracks", {}).get("track", [])
        tracks = []
        for t in raw_tracks:
            tracks.append(
                {
                    "title": t.get("name", ""),
                    "playcount": int(t.get("playcount", 0)),
                    "listeners": int(t.get("listeners", 0)),
                    "url": t.get("url", ""),
                }
            )

        set_cache(_top_tracks_cache_key(artist_name, limit), {"tracks": tracks})
        return tracks
    except Exception:
        log.debug("Last.fm top tracks failed for %s", artist_name)
        return None


def _get_similar_artists(artist_name: str, limit: int = 30) -> list[dict]:
    """Get similar artists from Last.fm artist.getsimilar endpoint."""
    key = _lastfm_key()
    if not key:
        return []
    try:
        resp = requests.get(
            LASTFM_BASE,
            params={
                "method": "artist.getsimilar",
                "artist": artist_name,
                "api_key": key,
                "format": "json",
                "limit": limit,
            },
            timeout=10,
        )
        _report_access_error(resp)
        if resp.status_code != 200:
            return []
        data = resp.json()
        artists = data.get("similarartists", {}).get("artist", [])
        similar = []
        for artist in artists[:limit]:
            name = artist.get("name")
            if not name:
                continue
            try:
                match = float(artist.get("match") or 0)
            except (TypeError, ValueError):
                match = 0.0
            similar.append(
                {
                    "name": name,
                    "match": match,
                    "image_url": _lastfm_image_url(artist.get("image", [])),
                    "url": artist.get("url")
                    or f"https://www.last.fm/music/{quote(name, safe='')}",
                    "source": "lastfm",
                }
            )
        return similar
    except Exception:
        log.debug("Last.fm getsimilar failed for %s", artist_name)
        return []


def _lastfm_image_url(images: list[dict] | None) -> str | None:
    if isinstance(images, dict):
        images = [images]
    for img in reversed(images or []):  # largest last
        if not isinstance(img, dict):
            continue
        url = img.get("#text", "")
        if url and LASTFM_PLACEHOLDER_HASH not in url:
            return url
    return None


def download_artist_image(image_url: str, *, timeout: int = 15) -> bytes | None:
    """Download image from URL."""
    if not image_url or LASTFM_PLACEHOLDER_HASH in image_url:
        return None
    try:
        resp = requests.get(image_url, timeout=timeout)
        resp.raise_for_status()
        if resp.headers.get("content-type", "").startswith("image/"):
            return resp.content
    except Exception:
        pass
    return None


def _get_artist_mbid(artist_name: str) -> str | None:
    """Get MusicBrainz artist MBID by name, with cache."""
    cache_key = f"mb:artist_mbid:{artist_name.lower()}"
    cached = get_mb_cache(cache_key)
    if cached:
        return cached.get("mbid")

    try:
        result = musicbrainzngs.search_artists(artist=artist_name, limit=10)
        artists = result.get("artist-list", [])
        name_lower = artist_name.lower()
        for a in artists:
            # Only accept exact name match to avoid The Armed → The Beatles
            if a.get("name", "").lower() == name_lower:
                mbid = a["id"]
                set_mb_cache(cache_key, {"mbid": mbid})
                return mbid
    except Exception:
        log.debug("MB artist search failed for %s", artist_name)

    set_mb_cache(cache_key, {"mbid": None})
    return None


def get_fanart_artist_image(artist_name: str) -> str | None:
    """Get artist thumb URL from fanart.tv via MusicBrainz MBID. Returns URL or None."""
    api_key = _fanart_key()
    if not api_key:
        return None

    cache_key = f"fanart:artist:{artist_name.lower()}"
    cached = get_cache(cache_key, max_age_seconds=86400 * 7)  # 7 days
    if cached and cached.get("url"):
        return cached.get("url")

    mbid = _get_artist_mbid(artist_name)
    if not mbid:
        set_cache(cache_key, {"url": None}, ttl=604800)
        return None

    try:
        resp = requests.get(
            f"{FANART_BASE}{mbid}", params={"api_key": api_key}, timeout=10
        )
        if resp.status_code == 404:
            set_cache(cache_key, {"url": None}, ttl=604800)
            return None
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        log.debug("Fanart.tv lookup failed for %s (mbid=%s)", artist_name, mbid)
        return None

    # Prefer artistthumb, fallback to artistbackground or hdmusiclogo
    for key in ("artistthumb", "artistbackground"):
        images = data.get(key, [])
        if images:
            url = images[0].get("url")
            if url:
                set_cache(cache_key, {"url": url}, ttl=604800)
                return url

    set_cache(cache_key, {"url": None}, ttl=604800)
    return None


def get_fanart_background(artist_name: str) -> str | None:
    """Get artist background (1920x1080 panoramic) URL from fanart.tv."""
    api_key = _fanart_key()
    if not api_key:
        return None

    cache_key = f"fanart:bg:{artist_name.lower()}"
    cached = get_cache(cache_key, max_age_seconds=86400 * 7)
    if cached:
        return cached.get("url")

    mbid = _get_artist_mbid(artist_name)
    if not mbid:
        set_cache(cache_key, {"url": None}, ttl=604800)
        return None

    try:
        resp = requests.get(
            f"{FANART_BASE}{mbid}", params={"api_key": api_key}, timeout=10
        )
        if resp.status_code == 404:
            set_cache(cache_key, {"url": None}, ttl=604800)
            return None
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        return None

    backgrounds = data.get("artistbackground", [])
    if backgrounds:
        url = backgrounds[0].get("url")
        set_cache(cache_key, {"url": url}, ttl=604800)
        return url

    set_cache(cache_key, {"url": None}, ttl=604800)
    return None


def get_fanart_all_images(artist_name: str) -> dict | None:
    """Get ALL available image URLs from fanart.tv. Returns dict with backgrounds, thumbs, logos, banners."""
    api_key = _fanart_key()
    if not api_key:
        return None

    cache_key = f"fanart:all:{artist_name.lower()}"
    cached = get_cache(cache_key, max_age_seconds=86400 * 7)
    if cached:
        return cached

    mbid = _get_artist_mbid(artist_name)
    if not mbid:
        return None

    try:
        resp = requests.get(
            f"{FANART_BASE}{mbid}", params={"api_key": api_key}, timeout=10
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        log.debug("Fanart.tv all-images lookup failed for %s", artist_name)
        return None

    result = {
        "backgrounds": [
            img["url"] for img in data.get("artistbackground", []) if img.get("url")
        ],
        "thumbs": [img["url"] for img in data.get("artistthumb", []) if img.get("url")],
        "logos": [img["url"] for img in data.get("hdmusiclogo", []) if img.get("url")],
        "banners": [
            img["url"] for img in data.get("musicbanner", []) if img.get("url")
        ],
    }

    set_cache(cache_key, result, ttl=604800)
    return result


def _deezer_artist_image(artist_name: str, *, timeout: int = 10) -> str | None:
    """Search Deezer for artist image URL. No auth needed."""
    cache_key = f"deezer:artist_img:{artist_name.lower()}"
    cached = get_cache(cache_key, max_age_seconds=86400 * 7)
    if cached and cached.get("url"):
        return cached.get("url")

    try:
        resp = requests.get(
            "https://api.deezer.com/search/artist",
            params={"q": artist_name},
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        fallback_url = None
        target_key = _artist_match_key(artist_name)
        for a in data.get("data", []):
            url = a.get("picture_xl") or a.get("picture_big")
            if not url:
                continue
            fallback_url = fallback_url or url
            if _artist_match_key(a.get("name", "")) == target_key:
                set_cache(cache_key, {"url": url}, ttl=604800)
                return url
        if fallback_url:
            set_cache(cache_key, {"url": fallback_url}, ttl=604800)
            return fallback_url
    except Exception:
        log.debug("Deezer lookup failed for %s", artist_name)

    set_cache(cache_key, {"url": None}, ttl=604800)
    return None


def _lastfm_external_artist_image_url(
    artist_name: str, *, timeout: int = 5
) -> str | None:
    """Return Last.fm artwork without enriching the artist or similar graph."""
    cache_key = f"lastfm:external_artist_image:{artist_name.lower()}"
    cached = get_cache(cache_key, max_age_seconds=86400 * 7)
    if cached is not None:
        return cached.get("url")

    api_key = _lastfm_key()
    if not api_key:
        return None
    try:
        response = requests.get(
            LASTFM_BASE,
            params={
                "method": "artist.getinfo",
                "artist": artist_name,
                "api_key": api_key,
                "format": "json",
            },
            timeout=timeout,
        )
        _report_access_error(response)
        response.raise_for_status()
        artist = response.json().get("artist") or {}
        image_url = _lastfm_image_url(artist.get("image"))
    except Exception:
        log.debug("Last.fm external image lookup failed for %s", artist_name)
        image_url = None

    set_cache(cache_key, {"url": image_url}, ttl=604800)
    return image_url


def get_external_artist_image(artist_name: str) -> bytes | None:
    """Fetch ancillary external artwork with bounded providers only.

    External related-artist cards must never depend on the MusicBrainz/Fanart
    path because MusicBrainz can block without a request timeout.  Library
    enrichment retains the richer source ordering in ``get_best_artist_image``.
    """
    image_url = _deezer_artist_image(artist_name, timeout=5)
    if not image_url:
        image_url = _lastfm_external_artist_image_url(artist_name, timeout=5)
    return download_artist_image(image_url, timeout=5) if image_url else None


def get_best_artist_image_url(artist_name: str) -> str | None:
    """Return the best external artist image URL without downloading bytes."""
    cache_key = f"artist:image_url:{artist_name.lower()}"
    cached = get_cache(cache_key, max_age_seconds=86400 * 7)
    if cached and cached.get("url"):
        return cached.get("url")

    url = get_fanart_artist_image(artist_name)
    if not url:
        url = _deezer_artist_image(artist_name)
    if not url:
        try:
            from crate.spotify import search_artist as spotify_search

            sp = spotify_search(artist_name)
            if sp and sp.get("images"):
                url = sp["images"][0].get("url") if sp["images"] else None
        except Exception:
            url = None
    if not url:
        info = get_artist_info(artist_name)
        url = info.get("image_url") if info else None

    set_cache(cache_key, {"url": url}, ttl=604800)
    return url


def get_best_artist_image(artist_name: str) -> bytes | None:
    """Try all sources to get an artist image: fanart.tv > Deezer > Spotify > Last.fm.
    Returns image bytes or None."""
    # Try fanart.tv first (best quality)
    fanart_url = get_fanart_artist_image(artist_name)
    if fanart_url:
        data = download_artist_image(fanart_url)
        if data:
            return data

    # Try Deezer (no auth, good coverage)
    deezer_url = _deezer_artist_image(artist_name)
    if deezer_url:
        data = download_artist_image(deezer_url)
        if data:
            return data

    # Try Spotify
    try:
        from crate.spotify import search_artist as spotify_search

        sp = spotify_search(artist_name)
        if sp and sp.get("images"):
            img_url = sp["images"][0].get("url") if sp["images"] else None
            if img_url:
                data = download_artist_image(img_url)
                if data:
                    return data
    except Exception:
        pass

    # Try Last.fm (only if non-placeholder)
    info = get_artist_info(artist_name)
    if info and info.get("image_url"):
        data = download_artist_image(info["image_url"])
        if data:
            return data

    return None


def get_lastfm_best_background(artist_name: str) -> bytes | None:
    """Scrape Last.fm artist images page, pick the most landscape-oriented image.
    Returns image bytes or None."""
    cache_key = f"lastfm:bg_url:{artist_name.lower()}"
    cached = get_cache(cache_key, max_age_seconds=604800)  # 7d
    if cached:
        url = cached.get("url")
        if url:
            return download_artist_image(url)
        return None

    try:
        safe_name = quote(artist_name, safe="")
        page_url = f"https://www.last.fm/music/{safe_name}/+images"
        resp = requests.get(
            page_url,
            timeout=10,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; Grooveyard/1.0)",
            },
        )
        if resp.status_code != 200:
            set_cache(cache_key, {"url": None}, ttl=604800)
            return None

        # Extract image hashes from 300x300 thumbnails
        hashes = re.findall(
            r"lastfm\.freetls\.fastly\.net/i/u/300x300/([a-f0-9]+)\.jpg",
            resp.text,
        )
        hashes = list(dict.fromkeys(hashes))  # dedupe, preserve order

        if not hashes:
            set_cache(cache_key, {"url": None}, ttl=604800)
            return None

        # Score by aspect ratio — prefer landscape (ratio > 1.3)
        best_url = None
        best_score = 0

        for img_hash in hashes[:12]:  # check up to 12 images
            url = f"https://lastfm.freetls.fastly.net/i/u/ar0/{img_hash}.jpg"
            try:
                head = requests.head(url, timeout=5, allow_redirects=True)
                if head.status_code != 200:
                    continue
                # Download to check dimensions
                img_resp = requests.get(url, timeout=10)
                if img_resp.status_code != 200 or len(img_resp.content) < 5000:
                    continue

                from io import BytesIO
                from PIL import Image

                img = Image.open(BytesIO(img_resp.content))
                w, h = img.size
                if w < 400 or h < 300:
                    continue

                ratio = w / h
                # Score: prefer landscape (1.3-2.0 ideal), penalize portrait and square
                if ratio >= 1.3:
                    score = min(ratio, 2.5) * 100 + w  # wider + higher res = better
                elif ratio >= 1.0:
                    score = ratio * 50 + w
                else:
                    score = ratio * 20  # portrait, low priority

                if score > best_score:
                    best_score = score
                    best_url = url

            except Exception:
                continue

        set_cache(cache_key, {"url": best_url}, ttl=604800)
        if best_url:
            return download_artist_image(best_url)

    except Exception:
        log.debug("Last.fm image scrape failed for %s", artist_name)

    return None
