from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import pytest

from crate.federation import catalog_scope
from crate.federation.catalog_items import shape_manifest_item

PEER_UID = "11111111-1111-4111-8111-111111111111"
UPDATED = datetime(2026, 11, 20, tzinfo=UTC)


def _peer(**overrides):
    return {
        "node_uid": PEER_UID,
        "trust_state": "approved",
        "disabled_at": None,
        **overrides,
    }


def _grant(capability: str, **constraints):
    return {
        "grant_uid": str(uuid.uuid5(uuid.NAMESPACE_DNS, capability)),
        "node_uid": PEER_UID,
        "subject_selector": f"peer_users:{PEER_UID}",
        "capabilities_json": [capability],
        "constraints_json": constraints,
        "constraints_version": 1,
        "policy_revision": 3,
        "priority": 0,
        "valid_from": datetime(2026, 1, 1, tzinfo=UTC),
        "valid_until": None,
        "revoked_at": None,
        "disabled_at": None,
    }


def _patch_peer(monkeypatch, grants, policy=None):
    monkeypatch.setattr(
        catalog_scope.repo, "get_local_node", lambda: {"policy_json": policy or {}}
    )
    monkeypatch.setattr(catalog_scope.repo, "get_peer_grants", lambda _uid: grants)


def _rows():
    return [
        {
            "entity_type": "album",
            "remote_entity_uid": "album-1",
            "title": "Live at Home",
            "release_group_primary_type": "Album",
            "release_group_secondary_types": ["Live"],
            "genres_json": '["Post-Punk; Dark Wave", {"raw_label": "Shoegaze"}]',
            "genre": "post-punk",
            "has_cover": True,
            "updated_at": UPDATED,
            "_share_scope": "library",
        },
        {
            "entity_type": "artist",
            "remote_entity_uid": "artist-1",
            "title": "High Vis",
            "has_photo": False,
            "genres_json": [],
            "updated_at": UPDATED,
        },
        {
            "entity_type": "track",
            "remote_entity_uid": "track-1",
            "title": "Track",
            "bpm": "120.5",
            "energy": "not-a-number",
            "format": " FLAC ",
            "bitrate": "0",
            "sample_rate": "44100",
            "size_bytes": None,
            "genres_json": ["Hardcore"],
            "updated_at": UPDATED,
        },
    ]


def test_shape_matches_manifest_endpoint(monkeypatch):
    from crate.api import federation

    _patch_peer(
        monkeypatch,
        [
            _grant("catalog.sync"),
            _grant("catalog.metadata.genres"),
        ],
    )
    policy, include_genres = catalog_scope.peer_sync_policy(_peer())
    rows = _rows()
    monkeypatch.setattr(
        federation, "list_federation_manifest_rows", lambda **_kw: list(rows)
    )

    expected = federation._catalog_manifest_items_after(
        after_entity_type="",
        after_entity_uid="",
        page_size=100,
        include_genres=include_genres,
        policy=policy,
    )
    shaped = [
        shape_manifest_item(row, policy=policy, include_genres=True) for row in rows
    ]

    assert [item for item in shaped if item is not None] == expected
    by_uid = {item["entity_uid"]: item for item in expected}
    assert by_uid["album-1"]["genres"] == ["post-punk", "dark wave", "shoegaze"]
    assert by_uid["album-1"]["release_category"]
    assert by_uid["track-1"]["format"] == "flac"
    assert by_uid["track-1"]["bpm"] == 120.5
    assert "energy" not in by_uid["track-1"] and "bitrate" not in by_uid["track-1"]
    assert "updated_at" not in by_uid["album-1"]


def test_shape_returns_none_when_policy_rejects(monkeypatch):
    _patch_peer(monkeypatch, [_grant("catalog.sync", allowed_entity_types=["album"])])
    policy, _ = catalog_scope.peer_sync_policy(_peer())

    shaped = {
        row["remote_entity_uid"]: shape_manifest_item(
            row, policy=policy, include_genres=False
        )
        for row in _rows()
    }

    assert shaped["album-1"] is not None
    assert shaped["track-1"] is None and shaped["artist-1"] is None
    assert "genres" not in shaped["album-1"]


def test_peer_sync_policy_matches_manifest_policy(monkeypatch):
    from crate.api import federation
    from crate.federation.catalog import decode_catalog_cursor

    async def peer(_request):
        return _peer()

    _patch_peer(monkeypatch, [_grant("catalog.sync", allowed_entity_types=["album"])])
    monkeypatch.setenv(
        "CRATE_FEDERATION_CURSOR_SECRET", "test-secret-at-least-32-bytes-long"
    )
    monkeypatch.setattr(federation, "_require_signed_node_request", peer)
    monkeypatch.setattr(federation, "_catalog_summary_descriptor", lambda _peer: None)
    monkeypatch.setattr(
        federation,
        "_catalog_manifest_snapshot",
        lambda _policy: {
            "revision": "sha256:r",
            "total_items": 0,
            "snapshot_sequence": 4,
        },
    )
    monkeypatch.setattr(federation, "_catalog_manifest_items", lambda **_kw: [])

    response = asyncio.run(federation.catalog_manifest(object()))

    policy, include_genres = catalog_scope.peer_sync_policy(_peer())
    decoded = decode_catalog_cursor(response["snapshot_cursor"], peer_uid=PEER_UID)
    assert include_genres is False
    assert policy["_grant_scope"]["allowed_entity_types"] == ["album"]
    assert decoded["position"]["policy_digest"] == catalog_scope.catalog_scope_digest(
        policy
    )


def test_peer_sync_policy_none_without_sync_grant(monkeypatch):
    _patch_peer(monkeypatch, [_grant("catalog.search")])
    assert catalog_scope.peer_sync_policy(_peer()) is None

    _patch_peer(monkeypatch, [_grant("catalog.sync")])
    assert catalog_scope.peer_sync_policy(_peer(trust_state="pending")) is None


def test_manifest_denial_still_answers_403(monkeypatch):
    from fastapi import HTTPException

    from crate.api import federation

    async def peer(_request):
        return _peer()

    _patch_peer(monkeypatch, [_grant("catalog.search")])
    monkeypatch.setattr(federation, "_require_signed_node_request", peer)
    monkeypatch.setattr(federation.repo, "get_peer_grants", lambda _uid: [])
    monkeypatch.setattr(federation.repo, "record_audit_event", lambda **_kw: None)

    with pytest.raises(HTTPException) as err:
        asyncio.run(federation.catalog_manifest(object()))
    assert err.value.status_code == 403


def test_peer_sync_policy_carries_the_genre_grant_scope(monkeypatch):
    _patch_peer(
        monkeypatch,
        [
            _grant("catalog.sync"),
            _grant(
                "catalog.metadata.genres",
                allowed_entity_types=["artist"],
                allowed_entity_uids=["artist-a"],
            ),
        ],
    )

    policy, include_genres = catalog_scope.peer_sync_policy(_peer())

    assert include_genres is True
    assert policy["_genre_scope"] == {
        "allowed_entity_types": ["artist"],
        "allowed_entity_uids": ["artist-a"],
    }
    assert policy["_grant_scope"]["include_genres"] is True
    assert policy["_grant_scope"]["allowed_entity_types"] == []
    rows = {r["remote_entity_uid"]: r for r in _rows()}
    rows["artist-b"] = {**rows["artist-1"], "remote_entity_uid": "artist-b"}
    rows["artist-a"] = {**rows["artist-1"], "remote_entity_uid": "artist-a"}
    assert "genres" in shape_manifest_item(
        rows["artist-a"], policy=policy, include_genres=True
    )
    assert "genres" not in shape_manifest_item(
        rows["artist-b"], policy=policy, include_genres=True
    )
    assert "genres" not in shape_manifest_item(
        rows["album-1"], policy=policy, include_genres=True
    )


def test_genre_assertions_reuse_one_taxonomy_descriptor(monkeypatch):
    """R17: the shipped taxonomy is static, so shaping many rows builds its
    descriptor (and never verifies the signed release) only once."""
    import crate.genre_taxonomy as genre_taxonomy
    from crate.federation import catalog_items

    expected = genre_taxonomy.get_core_taxonomy_descriptor(include_release=False)
    calls: list[dict] = []
    real = genre_taxonomy.get_core_taxonomy_descriptor

    def counting(**kwargs):
        calls.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(genre_taxonomy, "get_core_taxonomy_descriptor", counting)
    catalog_items._core_taxonomy.cache_clear()
    try:
        item = {"genres_json": ["Post-Punk", "Shoegaze"], "genre": "post-punk"}
        first = catalog_items._manifest_genre_assertions(item)
        for _ in range(50):
            assert catalog_items._manifest_genre_assertions(item) == first
    finally:
        catalog_items._core_taxonomy.cache_clear()

    assert calls == [{"include_release": False}]
    typed = [a for a in first if "canonical_slug" in a]
    assert typed
    for assertion in typed:
        assert assertion["taxonomy"] == {
            "id": expected["taxonomy_id"],
            "version": expected["version"],
            "digest": expected["digest"],
        }
    # Each assertion owns its taxonomy dict; the cached one is never shared.
    assert typed[0]["taxonomy"] is not catalog_items._core_taxonomy()[0]


@pytest.mark.parametrize("observe", [True, False])
def test_peer_sync_policy_observe_controls_risk_signals(monkeypatch, observe):
    """M1: a background build checks every peer hourly; its denials must not
    record auth_denial risk signals the way a real request does."""
    from crate.federation import abuse

    signals: list[tuple] = []
    monkeypatch.setattr(
        abuse, "observe_risk_signal", lambda *args, **kwargs: signals.append(args)
    )
    _patch_peer(monkeypatch, [_grant("catalog.search")])

    assert catalog_scope.peer_sync_policy(_peer(), observe=observe) is None
    assert bool(signals) is observe


def test_snapshot_builder_checks_peers_without_observing(monkeypatch):
    from crate.federation import snapshot_builder

    seen: list[dict] = []
    monkeypatch.setattr(
        snapshot_builder.repo, "list_peers", lambda trust_state=None: [_peer()]
    )

    def policy(peer, **kwargs):
        seen.append(kwargs)
        return None

    monkeypatch.setattr(snapshot_builder, "peer_sync_policy", policy)

    assert snapshot_builder._live_scopes() == {}
    assert seen == [{"observe": False}]
