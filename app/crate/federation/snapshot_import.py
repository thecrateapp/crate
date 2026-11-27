"""Receiver-side snapshot block download (FED3).

``download_block`` fetches one block of a peer's snapshot generation over a
signed request and returns its bytes only after their size and SHA-256 match
the manifest. It never writes: callers decode the bytes (``decode_block``) and
hand the items to ``apply_snapshot_block``, so a corrupt, truncated, oversized
or malformed block is rejected before any database write.
"""

from __future__ import annotations

import json
from urllib.parse import quote

import httpx

from crate.federation.client import SignedFederationClient, get_shared_client
from crate.federation.snapshot_format import (
    SNAPSHOT_MAX_BLOCK_BYTES,
    SnapshotBlockRejected,
    SnapshotRetired,
    SnapshotScopeChanged,
    block_digest,
)

BLOCK_TIMEOUT = httpx.Timeout(60.0, connect=10.0)
_GONE_BODY_LIMIT = 64 * 1024
_GONE_CODES: dict[str, type[RuntimeError]] = {
    "snapshot_scope_changed": SnapshotScopeChanged,
    "snapshot_retired": SnapshotRetired,
}


def _block_client(peer: dict, local_node: dict) -> SignedFederationClient:
    return SignedFederationClient(
        base_url=str(peer["api_base_url"]),
        node_id=str(local_node["node_uid"]),
        key_id=str(local_node["active_key_id"]),
        private_key_ref=str(local_node["private_key_ref"]),
        timeout=BLOCK_TIMEOUT,
        client=get_shared_client(BLOCK_TIMEOUT),
    )


def _raise_gone(response: httpx.Response) -> None:
    """Map a 410 ``{"code": ...}`` body; anything else is an HTTP error."""
    body = bytearray()
    for chunk in response.iter_bytes():
        body += chunk
        if len(body) > _GONE_BODY_LIMIT:
            break
    try:
        payload = json.loads(bytes(body[:_GONE_BODY_LIMIT]))
    except (ValueError, RecursionError):
        payload = None
    code = payload.get("code") if isinstance(payload, dict) else None
    error = _GONE_CODES.get(str(code)) if code else None
    if error is not None:
        message = payload.get("message") if isinstance(payload, dict) else None
        raise error(str(message or code))
    response.raise_for_status()


def download_block(
    peer: dict, local_node: dict, block: dict, *, generation_uid: str
) -> bytes:
    """Download one snapshot block and return it once size and digest match.

    Reading stops as soon as the body exceeds the manifest's ``bytes`` (never
    more than ``SNAPSHOT_MAX_BLOCK_BYTES``). Raises ``SnapshotBlockRejected`` on
    a size or digest mismatch, ``SnapshotScopeChanged`` / ``SnapshotRetired``
    for a 410 with that code, and ``httpx.HTTPStatusError`` for any other
    non-2xx answer (403 ``invalid_snapshot_token`` included).
    """
    expected = int(block["bytes"])
    if expected < 0 or expected > SNAPSHOT_MAX_BLOCK_BYTES:
        raise SnapshotBlockRejected(
            f"Manifest declares block {block['index']} at {expected} bytes, "
            "outside the block size limit"
        )
    # expected <= SNAPSHOT_MAX_BLOCK_BYTES, so this also caps the read there.
    limit = expected
    path = (
        "/api/federation/v1/catalog/snapshot/blocks/"
        f"{quote(str(generation_uid), safe='')}/{int(block['index'])}"
        f"?token={quote(str(block['token']), safe='')}"
    )
    data = bytearray()
    with _block_client(peer, local_node) as client, client.stream(path) as response:
        if response.status_code == 410:
            _raise_gone(response)
        response.raise_for_status()
        for chunk in response.iter_bytes():
            data += chunk
            if len(data) > limit:
                raise SnapshotBlockRejected(
                    f"Block {block['index']} is larger than the manifest declares"
                )
    if len(data) != expected:
        raise SnapshotBlockRejected(
            f"Block {block['index']} is truncated ({len(data)} of {expected} bytes)"
        )
    if block_digest(bytes(data)) != str(block["sha256"]):
        raise SnapshotBlockRejected(f"Block {block['index']} checksum mismatch")
    return bytes(data)


__all__ = ["BLOCK_TIMEOUT", "download_block"]
