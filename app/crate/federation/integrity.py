"""Bucket digest primitives for federation catalogue integrity (FED7).

Owner and receiver hash key-stable buckets of the replicated catalogue and
compare them to find the buckets that differ. This module is pure: no database
and no I/O.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta
from typing import Any

INTEGRITY_CONTRACT = "crate.federation.integrity/1"
BUCKET_TARGET_ITEMS = 128
MAX_PREFIX_LEN = 4
LINE_DIGEST_BYTES = 16
BUCKET_DIGEST_HEX = 32
DIGEST_SET_MAX_AGE = timedelta(hours=1)
INTEGRITY_CHECK_INTERVAL = timedelta(hours=24)
INTEGRITY_RETRY_SOON = timedelta(minutes=10)
INTEGRITY_RETRY_FAILED = timedelta(hours=1)
INTEGRITY_MAX_REPAIR_BUCKETS = 256
INTEGRITY_BUCKETS_PER_REQUEST = 16
MAX_BUCKET_RESPONSE_ITEMS = 4096
# Ruling P8: the over-cap ``pending`` result seen on this many different set
# watermarks in a row queues the full bootstrap anyway.
INTEGRITY_OVERCAP_ESCALATION = 3
# Ruling P11: a peer never checked is due in a daily window that opens at its
# own offset, so receivers do not all run their first check at once.
FIRST_CHECK_WINDOW = timedelta(hours=12)

_SEP = "\x1f"
_BUCKET_RE = re.compile(r"^(artist|album|track):[0-9a-f]{1,4}$")


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _number(value: Any) -> str:
    return "" if value is None else str(int(value))


def fingerprint_line(
    *,
    entity_type: str,
    uid: str,
    title: Any,
    artist: Any,
    album: Any,
    year: Any,
    track_number: Any,
    disc_number: Any,
) -> bytes:
    """Return the canonical fingerprint of one live catalogue row."""
    fields = (
        entity_type,
        uid,
        str(title or ""),
        _text(artist),
        _text(album),
        _text(year),
        _number(track_number),
        _number(disc_number),
    )
    return _SEP.join(fields).encode("utf-8")


def choose_prefix_len(count: int) -> int:
    """Smallest prefix length whose 16**L buckets hold ``count`` at the target size."""
    for length in range(1, MAX_PREFIX_LEN + 1):
        if count <= BUCKET_TARGET_ITEMS * 16**length:
            return length
    return MAX_PREFIX_LEN


def first_check_offset(node_uid: str, salt: str = "") -> timedelta:
    """Deterministic offset in [0, 24 h) of a peer's first integrity check.

    Derived from the peer's node uid; ``salt`` (the checking node's uid)
    spreads the receivers of one owner as well.
    """
    seed = f"{salt}/{node_uid}".encode()
    seconds = int.from_bytes(hashlib.sha256(seed).digest()[:8], "big") % 86_400
    return timedelta(seconds=seconds)


def first_check_due(node_uid: str, now: datetime, salt: str = "") -> bool:
    """Whether a never-checked peer is due at ``now``.

    Due inside the ``FIRST_CHECK_WINDOW`` that opens each UTC day at the
    peer's ``first_check_offset``: long enough that a periodic sync always
    lands in it, so the first check waits at most a day.
    """
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    now = now.astimezone(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    opened = day_start + first_check_offset(node_uid, salt)
    since = (now - opened) % timedelta(days=1)
    return since < FIRST_CHECK_WINDOW


def bucket_id(entity_type: str, uid: str, prefix_len: int) -> str:
    return f"{entity_type}:{uid[:prefix_len]}"


def parse_bucket_id(value: str) -> tuple[str, str]:
    if not isinstance(value, str) or not _BUCKET_RE.fullmatch(value):
        raise ValueError(f"invalid bucket id: {value!r}")
    entity_type, prefix = value.split(":", 1)
    return entity_type, prefix


def _canonical_uuid(hex32: str) -> str:
    return f"{hex32[:8]}-{hex32[8:12]}-{hex32[12:16]}-{hex32[16:20]}-{hex32[20:]}"


def bucket_uid_bounds(prefix: str) -> tuple[str, str | None]:
    """Inclusive lower and exclusive upper canonical UUID strings for a prefix."""
    width = 32
    lower = int(prefix, 16) << (4 * (width - len(prefix)))
    upper = lower + (1 << (4 * (width - len(prefix))))
    upper_text = None if upper >= 1 << (4 * width) else _canonical_uuid(f"{upper:032x}")
    return _canonical_uuid(f"{lower:032x}"), upper_text


class DigestCollector:
    """Streams rows in ascending (entity_type, uid) order into bucket digests.

    Stores only the uid prefixes and 16-byte line digests per type.
    """

    def __init__(self) -> None:
        self._rows: dict[str, list[tuple[str, bytes]]] = {}
        self._last: tuple[str, str] | None = None

    def add(self, entity_type: str, uid: str, **fields: Any) -> None:
        key = (entity_type, uid)
        if self._last is not None and key <= self._last:
            raise ValueError(
                f"rows must be strictly increasing: {key!r} after {self._last!r}"
            )
        self._last = key
        line = fingerprint_line(entity_type=entity_type, uid=uid, **fields)
        digest = hashlib.sha256(line).digest()[:LINE_DIGEST_BYTES]
        self._rows.setdefault(entity_type, []).append((uid[:MAX_PREFIX_LEN], digest))

    def counts(self) -> dict[str, int]:
        return {entity_type: len(rows) for entity_type, rows in self._rows.items()}

    def finish(
        self, prefix_lens: dict[str, int] | None = None
    ) -> tuple[dict[str, int], dict[str, str]]:
        lens: dict[str, int] = {}
        buckets: dict[str, str] = {}
        for entity_type, rows in self._rows.items():
            if not rows:
                continue
            length = (prefix_lens or {}).get(entity_type) or choose_prefix_len(
                len(rows)
            )
            lens[entity_type] = length
            current: str | None = None
            hasher = hashlib.sha256()
            for prefix, digest in rows:
                key = prefix[:length]
                if key != current:
                    if current is not None:
                        buckets[f"{entity_type}:{current}"] = hasher.hexdigest()[
                            :BUCKET_DIGEST_HEX
                        ]
                    current = key
                    hasher = hashlib.sha256()
                hasher.update(digest)
            if current is not None:
                buckets[f"{entity_type}:{current}"] = hasher.hexdigest()[
                    :BUCKET_DIGEST_HEX
                ]
        return lens, buckets
