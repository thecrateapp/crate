"""How well one artist follows another: genre, scene, era, origin and label.

Radio and Music Paths use this to prefer a step that stays in the same musical
context (Agnostic Front into a New York hardcore band of the same years) over
one that merely sounds alike. Genre is treated as one more facet, with the
largest weight. Audio similarity is not part of this score; the engines keep it
as a tiebreak among candidates that are already coherent.

The module is pure: callers load genre weights and facet profiles in batches and
pass them in.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

# Weights of each dimension in the score; they sum to 1.
DIMENSION_WEIGHTS: Mapping[str, float] = {
    "genre": 0.36,
    "scene": 0.24,
    "era": 0.16,
    "label": 0.12,
    "origin": 0.12,
}

# What a dimension contributes when either artist has no value for it. Coverage
# is partial (about 27% of artists have a scene, 35% a label), so a gap must
# rank above a known mismatch and below a known match.
UNKNOWN_MATCH = 0.30

# The most an artist with no genres and no facets at all can score against any
# other artist. Per-dimension gaps are normal (scene and label are sparse), but an
# artist with nothing known is a stranger, not a wildcard: left at UNKNOWN_MATCH
# in every dimension it would outrank a known mismatch and get chosen as a bridge.
EMPTY_PROFILE_COHERENCE = 0.15

# A weighted genre Jaccard of this value or more counts as a full genre match.
# Two artists of one scene rarely reach 1.0 because each carries extra tags.
GENRE_SATURATION = 0.55

# The most seed or endpoint artists a context compares against. A facet or genre
# endpoint can name hundreds; the closest of a few is enough to steer.
MAX_ANCHORS = 16

# How much of the previous-artist share a path gives up by its last step.
PATH_PULL = 0.6

# Closeness of two decades by distance, in decades.
_DECADE_CLOSENESS = (1.0, 0.5, 0.15)
_ERA = re.compile(r"^(\d{4})s$")


@dataclass(frozen=True)
class ArtistProfile:
    """The context of one artist: expanded genre weights and facet slugs."""

    genres: Mapping[str, float] = field(default_factory=dict)
    facets: Mapping[str, frozenset[str]] = field(default_factory=dict)

    def slugs(self, dimension: str) -> frozenset[str]:
        return self.facets.get(dimension, frozenset())


EMPTY_PROFILE = ArtistProfile()


def build_profile(
    genres: Mapping[str, float] | None,
    facet_rows: Iterable[Mapping[str, object]] | None,
) -> ArtistProfile:
    """An `ArtistProfile` from genre weights and `artist_facet_assignments` rows."""
    grouped: dict[str, set[str]] = {}
    for row in facet_rows or ():
        dimension = str(row.get("dimension") or "")
        slug = str(row.get("slug") or "")
        if dimension in DIMENSION_WEIGHTS and dimension != "genre" and slug:
            grouped.setdefault(dimension, set()).add(slug)
    return ArtistProfile(
        genres=dict(genres or {}),
        facets={dimension: frozenset(slugs) for dimension, slugs in grouped.items()},
    )


def genre_similarity(
    left: Mapping[str, float], right: Mapping[str, float]
) -> float | None:
    """Weighted Jaccard of two genre maps, saturated; None when either is empty."""
    if not left or not right:
        return None
    shared = set(left) & set(right)
    if not shared:
        return 0.0
    intersection = sum(min(left[key], right[key]) for key in shared)
    union = sum(
        max(left.get(key, 0.0), right.get(key, 0.0)) for key in set(left) | set(right)
    )
    if union <= 0:
        return 0.0
    return min(1.0, (intersection / union) / GENRE_SATURATION)


def _decade(slug: str) -> int | None:
    found = _ERA.match(slug)
    return int(found.group(1)) // 10 if found else None


def _closeness(left: int, right: int) -> float:
    gap = abs(left - right)
    return _DECADE_CLOSENESS[gap] if gap < len(_DECADE_CLOSENESS) else 0.0


def era_similarity(left: frozenset[str], right: frozenset[str]) -> float | None:
    """Overlap of two sets of decades, with partial credit for a neighbour decade.

    A band active in one decade follows a band of that decade better than one
    whose career spans four, because the shared share of years is larger.
    """
    a = sorted(d for d in map(_decade, left) if d is not None)
    b = sorted(d for d in map(_decade, right) if d is not None)
    if not a or not b:
        return None
    forward = sum(max(_closeness(x, y) for y in b) for x in a)
    backward = sum(max(_closeness(y, x) for x in a) for y in b)
    inter = (forward + backward) / 2
    union = len(a) + len(b) - inter
    return max(0.0, min(1.0, inter / union)) if union > 0 else 0.0


def _slug_similarity(left: frozenset[str], right: frozenset[str]) -> float | None:
    if not left or not right:
        return None
    return 1.0 if left & right else 0.0


def dimension_similarities(
    left: ArtistProfile, right: ArtistProfile
) -> dict[str, float | None]:
    """Per-dimension similarity in [0, 1]; None where either artist has no value."""
    return {
        "genre": genre_similarity(left.genres, right.genres),
        "scene": _slug_similarity(left.slugs("scene"), right.slugs("scene")),
        "era": era_similarity(left.slugs("era"), right.slugs("era")),
        "label": _slug_similarity(left.slugs("label"), right.slugs("label")),
        "origin": _slug_similarity(left.slugs("origin"), right.slugs("origin")),
    }


def coherence(left: ArtistProfile, right: ArtistProfile) -> float:
    """How coherent a move between two artists is, in [0, 1].

    An artist with no genres and no facets is capped at `EMPTY_PROFILE_COHERENCE`:
    nothing links it to anyone, so it cannot be a bridge.
    """
    if _is_empty(left) or _is_empty(right):
        return EMPTY_PROFILE_COHERENCE
    similarities = dimension_similarities(left, right)
    total = 0.0
    for dimension, weight in DIMENSION_WEIGHTS.items():
        value = similarities[dimension]
        total += weight * (UNKNOWN_MATCH if value is None else value)
    return total


def _is_empty(profile: ArtistProfile) -> bool:
    return not profile.genres and not any(profile.facets.values())


def spread(items: Sequence[str], limit: int) -> list[str]:
    """At most `limit` items spread evenly over `items`, in order.

    Taking the first few of a list ordered by name would anchor a station on the
    A's; an even sample keeps the anchors representative of the whole list.
    """
    if limit <= 0:
        return []
    if len(items) <= limit:
        return list(items)
    if limit == 1:
        return [items[0]]
    step = (len(items) - 1) / (limit - 1)
    return [items[round(index * step)] for index in range(limit)]


class CoherenceContext:
    """Profiles of the artists of one radio batch or path, built once and reused.

    `genre_map` maps a lowercase artist name to raw genre weights, `facet_rows` a
    lowercase name to its `artist_facet_assignments` rows, and `expand` turns raw
    genre weights into the expanded ones (ancestors and bridge genres) so related
    genres share credit. `anchors` are the seed or destination artists, capped to
    an even sample; `members` lists every artist of the seed, which all count as
    fully coherent with it.
    """

    def __init__(
        self,
        *,
        genre_map: Mapping[str, Mapping[str, float]],
        facet_rows: Mapping[str, Sequence[Mapping[str, object]]],
        anchors: Iterable[str] = (),
        expand=lambda genres: dict(genres),
        previous_share: float = 0.6,
        recent_window: int = 2,
        max_anchors: int = MAX_ANCHORS,
        facet_loader=None,
        members: Iterable[str] = (),
    ) -> None:
        self._genre_map = genre_map
        self._facet_rows = dict(facet_rows)
        self._facet_loader = facet_loader
        self._expand = expand
        self._profiles: dict[str, ArtistProfile] = {}
        self._scores: dict[tuple, float] = {}
        self._pairs: dict[tuple[str, str], float] = {}
        self._previous_share = previous_share
        self._recent_window = recent_window
        self._max_anchors = max_anchors
        self.anchors = self._cap(anchors)
        # Every artist the station is about, not only the sampled anchors: each
        # one is as close to the seed as the seed itself.
        self._members = frozenset(_key(name) for name in members if name)

    def _cap(self, names: Iterable[str]) -> tuple[str, ...]:
        keys = list(dict.fromkeys(_key(name) for name in names if name))
        return tuple(spread(keys, self._max_anchors))

    def prefetch(self, artists: Iterable[str]) -> None:
        """Load the facets of artists not seen yet with one call to the loader."""
        if self._facet_loader is None:
            return
        missing = sorted(
            {
                _key(name)
                for name in artists
                if name and _key(name) not in self._facet_rows
            }
        )
        if not missing:
            return
        loaded = self._facet_loader(missing)
        stale = False
        for name in missing:
            self._facet_rows[name] = loaded.get(name, ())
            # A profile built before its facets arrived, and every score and pair
            # derived from it, would otherwise outlive the load.
            stale = self._profiles.pop(name, None) is not None or stale
        if stale:
            self._scores.clear()
            self._pairs.clear()

    def pair(self, left: str, right: str) -> float:
        """Coherence of two artists, remembered because steps re-score the same pool."""
        a, b = sorted((_key(left), _key(right)))
        if (a, b) not in self._pairs:
            self._pairs[(a, b)] = coherence(self.profile(a), self.profile(b))
        return self._pairs[(a, b)]

    def _closest_to(self, artist: str, others: Iterable[str]) -> float | None:
        best = None
        for other in others:
            value = 1.0 if other == artist else self.pair(artist, other)
            if best is None or value > best:
                best = value
        return best

    def profile(self, artist: str) -> ArtistProfile:
        key = _key(artist)
        found = self._profiles.get(key)
        if found is None:
            found = build_profile(
                self._expand(self._genre_map.get(key, {})),
                self._facet_rows.get(key, ()),
            )
            self._profiles[key] = found
        return found

    def _recent(self, artist: str, recent_artists: Sequence[str]) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(
                name
                for name in (
                    _key(item) for item in recent_artists[-self._recent_window :]
                )
                if name and name != artist
            )
        )

    def score(self, artist: str, recent_artists: Sequence[str] = ()) -> float:
        """Coherence of `artist` with the latest artists and the anchors, in [0, 1]."""
        key = _key(artist)
        recent = self._recent(key, recent_artists)
        cache_key = (key, recent)
        if cache_key not in self._scores:
            from_anchors = (
                1.0 if key in self._members else self._closest_to(key, self.anchors)
            )
            self._scores[cache_key] = self._blend(
                self._closest_to(key, recent), from_anchors
            )
        return self._scores[cache_key]

    def score_toward(
        self,
        artist: str,
        recent_artists: Sequence[str],
        *,
        origin: Iterable[str],
        destination: Iterable[str],
        progress: float,
    ) -> float:
        """Coherence along a path: close to the last artist, drifting to the end.

        The anchor share moves from the origin artists to the destination ones as
        `progress` goes from 0 to 1, so each step is a small move that still heads
        for the destination.
        """
        key = _key(artist)
        recent = self._recent(key, recent_artists)
        origin_keys = self._cap(origin)
        destination_keys = self._cap(destination)
        share = min(1.0, max(0.0, progress))
        cache_key = (key, recent, origin_keys, destination_keys, round(share, 3))
        if cache_key not in self._scores:
            from_origin = self._closest_to(key, origin_keys)
            from_destination = self._closest_to(key, destination_keys)
            if from_origin is None:
                anchor = from_destination
            elif from_destination is None:
                anchor = from_origin
            else:
                anchor = (1.0 - share) * from_origin + share * from_destination
            # Smoothness leads early; the destination takes over as the path nears
            # it, or the path would stall among the neighbours of its origin.
            self._scores[cache_key] = self._blend(
                self._closest_to(key, recent),
                anchor,
                previous_share=self._previous_share * (1.0 - PATH_PULL * share),
            )
        return self._scores[cache_key]

    def _blend(
        self,
        from_previous: float | None,
        from_anchors: float | None,
        *,
        previous_share: float | None = None,
    ) -> float:
        if from_previous is None and from_anchors is None:
            return UNKNOWN_MATCH
        if from_previous is None:
            return from_anchors or 0.0
        if from_anchors is None:
            return from_previous
        share = self._previous_share if previous_share is None else previous_share
        return share * from_previous + (1.0 - share) * from_anchors


@dataclass
class PathCoherence:
    """A `CoherenceContext` aimed at one path segment.

    The builder sets `progress` before each step; `score` then measures a
    candidate against the last artists and the stretch of path still ahead.
    """

    context: CoherenceContext
    origin: tuple[str, ...]
    destination: tuple[str, ...]
    progress: float = 0.0

    def prefetch(self, artists: Iterable[str]) -> None:
        self.context.prefetch([*artists, *self.origin, *self.destination])

    def score(self, artist: str, recent_artists: Sequence[str]) -> float:
        return self.context.score_toward(
            artist,
            recent_artists,
            origin=self.origin,
            destination=self.destination,
            progress=self.progress,
        )


def _key(name: object) -> str:
    return str(name or "").strip().lower()


__all__ = [
    "ArtistProfile",
    "CoherenceContext",
    "PathCoherence",
    "DIMENSION_WEIGHTS",
    "EMPTY_PROFILE",
    "EMPTY_PROFILE_COHERENCE",
    "GENRE_SATURATION",
    "MAX_ANCHORS",
    "UNKNOWN_MATCH",
    "build_profile",
    "spread",
    "coherence",
    "dimension_similarities",
    "era_similarity",
    "genre_similarity",
]
