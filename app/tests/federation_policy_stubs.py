"""Shared stub for routes that resolve a peer's scope with ``peer_sync_policy``.

Route tests patch the router-level authorisation seams (``_require_capability``,
``_peer_has_capability``, ``catalog_share_policy``); this builds
``peer_sync_policy`` from those stubs so the tests keep driving the route's
own policy code. ``test_peer_sync_policy_matches_manifest_policy`` pins the
real ``peer_sync_policy`` against the same composition.
"""

from __future__ import annotations


def sync_policy_from_router_stubs(federation):
    """peer_sync_policy built from the router-level stubs a test patches."""

    def build(peer, **_kwargs):
        decision = federation._require_capability(peer, "catalog.sync")
        genres_allowed = federation._peer_has_capability(
            peer, "catalog.metadata.genres"
        )
        metadata_decision = (
            federation._require_capability(peer, "catalog.metadata.genres")
            if genres_allowed
            else None
        )
        policy = federation.catalog_policy_for_grant(
            federation.catalog_share_policy(),
            decision,
            include_genres=genres_allowed,
            metadata_decision=metadata_decision,
        )
        return policy, genres_allowed

    return build


def patch_sync_policy_from_router_stubs(monkeypatch, federation) -> None:
    monkeypatch.setattr(
        federation, "peer_sync_policy", sync_policy_from_router_stubs(federation)
    )


__all__ = ["patch_sync_policy_from_router_stubs", "sync_policy_from_router_stubs"]
