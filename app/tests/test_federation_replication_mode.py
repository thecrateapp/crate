"""FED-D8: replication mode defaults to full."""

from __future__ import annotations

import json

from crate.federation.replication import REPLICATION_MODES, peer_replication_mode


def test_replication_mode_defaults_to_full():
    assert REPLICATION_MODES == ("full", "on_demand")
    assert peer_replication_mode({}) == "full"
    assert peer_replication_mode({"policy_json": None}) == "full"
    assert peer_replication_mode({"policy_json": {}}) == "full"
    assert peer_replication_mode({"policy_json": {"replication": "weird"}}) == "full"
    assert peer_replication_mode({"policy_json": "not json"}) == "full"
    assert peer_replication_mode({"policy_json": {"replication": "full"}}) == "full"
    assert (
        peer_replication_mode({"policy_json": {"replication": "on_demand"}})
        == "on_demand"
    )
    assert (
        peer_replication_mode({"policy_json": json.dumps({"replication": "on_demand"})})
        == "on_demand"
    )
