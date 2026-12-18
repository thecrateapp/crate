"""An unauthenticated pairing offer must never take over a known peer.

``POST /api/federation/v1/pairing/offers`` is public: anyone can send an offer
signed with a key pair of their own. These tests drive that route as a real
HTTP client against the federation router, with the real local identity, real
Ed25519 signing and real PostgreSQL rows. Only the outbound URL policy is
stubbed (it resolves DNS for the ``.example.test`` hosts) and the Redis nonce
store (replaced by an in-memory set).
"""

from __future__ import annotations

import json
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

OFFERS = "/api/federation/v1/pairing/offers"
ACCEPTANCES = "/api/federation/v1/pairing/acceptances"
CAPABILITIES = "/api/federation/v1/capabilities"
KEY_ROTATION = "/api/federation/v1/key-rotation"


@dataclass
class Identity:
    """A remote node: its own Ed25519 keys and self-signed descriptors."""

    node_uid: str
    name: str
    api_base_url: str
    keys: dict[str, Ed25519PrivateKey] = field(default_factory=dict)
    statuses: dict[str, str] = field(default_factory=dict)
    active_key_id: str = ""

    @classmethod
    def create(cls, *, node_uid: str, name: str, url: str, key_id: str):
        from crate.federation.identity import store_private_key

        key = Ed25519PrivateKey.generate()
        # Stored under the test key directory so the real request signer can load it.
        store_private_key(key_id, key)
        return cls(
            node_uid=node_uid,
            name=name,
            api_base_url=url,
            keys={key_id: key},
            statuses={key_id: "active"},
            active_key_id=key_id,
        )

    def public_key(self, key_id: str | None = None) -> str:
        from crate.federation.identity import public_key_to_base64

        return public_key_to_base64(
            self.keys[key_id or self.active_key_id].public_key()
        )

    def descriptor(self) -> dict:
        from crate.federation.identity import build_signed_descriptor

        return build_signed_descriptor(
            node_uid=self.node_uid,
            display_name=self.name,
            api_base_url=self.api_base_url,
            listen_base_url=None,
            active_key_id=self.active_key_id,
            public_keys=[
                {
                    "key_id": key_id,
                    "public_key": key.public_key(),
                    "status": self.statuses[key_id],
                }
                for key_id, key in self.keys.items()
            ],
            capabilities=["catalog.search"],
            private_key=self.keys[self.active_key_id],
        )

    def offer(self, target_descriptor: dict) -> dict:
        from crate.federation.pairing import build_offer

        return build_offer(
            source_descriptor=self.descriptor(),
            target_descriptor=target_descriptor,
            challenge=secrets.token_hex(16),
            private_key=self.keys[self.active_key_id],
        )

    def signed_headers(
        self, method: str, path: str, *, body: bytes = b"", key_id: str = ""
    ) -> dict[str, str]:
        from crate.federation.client import build_signed_headers

        key_id = key_id or self.active_key_id
        return build_signed_headers(
            method=method,
            url=f"http://testserver{path}",
            node_id=self.node_uid,
            key_id=key_id,
            private_key_ref=f"federation/keys/{key_id}.pem",
            body=body,
            content_type="application/json" if body else "",
        )


@pytest.fixture
def node(pg_db, monkeypatch, tmp_path):
    """The victim node: real bootstrap identity, federation routes over HTTP."""
    del pg_db
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from crate.api import federation
    from crate.federation import abuse, identity
    from crate.federation.bootstrap import bootstrap_federation_identity

    monkeypatch.setattr(identity, "KEYS_DIR", tmp_path / "keys")
    bootstrap_federation_identity(
        display_name="Victim", api_base_url="https://victim.example.test"
    )
    # The URL policy resolves DNS; the .example.test hosts never resolve.
    monkeypatch.setattr(
        federation,
        "FederationURLPolicy",
        lambda: SimpleNamespace(validate_base_url=lambda url: url),
    )
    monkeypatch.setattr(federation, "_request_redis", lambda request: object())
    seen: set[tuple[str, str]] = set()

    def record_nonce(_redis, nonce, node_id):
        if (nonce, node_id) in seen:
            return False
        seen.add((nonce, node_id))
        return True

    monkeypatch.setattr(abuse, "check_and_record_nonce", record_nonce)

    app = FastAPI()
    app.include_router(federation.well_known)
    app.include_router(federation.router)
    client = TestClient(app)
    descriptor = client.get("/.well-known/crate-node")
    assert descriptor.status_code == 200, descriptor.text
    return SimpleNamespace(
        client=client, descriptor=lambda: client.get("/.well-known/crate-node").json()
    )


def _seed_approved_peer(peer: Identity) -> None:
    """An approved inbound peer with a non-default grant, as pairing leaves it."""
    from crate.db.repositories import federation as repo
    from crate.db.repositories import federation_trust as trust_repo
    from crate.federation.grants import resolve_preset

    for key_id in peer.keys:
        trust_repo.upsert_peer_key(
            node_uid=peer.node_uid,
            key_id=key_id,
            public_key=peer.public_key(key_id),
            status=peer.statuses[key_id],
        )
    repo.upsert_peer(
        node_uid=peer.node_uid,
        display_name=peer.name,
        api_base_url=peer.api_base_url,
        active_key_id=peer.active_key_id,
        public_keys_json=[
            {
                "key_id": key_id,
                "public_key": peer.public_key(key_id),
                "status": "active",
            }
            for key_id in peer.keys
        ],
        capabilities_json={"catalog.search": True},
        trust_state="approved",
        direction="inbound",
        default_grant_preset="catalog",
    )
    grant = resolve_preset("catalog")
    repo.upsert_peer_grant(
        peer.node_uid,
        f"peer_users:{peer.node_uid}",
        preset="catalog",
        capabilities_json=grant["capabilities"],
        constraints_json=grant["constraints"],
    )


def _seed_outbound_pending_peer(node, peer: Identity) -> dict:
    """What ``start_pairing`` leaves behind while waiting for the acceptance."""
    from crate.db.repositories import federation as repo
    from crate.db.repositories import federation_trust as trust_repo
    from crate.federation.identity import load_private_key
    from crate.federation.pairing import build_offer

    local_key = trust_repo.get_active_local_key()
    assert local_key is not None
    target = peer.descriptor()
    challenge = secrets.token_hex(16)
    offer = build_offer(
        source_descriptor=node.descriptor(),
        target_descriptor=target,
        challenge=challenge,
        private_key=load_private_key(local_key["key_id"]),
        outbound_grant="discovery",
    )
    trust_repo.create_pairing(
        pairing_uid=offer["pairing_uid"],
        remote_base_url=peer.api_base_url,
        remote_node_uid=peer.node_uid,
        direction="outbound",
        state="offered",
        local_challenge=challenge,
        negotiated_protocol=target["protocol_version"],
        signature_profile=target["signature_profile"],
        descriptor_digest=target["descriptor_digest"],
        offer_json=offer,
        expires_at=datetime.fromisoformat(offer["expires_at"]),
        verified_at=datetime.now(UTC),
    )
    for key in target["public_keys"]:
        trust_repo.upsert_peer_key(
            node_uid=peer.node_uid,
            key_id=key["key_id"],
            public_key=key["public_key"],
            status=key["status"],
        )
    repo.upsert_peer(
        node_uid=peer.node_uid,
        display_name=peer.name,
        api_base_url=peer.api_base_url,
        active_key_id=peer.active_key_id,
        public_keys_json=target["public_keys"],
        capabilities_json={"catalog.search": True},
        trust_state="pending",
        direction="outbound",
        default_grant_preset="discovery",
    )
    return offer


def _peer_state(node_uid: str) -> dict:
    from crate.db.repositories import federation as repo
    from crate.db.repositories import federation_trust as trust_repo

    peer = repo.get_peer(node_uid)
    assert peer is not None
    keys = trust_repo.list_peer_public_keys(node_uid)
    public_keys_json = peer["public_keys_json"]
    if isinstance(public_keys_json, str):
        public_keys_json = json.loads(public_keys_json)
    return {
        "display_name": peer["display_name"],
        "api_base_url": peer["api_base_url"],
        "active_key_id": peer["active_key_id"],
        "public_keys_json": public_keys_json,
        "trust_state": peer["trust_state"],
        "direction": peer["direction"],
        "default_grant_preset": peer["default_grant_preset"],
        "peer_keys": {key["key_id"]: key["public_key"] for key in keys},
        "grants": [
            (grant["preset"], grant["policy_revision"])
            for grant in repo.get_peer_grants(node_uid)
        ],
    }


def _inbound_pairings(node_uid: str) -> list[str]:
    from crate.db.queries.federation_pairings import list_latest_pairings

    return [
        str(pairing["pairing_uid"])
        for pairing in list_latest_pairings()
        if str(pairing["remote_node_uid"]) == node_uid
        and pairing["direction"] == "inbound"
    ]


def _rejections(node_uid: str) -> list[dict]:
    from crate.db.repositories import federation as repo

    return repo.list_audit_events(
        node_uid=node_uid, event_type="pairing.offer_rejected"
    )


def _assert_offer_refused(node, peer: Identity, attacker: Identity, before: dict):
    offer = attacker.offer(node.descriptor())
    response = node.client.post(OFFERS, json=offer)

    assert response.status_code == 409, response.text
    assert _peer_state(peer.node_uid) == before
    assert _inbound_pairings(peer.node_uid) == []
    events = _rejections(peer.node_uid)
    assert len(events) == 1
    metadata = events[0]["metadata_json"]
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    assert metadata["pairing_uid"] == offer["pairing_uid"]
    assert metadata["reason"] == "unverified_peer_key"
    # The audit trail never stores offered key material or the claimed URL.
    assert attacker.public_key() not in json.dumps(metadata)
    assert attacker.api_base_url not in json.dumps(metadata)


@pytest.mark.parametrize("attacker_key_id", ["attacker-key", "peer-key"])
def test_forged_offer_cannot_take_over_an_approved_peer(node, attacker_key_id):
    peer = Identity.create(
        node_uid=str(uuid.uuid4()),
        name="Friend",
        url="https://friend.example.test",
        key_id="peer-key",
    )
    _seed_approved_peer(peer)
    before = _peer_state(peer.node_uid)
    # Same node_uid and display name, the attacker's own key pair and URL.
    attacker = Identity(
        node_uid=peer.node_uid,
        name=peer.name,
        api_base_url="https://attacker.example.test",
        keys={attacker_key_id: Ed25519PrivateKey.generate()},
        statuses={attacker_key_id: "active"},
        active_key_id=attacker_key_id,
    )

    _assert_offer_refused(node, peer, attacker, before)
    # The real peer still authenticates.
    response = node.client.get(
        CAPABILITIES, headers=peer.signed_headers("GET", CAPABILITIES)
    )
    assert response.status_code == 200, response.text


def test_forged_offer_cannot_plant_a_key_on_a_pending_outbound_peer(node):
    from crate.api.schemas.federation import PairingOfferV1
    from crate.federation.identity import store_private_key
    from crate.federation.pairing import build_acceptance

    peer = Identity.create(
        node_uid=str(uuid.uuid4()),
        name="Friend",
        url="https://friend.example.test",
        key_id="peer-key",
    )
    outbound_offer = _seed_outbound_pending_peer(node, peer)
    before = _peer_state(peer.node_uid)
    attacker_key = Ed25519PrivateKey.generate()
    store_private_key("attacker-key", attacker_key)
    attacker = Identity(
        node_uid=peer.node_uid,
        name=peer.name,
        api_base_url="https://attacker.example.test",
        keys={"attacker-key": attacker_key},
        statuses={"attacker-key": "active"},
        active_key_id="attacker-key",
    )

    forged = node.client.post(OFFERS, json=attacker.offer(node.descriptor()))

    # The real peer accepts the operator's outbound offer: trust is granted
    # without any further operator action.
    acceptance = build_acceptance(
        offer=PairingOfferV1.model_validate(outbound_offer),
        source_descriptor=peer.descriptor(),
        challenge=secrets.token_hex(16),
        private_key=peer.keys["peer-key"],
        outbound_grant="discovery",
    )
    accepted = node.client.post(ACCEPTANCES, json=acceptance)
    assert accepted.status_code == 200, accepted.text
    assert _peer_state(peer.node_uid)["trust_state"] == "approved"

    # Only the real peer's key signs for it; nothing was planted.
    impersonation = node.client.get(
        CAPABILITIES, headers=attacker.signed_headers("GET", CAPABILITIES)
    )
    assert impersonation.status_code == 401, impersonation.text
    genuine = node.client.get(
        CAPABILITIES, headers=peer.signed_headers("GET", CAPABILITIES)
    )
    assert genuine.status_code == 200, genuine.text
    assert forged.status_code == 409, forged.text
    assert _inbound_pairings(peer.node_uid) == []
    assert len(_rejections(peer.node_uid)) == 1
    after = _peer_state(peer.node_uid)
    assert after["api_base_url"] == before["api_base_url"]
    assert after["peer_keys"] == before["peer_keys"]


def test_key_squatted_before_pairing_is_revoked_when_the_real_peer_accepts(node):
    from crate.api.schemas.federation import PairingOfferV1
    from crate.db.repositories import federation_trust as trust_repo
    from crate.federation.pairing import build_acceptance

    peer = Identity.create(
        node_uid=str(uuid.uuid4()),
        name="Friend",
        url="https://friend.example.test",
        key_id="peer-key",
    )
    attacker = Identity.create(
        node_uid=peer.node_uid,
        name=peer.name,
        url="https://attacker.example.test",
        key_id="attacker-key",
    )
    # First contact for an unknown node_uid is allowed: it only creates a
    # pending request for the operator, but it stores the attacker's key.
    squat = node.client.post(OFFERS, json=attacker.offer(node.descriptor()))
    assert squat.status_code == 202, squat.text
    # The real node's own inbound offer is now refused: its key is not the one
    # stored for its node_uid. Recovery is operator-initiated outbound pairing.
    real_offer = node.client.post(OFFERS, json=peer.offer(node.descriptor()))
    assert real_offer.status_code == 409, real_offer.text

    # The operator later pairs with the real peer from its own URL.
    outbound_offer = _seed_outbound_pending_peer(node, peer)
    acceptance = build_acceptance(
        offer=PairingOfferV1.model_validate(outbound_offer),
        source_descriptor=peer.descriptor(),
        challenge=secrets.token_hex(16),
        private_key=peer.keys["peer-key"],
        outbound_grant="discovery",
    )
    accepted = node.client.post(ACCEPTANCES, json=acceptance)
    assert accepted.status_code == 200, accepted.text

    impersonation = node.client.get(
        CAPABILITIES, headers=attacker.signed_headers("GET", CAPABILITIES)
    )
    assert impersonation.status_code == 401, impersonation.text
    assert trust_repo.get_peer_verification_key(peer.node_uid, "attacker-key") is None
    genuine = node.client.get(
        CAPABILITIES, headers=peer.signed_headers("GET", CAPABILITIES)
    )
    assert genuine.status_code == 200, genuine.text


def test_same_name_and_url_under_a_new_node_uid_leaves_the_peer_alone(node):
    peer = Identity.create(
        node_uid=str(uuid.uuid4()),
        name="Friend",
        url="https://friend.example.test",
        key_id="peer-key",
    )
    _seed_approved_peer(peer)
    before = _peer_state(peer.node_uid)
    lookalike = Identity.create(
        node_uid=str(uuid.uuid4()),
        name=peer.name,
        url=peer.api_base_url,
        key_id="lookalike-key",
    )

    response = node.client.post(OFFERS, json=lookalike.offer(node.descriptor()))

    # A first contact stays a pending request for the operator to judge.
    assert response.status_code == 202, response.text
    assert _peer_state(peer.node_uid) == before
    assert _peer_state(lookalike.node_uid)["trust_state"] == "pending"


def test_real_peer_can_re_offer_with_its_stored_key(node):
    peer = Identity.create(
        node_uid=str(uuid.uuid4()),
        name="Friend",
        url="https://friend.example.test",
        key_id="peer-key",
    )
    _seed_approved_peer(peer)
    peer.name = "Friend renamed"

    offer = peer.offer(node.descriptor())
    response = node.client.post(OFFERS, json=offer)

    assert response.status_code == 202, response.text
    assert response.json() == {
        "status": "remote_pending",
        "pairing_uid": offer["pairing_uid"],
    }
    state = _peer_state(peer.node_uid)
    assert state["display_name"] == "Friend renamed"
    assert state["peer_keys"] == {"peer-key": peer.public_key()}
    assert _inbound_pairings(peer.node_uid) == [offer["pairing_uid"]]
    assert _rejections(peer.node_uid) == []
    # An exact replay of the same signed offer is idempotent.
    replay = node.client.post(OFFERS, json=offer)
    assert replay.status_code == 202, replay.text


def test_rotated_key_authenticates_a_later_re_offer(node):
    from crate.db.repositories import federation_trust as trust_repo
    from crate.federation.identity import store_private_key

    peer = Identity.create(
        node_uid=str(uuid.uuid4()),
        name="Friend",
        url="https://friend.example.test",
        key_id="peer-key",
    )
    _seed_approved_peer(peer)
    new_key = Ed25519PrivateKey.generate()
    store_private_key("peer-key-2", new_key)
    peer.keys["peer-key-2"] = new_key
    now = datetime.now(UTC)
    # node_uid is omitted: the route compares it as text with the stored UUID,
    # so a non-empty value is refused today (see the federation security report).
    body = json.dumps(
        {
            "new_key_id": "peer-key-2",
            "new_public_key": peer.public_key("peer-key-2"),
            "activate_at": (now + timedelta(minutes=5)).isoformat(),
            "grace_until": (now + timedelta(hours=1)).isoformat(),
        }
    ).encode()

    # The documented rotation: announced over a request signed by the old key.
    rotated = node.client.post(
        KEY_ROTATION,
        content=body,
        headers=peer.signed_headers("POST", KEY_ROTATION, body=body, key_id="peer-key"),
    )
    assert rotated.status_code == 200, rotated.text
    # Let the announced activation time pass.
    trust_repo.upsert_peer_key(
        node_uid=peer.node_uid,
        key_id="peer-key-2",
        public_key=peer.public_key("peer-key-2"),
        status="pending",
        not_before=now - timedelta(seconds=1),
    )
    peer.statuses = {"peer-key": "retiring", "peer-key-2": "active"}
    peer.active_key_id = "peer-key-2"

    offer = peer.offer(node.descriptor())
    response = node.client.post(OFFERS, json=offer)

    assert response.status_code == 202, response.text
    assert _inbound_pairings(peer.node_uid) == [offer["pairing_uid"]]
    assert _rejections(peer.node_uid) == []


def test_is_offer_signed_by_accepts_only_the_signing_key(tmp_path, monkeypatch):
    from crate.api.schemas.federation import PairingOfferV1
    from crate.federation import identity
    from crate.federation.pairing import is_offer_signed_by

    monkeypatch.setattr(identity, "KEYS_DIR", tmp_path / "keys")
    source = Identity.create(
        node_uid=str(uuid.uuid4()), name="A", url="https://a.example.test", key_id="a"
    )
    target = Identity.create(
        node_uid=str(uuid.uuid4()), name="B", url="https://b.example.test", key_id="b"
    )
    offer = PairingOfferV1.model_validate(source.offer(target.descriptor()))

    assert is_offer_signed_by(offer, source.public_key()) is True
    assert is_offer_signed_by(offer, target.public_key()) is False
    assert is_offer_signed_by(offer, "not-base64!") is False
    assert is_offer_signed_by(offer, "") is False


def test_forged_offer_cannot_rewrite_a_pending_inbound_request(node):
    peer = Identity.create(
        node_uid=str(uuid.uuid4()),
        name="Friend",
        url="https://friend.example.test",
        key_id="peer-key",
    )
    real = peer.offer(node.descriptor())
    first_contact = node.client.post(OFFERS, json=real)
    assert first_contact.status_code == 202, first_contact.text
    before = _peer_state(peer.node_uid)
    assert before["trust_state"] == "pending"
    attacker = Identity(
        node_uid=peer.node_uid,
        name=peer.name,
        api_base_url="https://attacker.example.test",
        keys={"attacker-key": Ed25519PrivateKey.generate()},
        statuses={"attacker-key": "active"},
        active_key_id="attacker-key",
    )

    forged = node.client.post(OFFERS, json=attacker.offer(node.descriptor()))

    assert forged.status_code == 409, forged.text
    assert _peer_state(peer.node_uid) == before
    assert _inbound_pairings(peer.node_uid) == [real["pairing_uid"]]
    assert len(_rejections(peer.node_uid)) == 1


def test_local_only_rotation_needs_operator_re_pairing(node):
    """A peer that switched keys without announcing them cannot re-offer.

    Public keys can be copied, so an offer signed only by a key the node has
    never stored is indistinguishable from a forgery. The counterpart operator
    re-pairs outbound instead (start_pairing is admin-authenticated).
    """
    from crate.federation.identity import store_private_key

    peer = Identity.create(
        node_uid=str(uuid.uuid4()),
        name="Friend",
        url="https://friend.example.test",
        key_id="peer-key",
    )
    _seed_approved_peer(peer)
    before = _peer_state(peer.node_uid)
    new_key = Ed25519PrivateKey.generate()
    store_private_key("peer-key-2", new_key)
    peer.keys = {"peer-key-2": new_key}
    peer.statuses = {"peer-key-2": "active"}
    peer.active_key_id = "peer-key-2"

    response = node.client.post(OFFERS, json=peer.offer(node.descriptor()))

    assert response.status_code == 409, response.text
    assert _peer_state(peer.node_uid) == before
