from __future__ import annotations

import pytest
from fastapi import HTTPException
from tests.federation_policy_stubs import patch_sync_policy_from_router_stubs


def test_catalog_cursor_is_peer_bound_and_tamper_evident(monkeypatch):
    from crate.federation import catalog

    monkeypatch.setenv(
        "CRATE_FEDERATION_CURSOR_SECRET", "test-secret-at-least-32-bytes-long"
    )
    cursor = catalog.encode_catalog_cursor(
        peer_uid="peer-a",
        mode="delta",
        position={"sequence": 42},
    )

    assert catalog.decode_catalog_cursor(cursor, peer_uid="peer-a") == {
        "version": 1,
        "mode": "delta",
        "position": {"sequence": 42},
    }
    with pytest.raises(catalog.InvalidCatalogCursor):
        catalog.decode_catalog_cursor(cursor, peer_uid="peer-b")
    with pytest.raises(catalog.InvalidCatalogCursor):
        catalog.decode_catalog_cursor(
            cursor[:-1] + ("A" if cursor[-1] != "A" else "B"), peer_uid="peer-a"
        )


def test_catalog_cursor_rejects_unknown_schema(monkeypatch):
    from crate.federation import catalog

    monkeypatch.setenv(
        "CRATE_FEDERATION_CURSOR_SECRET", "test-secret-at-least-32-bytes-long"
    )
    cursor = catalog.encode_catalog_cursor(
        peer_uid="peer-a",
        mode="snapshot",
        position={"entity_type": "album", "entity_uid": "x"},
    )
    raw = catalog._decode_cursor_envelope(cursor)
    raw["payload"]["version"] = 99
    bad = catalog._encode_cursor_envelope(raw)

    with pytest.raises(catalog.InvalidCatalogCursor):
        catalog.decode_catalog_cursor(bad, peer_uid="peer-a")


def test_snapshot_manifest_uses_keyset_cursor_and_high_water_mark(monkeypatch):
    import asyncio

    from crate.api import federation

    async def peer(_request):
        return {"node_uid": "peer-a"}

    monkeypatch.setenv(
        "CRATE_FEDERATION_CURSOR_SECRET", "test-secret-at-least-32-bytes-long"
    )
    monkeypatch.setattr(federation, "_require_signed_node_request", peer)
    monkeypatch.setattr(federation, "catalog_share_policy", dict)
    monkeypatch.setattr(
        federation,
        "peer_sync_policy",
        lambda _peer: (
            federation.catalog_policy_for_grant({}, None, include_genres=False),
            False,
        ),
    )
    monkeypatch.setattr(
        federation,
        "_catalog_manifest_snapshot",
        lambda _policy: {
            "revision": "sha256:snapshot",
            "total_items": 2,
            "snapshot_sequence": 17,
        },
    )
    seen: list[tuple[str, str]] = []

    def items(
        *, after_entity_type, after_entity_uid, page_size, include_genres, policy=None
    ):
        del page_size, include_genres, policy
        seen.append((after_entity_type, after_entity_uid))
        if not after_entity_uid:
            return [
                {
                    "entity_type": "artist",
                    "remote_entity_uid": "artist-1",
                    "title": "High Vis",
                }
            ]
        return []

    def compatibility_items(*, page, page_size, include_genres, policy=None):
        del page
        return items(
            after_entity_type="",
            after_entity_uid="",
            page_size=page_size,
            include_genres=include_genres,
            policy=policy,
        )

    monkeypatch.setattr(federation, "_catalog_manifest_items", compatibility_items)
    monkeypatch.setattr(federation, "_catalog_manifest_items_after", items)

    first = asyncio.run(federation.catalog_manifest(object(), page_size=1))
    second = asyncio.run(
        federation.catalog_manifest(object(), cursor=first["next_cursor"], page_size=1)
    )

    assert first["snapshot_cursor"]
    assert first["has_more"] is True
    assert second["snapshot_cursor"] == first["snapshot_cursor"]
    assert seen == [("", ""), ("artist", "artist-1")]


def test_delta_returns_full_tombstones_and_rejects_expired_cursor(monkeypatch):
    import asyncio

    from crate.api import federation
    from crate.federation.catalog import encode_catalog_cursor
    from crate.federation.catalog_scope import catalog_scope_digest

    async def peer(_request):
        return {"node_uid": "peer-a"}

    monkeypatch.setenv(
        "CRATE_FEDERATION_CURSOR_SECRET", "test-secret-at-least-32-bytes-long"
    )
    monkeypatch.setattr(federation, "_require_signed_node_request", peer)
    monkeypatch.setattr(federation, "_require_capability", lambda *_args: None)
    monkeypatch.setattr(federation, "_peer_has_capability", lambda *_args: False)
    monkeypatch.setattr(federation, "catalog_share_policy", dict)
    monkeypatch.setattr(federation, "_catalog_summary_descriptor", lambda _peer: None)
    monkeypatch.setattr(federation, "catalog_retention_floor", lambda: 10)
    patch_sync_policy_from_router_stubs(monkeypatch, federation)
    monkeypatch.setattr(federation, "catalog_high_water_mark", lambda: 12)
    monkeypatch.setattr(
        federation,
        "list_catalog_changes",
        lambda **_kwargs: [
            {
                "sequence": 11,
                "entity_type": "track",
                "entity_uid": "track-1",
                "operation": "delete",
                "payload_revision": "sha256:deleted",
                "payload_json": {"deleted": True},
            }
        ],
    )
    digest = catalog_scope_digest(
        federation.catalog_policy_for_grant({}, None, include_genres=False)
    )
    cursor = encode_catalog_cursor(
        peer_uid="peer-a",
        mode="delta",
        position={"sequence": 10, "policy_digest": digest},
    )

    response = asyncio.run(federation.catalog_delta(object(), cursor=cursor, limit=50))

    assert response["items"][0]["operation"] == "delete"
    assert response["items"][0]["payload"]["deleted"] is True

    expired = encode_catalog_cursor(
        peer_uid="peer-a",
        mode="delta",
        position={"sequence": 1, "policy_digest": digest},
    )
    with pytest.raises(HTTPException) as exc:
        asyncio.run(federation.catalog_delta(object(), cursor=expired, limit=50))
    assert exc.value.status_code == 410
    assert exc.value.detail["code"] == "full_sync_required"


def test_delta_scope_comes_from_peer_sync_policy(monkeypatch):
    """R18: /catalog/delta binds its cursor to the same scope the manifest and
    the snapshot manifest use, so a snapshot catch-up never answers 410."""
    import asyncio

    from crate.api import federation
    from crate.federation.catalog import decode_catalog_cursor, encode_catalog_cursor
    from crate.federation.catalog_scope import catalog_scope_digest

    async def peer(_request):
        return {"node_uid": "peer-a"}

    policy = federation.catalog_policy_for_grant(
        {"catalog_filter": {"deny_entity_uids": ["x"]}}, None, include_genres=False
    )

    def must_not_authorize(*_args, **_kwargs):
        raise AssertionError("an allowed delta must not build its policy inline")

    monkeypatch.setenv(
        "CRATE_FEDERATION_CURSOR_SECRET", "test-secret-at-least-32-bytes-long"
    )
    monkeypatch.setattr(federation, "_require_signed_node_request", peer)
    monkeypatch.setattr(federation, "_require_capability", must_not_authorize)
    monkeypatch.setattr(federation, "_peer_has_capability", must_not_authorize)
    monkeypatch.setattr(federation, "peer_sync_policy", lambda _peer: (policy, False))
    monkeypatch.setattr(federation, "_catalog_summary_descriptor", lambda _peer: None)
    monkeypatch.setattr(federation, "catalog_retention_floor", lambda: 0)
    monkeypatch.setattr(federation, "catalog_high_water_mark", lambda: 5)
    monkeypatch.setattr(federation, "list_catalog_changes", lambda **_kwargs: [])
    cursor = encode_catalog_cursor(
        peer_uid="peer-a",
        mode="delta",
        position={"sequence": 1, "policy_digest": catalog_scope_digest(policy)},
    )

    response = asyncio.run(federation.catalog_delta(object(), cursor=cursor, limit=10))

    decoded = decode_catalog_cursor(response["next_cursor"], peer_uid="peer-a")
    assert decoded["position"]["policy_digest"] == catalog_scope_digest(policy)


def test_delta_denial_raises_the_audited_403(monkeypatch):
    import asyncio

    from crate.api import federation

    async def peer(_request):
        return {"node_uid": "peer-a"}

    audited: list[str] = []

    def deny(_peer, capability, **_kwargs):
        audited.append(capability)
        raise HTTPException(status_code=403, detail="capability_denied")

    monkeypatch.setattr(federation, "_require_signed_node_request", peer)
    monkeypatch.setattr(federation, "peer_sync_policy", lambda _peer: None)
    monkeypatch.setattr(federation, "_require_capability", deny)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(federation.catalog_delta(object(), cursor="", limit=10))
    assert exc.value.status_code == 403
    assert audited == ["catalog.sync"]


def test_delta_cursor_without_policy_digest_requires_full_sync(monkeypatch):
    """A delta cursor minted without a scope digest cannot prove its scope is
    unchanged, so it is treated exactly like a digest mismatch."""
    import asyncio

    from crate.api import federation
    from crate.federation.catalog import encode_catalog_cursor

    async def peer(_request):
        return {"node_uid": "peer-a"}

    monkeypatch.setenv(
        "CRATE_FEDERATION_CURSOR_SECRET", "test-secret-at-least-32-bytes-long"
    )
    monkeypatch.setattr(federation, "_require_signed_node_request", peer)
    monkeypatch.setattr(federation, "_require_capability", lambda *_args: None)
    monkeypatch.setattr(federation, "_peer_has_capability", lambda *_args: False)
    monkeypatch.setattr(federation, "catalog_share_policy", dict)
    monkeypatch.setattr(federation, "_catalog_summary_descriptor", lambda _peer: None)
    monkeypatch.setattr(federation, "catalog_retention_floor", lambda: 0)
    patch_sync_policy_from_router_stubs(monkeypatch, federation)
    monkeypatch.setattr(federation, "catalog_high_water_mark", lambda: 12)
    monkeypatch.setattr(federation, "list_catalog_changes", lambda **_kwargs: [])
    cursor = encode_catalog_cursor(
        peer_uid="peer-a", mode="delta", position={"sequence": 5}
    )

    with pytest.raises(HTTPException) as exc:
        asyncio.run(federation.catalog_delta(object(), cursor=cursor, limit=50))

    assert exc.value.status_code == 410
    assert exc.value.detail["code"] == "full_sync_required"
