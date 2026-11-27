"""Federation catalog snapshot block format and stateless download tokens."""

from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import json
import time
import zlib
from typing import Any

from crate.federation.catalog import catalog_signing_secret

SNAPSHOT_CONTRACT = "crate.federation.snapshot/1"
SNAPSHOT_SCHEMA_VERSION = 1
SNAPSHOT_BLOCK_ITEMS = 5000
SNAPSHOT_MAX_BLOCK_BYTES = 64 * 1024 * 1024
SNAPSHOT_TOKEN_TTL_S = 3600
SNAPSHOT_MAX_DECODED_BYTES = 256 * 1024 * 1024

_ENTITY_TYPES = frozenset({"artist", "album", "track"})


class SnapshotBlockRejected(ValueError):
    """A block is corrupt, truncated, oversized or malformed."""


class SnapshotTokenInvalid(ValueError):
    """A download token has a bad MAC, another peer, or has expired."""


class SnapshotPending(RuntimeError):
    """The owner has no ready snapshot for this scope yet."""


class SnapshotScopeChanged(RuntimeError):
    """The peer's scope no longer matches the snapshot it was bootstrapping."""


class SnapshotRetired(RuntimeError):
    """The generation was retired while it was being downloaded."""


def encode_block(items: list[dict]) -> bytes:
    lines = [
        json.dumps(item, separators=(",", ":"), ensure_ascii=False, default=str)
        for item in items
    ]
    body = "\n".join(lines) + "\n" if lines else ""
    return gzip.compress(body.encode("utf-8"), mtime=0)


def _inflate(data: bytes) -> bytes:
    if len(data) > SNAPSHOT_MAX_BLOCK_BYTES:
        raise SnapshotBlockRejected("Block exceeds the compressed size limit")
    inflater = zlib.decompressobj(wbits=31)
    out = bytearray()
    pending = data
    try:
        while True:
            out += inflater.decompress(pending, 1 << 20)
            if len(out) > SNAPSHOT_MAX_DECODED_BYTES:
                raise SnapshotBlockRejected("Block exceeds the decoded size limit")
            pending = inflater.unconsumed_tail
            if not pending:
                break
    except zlib.error as exc:
        raise SnapshotBlockRejected("Block is not valid gzip") from exc
    if not inflater.eof:
        raise SnapshotBlockRejected("Block gzip stream is truncated")
    if inflater.unused_data:
        raise SnapshotBlockRejected("Block has trailing data after gzip stream")
    return bytes(out)


def decode_block(data: bytes) -> list[dict]:
    raw = _inflate(data)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SnapshotBlockRejected("Block is not valid UTF-8") from exc
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    items: list[dict] = []
    for number, line in enumerate(lines, start=1):
        try:
            item = json.loads(line)
        except (ValueError, RecursionError) as exc:
            raise SnapshotBlockRejected(f"Line {number} is not valid JSON") from exc
        if not isinstance(item, dict):
            raise SnapshotBlockRejected(f"Line {number} is not an object")
        if item.get("entity_type") not in _ENTITY_TYPES:
            raise SnapshotBlockRejected(f"Line {number} has an unknown entity_type")
        if not str(item.get("remote_entity_uid") or ""):
            raise SnapshotBlockRejected(f"Line {number} has no remote_entity_uid")
        items.append(item)
    return items


def block_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")


def encode_snapshot_token(
    *, peer_uid: str, scope_digest: str, generation_uid: str, expires_at: int
) -> str:
    payload = {
        "version": 1,
        "peer_uid": peer_uid,
        "scope_digest": scope_digest,
        "generation_uid": generation_uid,
        "expires_at": int(expires_at),
    }
    signature = hmac.new(
        catalog_signing_secret(), b"snapshot:" + _canonical(payload), hashlib.sha256
    ).hexdigest()
    body = _canonical({"payload": payload, "signature": signature})
    return base64.urlsafe_b64encode(body).rstrip(b"=").decode("ascii")


def decode_snapshot_token(
    token: str, *, peer_uid: str, now: int | None = None
) -> dict[str, Any]:
    try:
        decoded = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        envelope = json.loads(decoded)
        payload = envelope["payload"]
        supplied = envelope.get("signature")
        if not isinstance(payload, dict) or not isinstance(supplied, str):
            raise TypeError
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise SnapshotTokenInvalid("Malformed snapshot token") from exc
    try:
        expected = hmac.new(
            catalog_signing_secret(),
            b"snapshot:" + _canonical(payload),
            hashlib.sha256,
        ).hexdigest()
    except (ValueError, TypeError, RecursionError) as exc:
        raise SnapshotTokenInvalid("Malformed snapshot token") from exc
    # A non-ASCII or lone-surrogate signature cannot match; never encode it.
    if not supplied.isascii() or not hmac.compare_digest(
        supplied.encode("ascii"), expected.encode("ascii")
    ):
        raise SnapshotTokenInvalid("Invalid snapshot token signature")
    if payload.get("version") != 1 or payload.get("peer_uid") != peer_uid:
        raise SnapshotTokenInvalid("Snapshot token belongs to another peer")
    try:
        expires_at = int(payload["expires_at"])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise SnapshotTokenInvalid("Malformed snapshot token") from exc
    if (int(time.time()) if now is None else now) >= expires_at:
        raise SnapshotTokenInvalid("Snapshot token expired")
    return {
        "peer_uid": peer_uid,
        "scope_digest": str(payload.get("scope_digest") or ""),
        "generation_uid": str(payload.get("generation_uid") or ""),
        "expires_at": expires_at,
    }


__all__ = [
    "SNAPSHOT_BLOCK_ITEMS",
    "SNAPSHOT_CONTRACT",
    "SNAPSHOT_MAX_BLOCK_BYTES",
    "SNAPSHOT_MAX_DECODED_BYTES",
    "SNAPSHOT_SCHEMA_VERSION",
    "SNAPSHOT_TOKEN_TTL_S",
    "SnapshotBlockRejected",
    "SnapshotPending",
    "SnapshotRetired",
    "SnapshotScopeChanged",
    "SnapshotTokenInvalid",
    "block_digest",
    "decode_block",
    "decode_snapshot_token",
    "encode_block",
    "encode_snapshot_token",
]
