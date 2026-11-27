"""FED3: snapshot block format and download tokens."""

from __future__ import annotations

import gzip
import json

import pytest

from crate.federation.snapshot_format import (
    SnapshotBlockRejected,
    SnapshotTokenInvalid,
    block_digest,
    decode_block,
    encode_block,
    encode_snapshot_token,
    decode_snapshot_token,
)


def _items() -> list[dict]:
    return [
        {"entity_type": "album", "remote_entity_uid": "a-1", "title": "Étoile"},
        {"entity_type": "track", "remote_entity_uid": "t-1", "title": "x"},
    ]


def test_block_round_trip_and_digest():
    items = _items()
    data = encode_block(items)
    assert decode_block(data) == items
    assert block_digest(data) == block_digest(encode_block(items))
    assert len(block_digest(data)) == 64
    assert "Étoile" in gzip.decompress(data).decode("utf-8")


def _gz(text: str) -> bytes:
    return gzip.compress(text.encode("utf-8"), mtime=0)


@pytest.mark.parametrize(
    "data",
    [
        b"not gzip at all",
        gzip.compress(b"x" * 100)[:-8],
        _gz("{bad json\n"),
        _gz("[1,2]\n"),
        _gz(json.dumps({"entity_type": "playlist", "remote_entity_uid": "u"}) + "\n"),
        _gz(json.dumps({"entity_type": "album", "remote_entity_uid": ""}) + "\n"),
        _gz(json.dumps({"entity_type": "album"}) + "\n"),
    ],
)
def test_decode_rejects_corrupt_gzip_bad_json_and_bad_rows(data):
    with pytest.raises(SnapshotBlockRejected):
        decode_block(data)


def test_token_rejects_other_peer_tampering_and_expiry():
    token = encode_snapshot_token(
        peer_uid="peer-1", scope_digest="s", generation_uid="g", expires_at=2000
    )
    claims = decode_snapshot_token(token, peer_uid="peer-1", now=1000)
    assert claims["scope_digest"] == "s"
    assert claims["generation_uid"] == "g"
    assert claims["expires_at"] == 2000
    with pytest.raises(SnapshotTokenInvalid):
        decode_snapshot_token(token, peer_uid="peer-2", now=1000)
    with pytest.raises(SnapshotTokenInvalid):
        decode_snapshot_token(token, peer_uid="peer-1", now=2000)
    with pytest.raises(SnapshotTokenInvalid):
        decode_snapshot_token(token[:-2] + "AA", peer_uid="peer-1", now=1000)
    with pytest.raises(SnapshotTokenInvalid):
        decode_snapshot_token("garbage", peer_uid="peer-1", now=1000)
