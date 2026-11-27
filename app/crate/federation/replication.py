"""FED-D8: how a peer's catalogue is replicated locally."""

from __future__ import annotations

import json
from typing import Any

REPLICATION_MODES = ("full", "on_demand")


def peer_replication_mode(peer: dict[str, Any]) -> str:
    """Return the peer's replication mode; "full" unless it opted into on_demand."""
    policy = peer.get("policy_json")
    if isinstance(policy, str):
        try:
            policy = json.loads(policy)
        except ValueError:
            policy = None
    if not isinstance(policy, dict):
        return "full"
    mode = policy.get("replication")
    return mode if mode in REPLICATION_MODES else "full"


__all__ = ["REPLICATION_MODES", "peer_replication_mode"]
