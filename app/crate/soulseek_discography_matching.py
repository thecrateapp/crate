"""Pure matching of MusicBrainz albums to Soulseek search-result folders.

Nothing here touches the network, the database or Redis, so every rule can be
unit tested and tuned from the module constants.
"""

from __future__ import annotations

import re
import unicodedata

from crate.missing import albums_similar, normalize_album_title
from crate.native_scan import DEFAULT_AUDIO_EXTENSIONS
from crate.soulseek import _group_files_by_album

MAX_CANDIDATES = 5
TRACK_MARGIN = 1
COMPILATION_MARKERS = (
    "various artists",
    "various",
    "va ",
    "v a ",
    "compilation",
    "sampler",
)
AUDIO_EXTENSIONS = tuple(DEFAULT_AUDIO_EXTENSIONS)

_DISC_FOLDER_RE = re.compile(r"^(cd|disc|disk|dvd)\s*\d+$", re.IGNORECASE)
_TRACK_MATCH_ORDER = {"exact": 2, "near": 1, "mismatch": 0}


def build_search_queries(artist: str, title: str) -> list[str]:
    """Return the Soulseek queries to try for an album, most specific first."""
    norm_artist = normalize_album_title(artist)
    norm_title = normalize_album_title(title)
    queries = []
    if norm_artist and norm_title:
        queries.append(f"{norm_artist} {norm_title}")
    if norm_title:
        queries.append(norm_title)
    return queries


def quality_rank(format: str | None, bit_depth: int | None) -> int:
    """Rank a local file format: FLAC 24 bit 3, other FLAC 2, other known 1, unknown 0."""
    fmt = (format or "").strip().lower().lstrip(".")
    if not fmt:
        return 0
    if fmt == "flac":
        return 3 if (bit_depth or 0) >= 24 else 2
    return 1


def candidate_quality_rank(quality: str) -> int:
    """Rank a quality label produced by ``soulseek._detect_quality``."""
    q = (quality or "").strip().lower()
    if q.startswith("flac"):
        match = re.match(r"flac\s+(\d+)", q)
        return 3 if match and int(match.group(1)) >= 24 else 2
    if q.startswith("mp3"):
        return 1
    return 0


def _split_folder(folder: str) -> tuple[str, str]:
    """Split a folder path into (parent, last component), keeping the parent's separators."""
    index = max(folder.rfind("\\"), folder.rfind("/"))
    if index < 0:
        return "", folder
    return folder[:index], folder[index + 1 :]


def _row_folder(row: dict) -> str:
    folder = row.get("folder")
    if folder:
        return str(folder)
    files = row.get("files") or []
    if files:
        return _split_folder(str(files[0].get("filename", "")))[0]
    return ""


def merge_multidisc_rows(rows: list[dict]) -> list[dict]:
    """Fuse ``CD1``/``CD2``-style sibling folders of one peer into the parent folder."""
    merged: dict[tuple[str, str], dict] = {}
    output: list[dict] = []
    for row in rows:
        folder = _row_folder(row)
        parent, name = _split_folder(folder)
        if not parent or not _DISC_FOLDER_RE.match(name.strip()):
            output.append(row)
            continue
        key = (row.get("username", ""), parent.replace("\\", "/").lower())
        target = merged.get(key)
        if target is None:
            parsed = _group_files_by_album([{"filename": parent + "/_"}])[0]
            target = {
                **row,
                "folder": parent,
                "album": parsed["album"],
                "artist": parsed["artist"],
                "files": list(row.get("files") or []),
            }
            merged[key] = target
            output.append(target)
            continue
        target["files"].extend(row.get("files") or [])
        target["freeSlot"] = bool(target.get("freeSlot")) and bool(row.get("freeSlot"))
        target["speed"] = min(target.get("speed") or 0, row.get("speed") or 0)
        if candidate_quality_rank(row.get("quality", "")) < candidate_quality_rank(
            target.get("quality", "")
        ):
            target["quality"] = row.get("quality", "")
    for target in merged.values():
        target["files"].sort(key=lambda f: f.get("filename", ""))
        target["totalSize"] = sum(f.get("size", 0) or 0 for f in target["files"])
    return output


def _is_audio(file: dict) -> bool:
    ext = str(file.get("extension") or "").lower().lstrip(".")
    if not ext:
        name = str(file.get("filename", ""))
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return ext in AUDIO_EXTENSIONS


_SEPARATOR_CHARS = "-\u2013_"
# An artist/album boundary is a hyphen or en dash with a space (or an
# underscore standing for one) on both sides: an unspaced hyphen is part of the
# name, so "Jay" never matches "Jay-Z" and "Low" never matches "Low-Roar".
_SPACED_SEPARATOR_RE = re.compile(r"[\s_]+[-\u2013]+[\s_]+")
_YEAR_PREFIX_RE = re.compile(
    r"^\s*(?:\[\s*\d{4}\s*\]|\(\s*\d{4}\s*\)|\d{4})\s*(?:[-\u2013_.]\s*)?"
)
_TAG_PREFIX_RE = re.compile(r"^\s*\[[^\]]*\]\s*")
_BRACKET_GROUP_RE = re.compile(r"\s*(?:\([^)]*\)|\[[^\]]*\])")


def _words(value: str) -> str:
    """Lowercase, strip diacritics, turn non-alphanumerics into single spaces."""
    decomposed = unicodedata.normalize("NFKD", value)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", stripped.lower()).split())


def _name_key(value: str) -> str:
    """Normalise an artist name: ``_words`` plus a leading or trailing ``the``."""
    text = re.sub(r",\s*the\s*$", "", value.strip(), flags=re.IGNORECASE)
    words = _words(text)
    if words.startswith("the "):
        words = words[4:]
    return words


def _name_matches(candidate: str, norm_artist: str) -> bool:
    key = _name_key(candidate)
    if not key or not norm_artist:
        return False
    return key == norm_artist or key.replace(" ", "") == norm_artist.replace(" ", "")


def _strip_prefixes(value: str) -> str:
    value = _YEAR_PREFIX_RE.sub("", value, count=1)
    return _TAG_PREFIX_RE.sub("", value, count=1)


def _starts_with_artist(value: str, norm_artist: str) -> str | None:
    """Return the text after ``<artist> - ``, or None when it is absent.

    Only a spaced separator counts (see ``_SPACED_SEPARATOR_RE``).
    """
    for match in _SPACED_SEPARATOR_RE.finditer(value):
        if _name_matches(value[: match.start()], norm_artist):
            return value[match.end() :].lstrip(f" {_SEPARATOR_CHARS}")
    return None


def _has_marker(words: str, marker: str) -> bool:
    return f" {marker.strip()} " in f" {words} "


def _artist_in_path(folder: str, norm_artist: str) -> bool:
    """True when a folder component is the artist or starts with ``<artist> -``.

    A bare space after the artist is not enough (``Low Roar`` is not ``Low``);
    ``albums_similar`` is not used for the same reason.
    """
    if not norm_artist:
        return False
    for component in re.split(r"[\\/]+", folder):
        bare = _BRACKET_GROUP_RE.sub("", component)
        for text in (bare, _strip_prefixes(bare)):
            if _name_matches(text, norm_artist):
                return True
            if _starts_with_artist(text, norm_artist) is not None:
                return True
    return False


def _album_key(raw_album: str, norm_artist: str) -> str:
    """Normalise a folder's album name, dropping year, tags and an ``<artist> -`` prefix."""
    text = _strip_prefixes(raw_album)
    rest = _starts_with_artist(text, norm_artist)
    if rest is not None:
        text = _strip_prefixes(rest)
    return _words(_BRACKET_GROUP_RE.sub("", text))


def _expected_track_count(audio_count: int, editions: list[int]) -> int:
    if not editions:
        return 0
    not_above = [n for n in editions if n <= audio_count]
    return max(not_above) if not_above else min(editions)


def cannot_complete(audio_count: int, expected: int) -> bool:
    """True when the download worker would demand more tracks than the folder has.

    Mirrors ``_required_tracks`` of the batch download: it requires
    ``expected_track_count`` when set, else every audio file of the folder. Such
    a candidate downloads in full and is still set aside as incomplete.
    """
    return expected > 0 and expected > audio_count


def _track_match(audio_count: int, expected: int, editions: list[int]) -> str:
    if not editions:
        return "mismatch"
    if audio_count in editions:
        return "exact"
    if expected <= audio_count and audio_count == expected + TRACK_MARGIN:
        return "near"
    return "mismatch"


def match_candidates(
    rows: list[dict],
    *,
    artist: str,
    title: str,
    edition_track_counts: list[int],
    min_quality_rank: int = 0,
) -> dict:
    """Pick up to ``MAX_CANDIDATES`` folders for an album and classify the outcome."""
    norm_artist = _name_key(artist)
    norm_title = _words(_BRACKET_GROUP_RE.sub("", title))
    editions = sorted({int(n) for n in edition_track_counts if n and int(n) > 0})
    candidates: list[dict] = []

    for row in merge_multidisc_rows(rows):
        quality = row.get("quality", "")
        rank = candidate_quality_rank(quality)
        if min_quality_rank > 0 and rank <= min_quality_rank:
            continue

        folder = _row_folder(row)
        path_words = _words(folder)
        if not _artist_in_path(folder, norm_artist):
            continue

        if any(
            _has_marker(path_words, marker)
            and not _has_marker(_words(artist), marker)
            and not _has_marker(_words(title), marker)
            for marker in COMPILATION_MARKERS
        ):
            continue

        norm_album = _album_key(str(row.get("album", "")), norm_artist)
        if not albums_similar(norm_title, norm_album):
            continue

        audio_files = [
            {"filename": f.get("filename", ""), "size": f.get("size", 0)}
            for f in row.get("files") or []
            if _is_audio(f)
        ]
        if not audio_files:
            continue
        audio_count = len(audio_files)
        expected = _expected_track_count(audio_count, editions)
        candidates.append(
            {
                "username": row.get("username", ""),
                "folder": folder,
                "files": audio_files,
                "audio_count": audio_count,
                "expected_track_count": expected,
                "quality": quality,
                "quality_rank": rank,
                "track_match": _track_match(audio_count, expected, editions),
                "cannot_complete": cannot_complete(audio_count, expected),
                "name_match": "exact" if norm_title == norm_album else "similar",
                "free_slot": bool(row.get("freeSlot")),
                "speed": row.get("speed") or 0,
            }
        )

    candidates.sort(
        key=lambda c: (
            c["quality_rank"],
            _TRACK_MATCH_ORDER[c["track_match"]],
            c["free_slot"],
            c["speed"],
        ),
        reverse=True,
    )
    candidates = candidates[:MAX_CANDIDATES]
    if not candidates:
        return {"status": "not_found", "candidates": []}
    first = candidates[0]
    found = first["track_match"] != "mismatch" and first["name_match"] == "exact"
    return {"status": "found" if found else "doubtful", "candidates": candidates}


def spread_candidates_across_peers(items: list[dict]) -> dict[int, int]:
    """Choose a candidate index per item, balancing load across peers.

    Each item is ``{"id": int, "status": str, "candidates": [...]}`` (``item_id``
    is accepted in place of ``id``). Only ``found`` and ``doubtful`` items are
    assigned. Candidates equivalent to the first (same quality rank and track
    match, both with a free slot) compete; the least-used peer wins, ties go to
    the earliest.
    """
    usage: dict[str, int] = {}
    chosen: dict[int, int] = {}
    for item in items:
        if item.get("status") not in ("found", "doubtful"):
            continue
        candidates = item.get("candidates") or []
        if not candidates:
            continue
        item_id = item["id"] if "id" in item else item["item_id"]
        first = candidates[0]
        pick = 0
        if first.get("free_slot"):
            pick = min(
                (
                    idx
                    for idx, cand in enumerate(candidates)
                    if cand.get("free_slot")
                    and cand.get("quality_rank") == first.get("quality_rank")
                    and cand.get("track_match") == first.get("track_match")
                ),
                key=lambda idx: (usage.get(candidates[idx]["username"], 0), idx),
            )
        chosen[item_id] = pick
        username = candidates[pick]["username"]
        usage[username] = usage.get(username, 0) + 1
    return chosen


def batch_download_quota(sem_max: int, manual_active: int) -> int:
    """How many downloads batches may hold at once under the download semaphore."""
    if sem_max >= 2:
        return sem_max - 1
    if sem_max == 1:
        return 1 if manual_active == 0 else 0
    return 0
