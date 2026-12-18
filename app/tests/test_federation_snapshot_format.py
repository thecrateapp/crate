"""FED3: snapshot block format and download tokens."""

from __future__ import annotations

import base64
import gzip
import json

import pytest

from crate.federation import snapshot_format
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


def _token_parts(token: str) -> dict:
    return json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))


def _wrap(envelope: dict) -> str:
    body = json.dumps(envelope, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(body).rstrip(b"=").decode()


def test_token_mac_covers_payload_and_non_ascii_signature_is_invalid():
    token = encode_snapshot_token(
        peer_uid="p", scope_digest="s", generation_uid="g", expires_at=2000
    )
    env = _token_parts(token)
    forged = {"payload": {**env["payload"], "generation_uid": "other"}}
    forged["signature"] = env["signature"]
    with pytest.raises(SnapshotTokenInvalid):
        decode_snapshot_token(_wrap(forged), peer_uid="p", now=1000)
    for bad in ("\u00e9" * 64, "\ud800", "\ud800" * 64, "", None, 5):
        with pytest.raises(SnapshotTokenInvalid):
            decode_snapshot_token(
                _wrap({"payload": env["payload"], "signature": bad}),
                peer_uid="p",
                now=1000,
            )
    with pytest.raises(SnapshotTokenInvalid):
        decode_snapshot_token(_wrap([1]), peer_uid="p", now=1000)


def test_block_with_unicode_line_separators_round_trips():
    items = [
        {
            "entity_type": "album",
            "remote_entity_uid": "a",
            "title": "x\u2028y\u2029z\u0085w\x0b\x0c",
        },
        {"entity_type": "artist", "remote_entity_uid": "b", "title": "ok"},
    ]
    assert decode_block(encode_block(items)) == items


def test_empty_block_round_trips():
    assert decode_block(encode_block([])) == []


def test_decode_rejects_huge_int_and_deep_nesting():
    huge = '{"entity_type":"album","remote_entity_uid":"a","n":' + "9" * 5000 + "}\n"
    deep = (
        '{"entity_type":"album","remote_entity_uid":"a","n":'
        + "[" * 100000
        + "]" * 100000
        + "}\n"
    )
    for text in (huge, deep):
        with pytest.raises(SnapshotBlockRejected):
            decode_block(_gz(text))


def test_decode_rejects_non_utf8_trailing_garbage_and_truncation():
    line = b'{"entity_type":"album","remote_entity_uid":"a"}\n'
    with pytest.raises(SnapshotBlockRejected):
        decode_block(gzip.compress(line + b"\xff\n", mtime=0))
    good = encode_block(_items())
    with pytest.raises(SnapshotBlockRejected):
        decode_block(good + b"garbage")
    with pytest.raises(SnapshotBlockRejected):
        decode_block(good + good)
    with pytest.raises(SnapshotBlockRejected):
        decode_block(good[: len(good) // 2])
    with pytest.raises(SnapshotBlockRejected):
        decode_block(b"")


def test_decode_enforces_compressed_and_decoded_limits(monkeypatch):
    data = encode_block(_items())
    monkeypatch.setattr(snapshot_format, "SNAPSHOT_MAX_BLOCK_BYTES", len(data) - 1)
    with pytest.raises(SnapshotBlockRejected):
        decode_block(data)
    monkeypatch.undo()
    bomb = _gz(
        json.dumps(
            {"entity_type": "album", "remote_entity_uid": "a", "pad": "0" * 100000}
        )
        + "\n"
    )
    assert len(decode_block(bomb)) == 1
    monkeypatch.setattr(snapshot_format, "SNAPSHOT_MAX_DECODED_BYTES", 1000)
    with pytest.raises(SnapshotBlockRejected):
        decode_block(bomb)


def _signed(payload: dict) -> str:
    import hashlib
    import hmac

    from crate.federation.catalog import catalog_signing_secret

    sig = hmac.new(
        catalog_signing_secret(),
        b"snapshot:" + snapshot_format._canonical(payload),
        hashlib.sha256,
    ).hexdigest()
    return _wrap({"payload": payload, "signature": sig})


@pytest.mark.parametrize(
    "expires_at", ["abc", [1], {"a": 1}, None, float("inf"), float("nan"), "9" * 5000]
)
def test_validly_signed_token_with_hostile_fields_is_invalid(expires_at):
    payload = {
        "version": 1,
        "peer_uid": "p",
        "scope_digest": "s",
        "generation_uid": "g",
        "expires_at": expires_at,
    }
    with pytest.raises(SnapshotTokenInvalid):
        decode_snapshot_token(_signed(payload), peer_uid="p", now=1000)


@pytest.mark.parametrize("peer_uid", [["p"], 5, None, {"x": 1}])
def test_validly_signed_token_with_wrong_typed_peer_is_invalid(peer_uid):
    payload = {
        "version": 1,
        "peer_uid": peer_uid,
        "scope_digest": "s",
        "generation_uid": "g",
        "expires_at": 2000,
    }
    with pytest.raises(SnapshotTokenInvalid):
        decode_snapshot_token(_signed(payload), peer_uid="p", now=1000)
