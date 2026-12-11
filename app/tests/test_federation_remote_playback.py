from __future__ import annotations

import logging

import pytest
from fastapi import HTTPException


class _TicketResponse:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {
            "ticket_uid": "remote-ticket-1",
            "expires_at": "2026-07-17T10:00:00Z",
            "delivery_policy": "data_saver",
        }


def test_remote_playback_forwards_the_requested_delivery_policy(monkeypatch):
    from crate.api import federation_remote
    from crate.api import permissions
    from crate.federation import client, stream_proxy
    from crate import playback_provenance

    captured: dict = {}
    monkeypatch.setattr(federation_remote, "_require_auth", lambda _request: {"id": 7})
    monkeypatch.setattr(permissions, "require_permission", lambda *_args: None)
    local_node_uid = "11111111-1111-4111-8111-111111111111"
    remote_node_uid = "22222222-2222-4222-8222-222222222222"
    monkeypatch.setattr(
        federation_remote,
        "_get_local_node",
        lambda: {
            "node_uid": local_node_uid,
            "active_key_id": "key-local",
            "private_key_ref": "env:CRATE_FEDERATION_PRIVATE_KEY",
        },
    )
    monkeypatch.setattr(
        federation_remote,
        "_get_peer",
        lambda _node_uid: {
            "node_uid": remote_node_uid,
            "api_base_url": "https://remote",
        },
    )
    monkeypatch.setattr(
        federation_remote, "_user_assertion", lambda *_args, **_kwargs: "assertion"
    )
    monkeypatch.setattr(
        playback_provenance, "issue_playback_session", lambda **_kwargs: "session-token"
    )

    def fake_federated_post(**kwargs):
        captured.update(kwargs)
        return _TicketResponse()

    monkeypatch.setattr(client, "federated_post", fake_federated_post)
    monkeypatch.setattr(
        stream_proxy,
        "create_ticket",
        lambda **kwargs: {
            "ticket_uid": "local-ticket-1",
            "expires_at": "2026-07-17T10:00:00Z",
            **kwargs,
        },
    )

    result = federation_remote.resolve_remote_playback(
        remote_node_uid,
        "remote-track-1",
        object(),
        requested_policy="data_saver",
    )

    assert captured["json_body"]["delivery_policy"] == "data_saver"
    assert result["delivery_policy"] == "data_saver"


# ── FED-D7: playback always revalidates with the owner and fails closed ──

_LOCAL_NODE_UID = "11111111-1111-4111-8111-111111111111"
_REMOTE_NODE_UID = "22222222-2222-4222-8222-222222222222"
_SECRET_TICKET = "owner-ticket-secret-9f3a"
_SECRET_URL = "https://owner.example/secret-stream-path"


class _DenyResponse:
    def __init__(self, status: int) -> None:
        self.status_code = status

    def raise_for_status(self) -> None:
        import httpx

        request = httpx.Request("POST", _SECRET_URL)
        raise httpx.HTTPStatusError(
            f"{self.status_code} for {_SECRET_URL} ticket={_SECRET_TICKET}",
            request=request,
            response=httpx.Response(self.status_code, request=request),
        )

    def json(self) -> dict:
        return {"ticket_uid": _SECRET_TICKET, "stream_url": _SECRET_URL}


@pytest.fixture
def playback_env(monkeypatch):
    from crate import playback_provenance
    from crate.api import federation_remote, permissions
    from crate.federation import client, stream_proxy

    calls: list[dict] = []
    created: list[dict] = []
    state = {"respond": lambda: _TicketResponse()}

    monkeypatch.setattr(federation_remote, "_require_auth", lambda _r: {"id": 7})
    monkeypatch.setattr(permissions, "require_permission", lambda *_a: None)
    monkeypatch.setattr(
        federation_remote,
        "_get_local_node",
        lambda: {
            "node_uid": _LOCAL_NODE_UID,
            "active_key_id": "key-local",
            "private_key_ref": "env:CRATE_FEDERATION_PRIVATE_KEY",
        },
    )
    monkeypatch.setattr(
        federation_remote,
        "_get_peer",
        lambda _uid: {"node_uid": _REMOTE_NODE_UID, "api_base_url": "https://remote"},
    )
    monkeypatch.setattr(
        federation_remote, "_user_assertion", lambda *_a, **_k: "assertion"
    )
    monkeypatch.setattr(
        playback_provenance, "issue_playback_session", lambda **_k: "session-token"
    )

    def fake_post(**kwargs):
        calls.append(kwargs)
        return state["respond"]()

    def fake_create(**kwargs):
        created.append(kwargs)
        return {"ticket_uid": f"local-{len(created)}", "expires_at": None}

    monkeypatch.setattr(client, "federated_post", fake_post)
    monkeypatch.setattr(stream_proxy, "create_ticket", fake_create)

    def play():
        return federation_remote.resolve_remote_playback(
            _REMOTE_NODE_UID, "remote-track-1", object()
        )

    return type(
        "Env",
        (),
        {
            "calls": calls,
            "created": created,
            "state": state,
            "play": staticmethod(play),
        },
    )


def _assert_no_leak(text: str) -> None:
    for secret in (_SECRET_TICKET, _SECRET_URL, "stream_url", "/streams/"):
        assert secret not in text


def test_playback_fails_closed_when_owner_unreachable(playback_env, caplog):
    def boom():
        raise ConnectionError("connection refused")

    playback_env.state["respond"] = boom
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(HTTPException) as exc:
            playback_env.play()

    assert exc.value.status_code == 502
    _assert_no_leak(str(exc.value.detail))
    assert playback_env.created == []
    logged = caplog.text
    for sensitive in ("assertion", "session-token", "key-local", "private_key"):
        assert sensitive not in logged


@pytest.mark.parametrize("status", [401, 403, 404])
def test_playback_fails_closed_when_owner_denies(playback_env, status):
    playback_env.state["respond"] = lambda: _DenyResponse(status)

    with pytest.raises(HTTPException) as exc:
        playback_env.play()

    assert exc.value.status_code in (status, 502)
    assert exc.value.status_code >= 400
    _assert_no_leak(str(exc.value.detail))
    assert playback_env.created == []


def test_playback_revalidates_even_with_a_valid_lease(playback_env):
    first = playback_env.play()
    second = playback_env.play()

    assert len(playback_env.calls) == 2
    assert len(playback_env.created) == 2
    assert first["stream_url"] != second["stream_url"]
    assert {c["path"] for c in playback_env.calls} == {
        "/api/federation/v1/stream-tickets"
    }
    assert (
        playback_env.calls[0]["json_body"]["playback_session"]
        != playback_env.calls[1]["json_body"]["playback_session"]
    )


def _set_lease(pg_db, *, expires: str, revoked: str | None) -> None:
    from sqlalchemy import text

    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO federation_catalog_cursors "
                "(node_uid, full_sync_completed_at, lease_expires_at, lease_revoked_at) "
                f"VALUES (CAST(:uid AS uuid), NOW(), {expires}, {revoked or 'NULL'}) "
                "ON CONFLICT (node_uid) DO UPDATE SET "
                "lease_expires_at = EXCLUDED.lease_expires_at, "
                "lease_revoked_at = EXCLUDED.lease_revoked_at"
            ),
            {"uid": _REMOTE_NODE_UID},
        )


def test_playback_never_uses_the_local_lease(playback_env, pg_db):
    del pg_db
    # Lease revoked and expired locally, owner still grants: owner decides.
    _set_lease(
        None, expires="NOW() - INTERVAL '2 days'", revoked="NOW() - INTERVAL '1 day'"
    )
    result = playback_env.play()
    assert len(playback_env.calls) == 1
    assert result["stream_url"].startswith("/api/federation/remote/streams/")

    # Lease valid locally, owner denies: refused.
    _set_lease(None, expires="NOW() + INTERVAL '20 hours'", revoked=None)
    playback_env.state["respond"] = lambda: _DenyResponse(403)
    with pytest.raises(HTTPException) as exc:
        playback_env.play()
    assert len(playback_env.calls) == 2
    assert exc.value.status_code >= 400
    assert len(playback_env.created) == 1
