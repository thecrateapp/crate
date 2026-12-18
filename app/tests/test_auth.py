"""Tests for the auth system (JWT, password hashing, middleware, API endpoints)."""

import asyncio
import json
from typing import Any
from unittest.mock import MagicMock, patch
from datetime import datetime, timezone, timedelta

import pytest
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.testclient import TestClient

from tests.conftest import PG_AVAILABLE


def _run(value):
    return asyncio.run(value) if asyncio.iscoroutine(value) else value


# ── Unit tests for crate.auth (no DB needed) ──────────────────────


class TestPasswordHashing:
    def test_hash_and_verify(self):
        from crate.auth import hash_password, verify_password

        pw = "s3cret!Pass"
        hashed = hash_password(pw)
        assert hashed != pw
        assert verify_password(pw, hashed)

    def test_wrong_password_fails(self):
        from crate.auth import hash_password, verify_password

        hashed = hash_password("correct")
        assert not verify_password("wrong", hashed)

    def test_different_hashes_for_same_password(self):
        from crate.auth import hash_password

        h1 = hash_password("same")
        h2 = hash_password("same")
        assert h1 != h2  # bcrypt salt should differ


class TestJWT:
    @patch(
        "crate.auth._get_jwt_secret", return_value="test-secret-key-1234-12345678901234"
    )
    def test_create_and_verify(self, _mock_secret):
        from crate.auth import create_jwt, verify_jwt

        token = create_jwt(
            42, "user@test.com", "admin", username="testuser", name="Test"
        )
        payload = verify_jwt(token)
        assert payload is not None
        assert payload["user_id"] == 42
        assert payload["email"] == "user@test.com"
        assert payload["role"] == "admin"
        assert payload["username"] == "testuser"
        assert payload["name"] == "Test"

    @patch(
        "crate.auth._get_jwt_secret", return_value="test-secret-key-1234-12345678901234"
    )
    def test_create_jwt_supports_listen_expiry_override(self, _mock_secret):
        import jwt as pyjwt

        from crate.auth import (
            JWT_ALGORITHM,
            LISTEN_ACCESS_TOKEN_EXPIRY_HOURS,
            create_jwt,
        )

        token = create_jwt(
            42,
            "user@test.com",
            "user",
            expires_in_hours=LISTEN_ACCESS_TOKEN_EXPIRY_HOURS,
        )
        payload = pyjwt.decode(
            token,
            "test-secret-key-1234-12345678901234",
            algorithms=[JWT_ALGORITHM],
            options={"verify_exp": False},
        )

        assert (
            payload["exp"] - payload["iat"] == LISTEN_ACCESS_TOKEN_EXPIRY_HOURS * 3600
        )

    @patch(
        "crate.auth._get_jwt_secret", return_value="test-secret-key-1234-12345678901234"
    )
    def test_auth_login_payload_exposes_access_expiry(self, _mock_secret):
        from crate.auth import create_jwt
        from crate.api.auth import _auth_login_payload

        token = create_jwt(42, "user@test.com", "user", expires_in_hours=1)

        payload = _auth_login_payload(
            {
                "id": 42,
                "email": "user@test.com",
                "name": None,
                "avatar": None,
                "role": "user",
            },
            token,
            {"id": "sess-123", "expires_at": None},
        )

        assert payload["access_expires_at"] is not None
        expires_at = datetime.fromisoformat(payload["access_expires_at"])
        assert expires_at > datetime.now(timezone.utc)

    @patch(
        "crate.auth._get_jwt_secret", return_value="test-secret-key-1234-12345678901234"
    )
    def test_refresh_jwt_is_not_accepted_as_access_token(self, _mock_secret):
        from crate.auth import create_refresh_jwt, verify_jwt, verify_refresh_jwt

        token = create_refresh_jwt(
            42, "sess-123", datetime.now(timezone.utc) + timedelta(days=30)
        )

        assert verify_jwt(token) is None
        payload = verify_refresh_jwt(token)
        assert payload is not None
        assert payload["typ"] == "refresh"
        assert payload["user_id"] == 42
        assert payload["sid"] == "sess-123"

    @patch(
        "crate.auth._get_jwt_secret", return_value="test-secret-key-1234-12345678901234"
    )
    def test_expired_token_returns_none(self, _mock_secret):
        import jwt as pyjwt
        from crate.auth import verify_jwt, JWT_ALGORITHM

        payload = {
            "user_id": 1,
            "email": "x@x.com",
            "role": "user",
            "iat": datetime.now(timezone.utc) - timedelta(hours=48),
            "exp": datetime.now(timezone.utc) - timedelta(hours=24),
        }
        token = pyjwt.encode(
            payload, "test-secret-key-1234-12345678901234", algorithm=JWT_ALGORITHM
        )
        assert verify_jwt(token) is None

    @patch(
        "crate.auth._get_jwt_secret", return_value="test-secret-key-1234-12345678901234"
    )
    def test_tampered_token_returns_none(self, _mock_secret):
        from crate.auth import create_jwt, verify_jwt

        token = create_jwt(1, "a@b.com", "user")
        header, payload, signature = token.split(".")
        tampered_signature = ("A" if signature[0] != "A" else "B") + signature[1:]
        tampered = ".".join([header, payload, tampered_signature])
        assert verify_jwt(tampered) is None

    @patch(
        "crate.auth._get_jwt_secret", return_value="key-A-1234567890123456789012345678"
    )
    def test_wrong_secret_returns_none(self, _mock_secret):
        import jwt as pyjwt
        from crate.auth import verify_jwt, JWT_ALGORITHM

        payload = {
            "user_id": 1,
            "email": "a@b.com",
            "role": "user",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(hours=1),
        }
        token = pyjwt.encode(
            payload, "key-B-1234567890123456789012345678", algorithm=JWT_ALGORITHM
        )
        assert verify_jwt(token) is None


class TestGetJwtSecret:
    @patch.dict("os.environ", {"JWT_SECRET": "env-secret-123456789012345678901234"})
    def test_env_var_takes_precedence(self):
        from crate.auth import _get_jwt_secret

        assert _get_jwt_secret() == "env-secret-123456789012345678901234"

    @patch.dict("os.environ", {}, clear=True)
    @patch("crate.auth.get_setting", return_value="stored-secret")
    def test_falls_back_to_db_setting(self, mock_get):
        import os

        os.environ.pop("JWT_SECRET", None)
        from crate.auth import _get_jwt_secret

        assert _get_jwt_secret() == "stored-secret"

    @patch.dict("os.environ", {}, clear=True)
    @patch("crate.auth.set_setting")
    @patch("crate.auth.get_setting", return_value=None)
    def test_generates_and_stores_if_missing(self, mock_get, mock_set):
        import os

        os.environ.pop("JWT_SECRET", None)
        from crate.auth import _get_jwt_secret

        secret = _get_jwt_secret()
        assert len(secret) == 64  # token_hex(32) = 64 hex chars
        mock_set.assert_called_once_with("jwt_secret", secret)


class TestOAuthRedirectHelpers:
    def test_append_query_param_preserves_existing_params(self):
        from crate.api.auth import _append_query_param

        url = _append_query_param(
            "https://listen.example/auth/callback?next=%2Fmix", "token", "abc123"
        )

        assert url == "https://listen.example/auth/callback?next=%2Fmix&token=abc123"

    @patch.dict("os.environ", {"DOMAIN": "lespedants.org"}, clear=False)
    def test_native_oauth_completion_redirect_uses_tauri_fragment(self):
        from urllib.parse import parse_qs, urlparse

        from crate.api.auth import _native_oauth_completion_redirect_url

        url = _native_oauth_completion_redirect_url(
            app_id="listen-tauri",
            code="one-time-code",
            state="native-state",
        )
        parsed = urlparse(url)

        assert parsed.scheme == "https"
        assert parsed.netloc == "listen.lespedants.org"
        assert parsed.path == "/auth/callback"
        assert parsed.query == ""
        assert parse_qs(parsed.fragment) == {
            "desktop": ["tauri"],
            "code": ["one-time-code"],
            "state": ["native-state"],
        }

    def test_native_oauth_completion_redirect_keeps_mobile_deep_link_contract(self):
        from urllib.parse import parse_qs, urlparse

        from crate.api.auth import _native_oauth_completion_redirect_url

        url = _native_oauth_completion_redirect_url(
            app_id="listen-android",
            code="one-time-code",
            state="native-state",
        )
        parsed = urlparse(url)

        assert parsed.scheme == "cratemusic"
        assert parsed.netloc == "oauth"
        assert parsed.path == "/callback"
        assert parse_qs(parsed.query) == {
            "code": ["one-time-code"],
            "state": ["native-state"],
        }

    def test_native_oauth_completion_redirect_returns_to_debug_app(self):
        from urllib.parse import parse_qs, urlparse

        from crate.api.auth import _native_oauth_completion_redirect_url

        url = _native_oauth_completion_redirect_url(
            app_id="listen-android",
            return_to="cratemusic-dbg://oauth/callback",
            code="one-time-code",
            state="native-state",
        )
        parsed = urlparse(url)

        assert parsed.scheme == "cratemusic-dbg"
        assert parsed.path == "/callback"
        assert parse_qs(parsed.query)["code"] == ["one-time-code"]

    def test_native_oauth_completion_redirect_ignores_untrusted_return_to(self):
        from crate.api.auth import _native_oauth_completion_redirect_url

        url = _native_oauth_completion_redirect_url(
            app_id="listen-android",
            return_to="evil://oauth/callback",
            code="one-time-code",
            state="native-state",
        )

        assert url.startswith("cratemusic://oauth/callback?")

    def test_post_auth_redirect_url_adds_token_only_for_web_callback(self):
        from crate.api.auth import _post_auth_redirect_url

        assert (
            _post_auth_redirect_url(
                "https://listen.example/auth/callback?next=%2Fmix", "abc123"
            )
            == "https://listen.example/auth/callback?next=%2Fmix&token=abc123"
        )
        assert (
            _post_auth_redirect_url("https://admin.example/users", "abc123")
            == "https://admin.example/users"
        )
        assert (
            _post_auth_redirect_url("/auth/callback?next=%2Fmix", "abc123")
            == "/auth/callback?next=%2Fmix&token=abc123"
        )

    @patch.dict(
        "os.environ",
        {
            "APPLE_ASSOCIATED_APP_IDS": "",
            "APPLE_TEAM_ID": "TEAM123456",
            "APPLE_LISTEN_BUNDLE_ID": "app.cratemusic.crate",
        },
    )
    def test_apple_app_site_association_uses_listen_app_id(self):
        from crate.api.auth import apple_app_site_association

        response = apple_app_site_association()
        payload = json.loads(response.body)

        assert payload == {
            "applinks": {
                "apps": [],
                "details": [
                    {
                        "appID": "TEAM123456.app.cratemusic.crate",
                        "paths": [],
                    }
                ],
            },
        }

    @patch.dict(
        "os.environ", {"APPLE_ASSOCIATED_APP_IDS": "TEAM.one, TEAM.two"}, clear=False
    )
    def test_apple_app_site_association_keeps_web_auth_callback_on_the_web(self):
        from crate.api.auth import apple_app_site_association

        response = apple_app_site_association()
        payload = json.loads(response.body)

        for detail in payload["applinks"]["details"]:
            assert not any("/auth/callback" in path for path in detail["paths"])
            assert detail["paths"] == []

    @patch.dict(
        "os.environ", {"APPLE_ASSOCIATED_APP_IDS": "TEAM.one, TEAM.two"}, clear=False
    )
    def test_apple_app_site_association_supports_multiple_app_ids(self):
        from crate.api.auth import apple_app_site_association

        response = apple_app_site_association()
        payload = json.loads(response.body)

        assert [item["appID"] for item in payload["applinks"]["details"]] == [
            "TEAM.one",
            "TEAM.two",
        ]

    @patch.dict(
        "os.environ", {"JWT_SECRET": "test-secret-key-1234-12345678901234"}, clear=False
    )
    def test_oauth_state_stores_invite_server_side(self):
        from crate.api.auth import _build_oauth_state, _parse_oauth_state

        with (
            patch(
                "crate.api.auth.secrets.token_urlsafe",
                side_effect=["state-nonce", "verifier-token", "invite-key"],
            ),
            patch("crate.api.auth._store_oauth_invite_token") as mock_store,
            patch("crate.api.auth._store_oauth_verifier"),
        ):
            state, _ = _build_oauth_state(
                provider="google",
                return_to="cratemusic://oauth/callback",
                mode="login",
                user_id=None,
                invite_token="invite-token",
                app_id="listen-native",
            )

        parsed = _parse_oauth_state(state)
        assert parsed["invite_key"] == "invite-key"
        assert "invite_token" not in parsed
        mock_store.assert_called_once_with("invite-key", "invite-token")

    def test_oauth_state_rejects_the_former_public_fallback_secret(self, monkeypatch):
        import jwt as pyjwt

        from crate.api.auth import _parse_oauth_state

        monkeypatch.delenv("JWT_SECRET", raising=False)
        stored: dict[str, str] = {}
        monkeypatch.setattr("crate.auth.get_setting", lambda key: stored.get(key))
        monkeypatch.setattr(
            "crate.auth.set_setting", lambda key, value: stored.__setitem__(key, value)
        )
        forged = pyjwt.encode(
            {"provider": "google", "mode": "login", "verifier": "v"},
            "crate-oauth-state",
            algorithm="HS256",
        )

        with pytest.raises(HTTPException) as exc:
            _parse_oauth_state(forged)

        assert exc.value.status_code == 400
        assert stored.get("jwt_secret")

    @patch.dict(
        "os.environ", {"JWT_SECRET": "test-secret-key-1234-12345678901234"}, clear=False
    )
    def test_oauth_state_is_not_accepted_as_a_session_token(self):
        from crate.api.auth import _build_oauth_state, _parse_oauth_state
        from crate.auth import verify_jwt

        with patch("crate.api.auth._store_oauth_verifier"):
            state, _ = _build_oauth_state(
                provider="google",
                return_to=None,
                mode="link",
                user_id=7,
                invite_token=None,
            )

        assert _parse_oauth_state(state)["user_id"] == 7
        assert verify_jwt(state) is None

    @patch.dict(
        "os.environ", {"JWT_SECRET": "test-secret-key-1234-12345678901234"}, clear=False
    )
    def test_oauth_state_keeps_the_pkce_verifier_server_side(self, monkeypatch):
        from crate.api.auth import (
            _build_oauth_state,
            _parse_oauth_state,
            _take_oauth_verifier,
        )

        monkeypatch.delenv("REDIS_URL", raising=False)
        monkeypatch.setenv("CRATE_ENV", "test")
        state, verifier = _build_oauth_state(
            provider="google",
            return_to=None,
            mode="login",
            user_id=None,
            invite_token=None,
        )

        parsed = _parse_oauth_state(state)
        assert "verifier" not in parsed
        assert verifier not in json.dumps(parsed)
        assert _take_oauth_verifier(parsed["nonce"]) == verifier
        assert _take_oauth_verifier(parsed["nonce"]) is None

    def test_oauth_verifier_is_taken_from_redis_once(self):
        from crate.api import auth

        redis_client = MagicMock()
        redis_client.getdel.return_value = b"stored-verifier"
        with patch("crate.api.auth._get_rate_limit_redis", return_value=redis_client):
            auth._store_oauth_verifier("nonce-1", "stored-verifier")
            assert auth._take_oauth_verifier("nonce-1") == "stored-verifier"

        redis_client.setex.assert_called_once_with(
            "crate:auth:oauth_verifier:nonce-1", 900, "stored-verifier"
        )
        redis_client.getdel.assert_called_once_with("crate:auth:oauth_verifier:nonce-1")

    def test_expired_oauth_verifier_is_rejected(self, monkeypatch):
        from crate.api import auth

        monkeypatch.setenv("CRATE_ENV", "test")
        with patch("crate.api.auth._get_rate_limit_redis", return_value=None):
            auth._store_oauth_verifier("nonce-expired", "stored-verifier")
            with auth._oauth_pending_lock:
                key = "crate:auth:oauth_verifier:nonce-expired"
                value, _ = auth._oauth_pending_memory[key]
                auth._oauth_pending_memory[key] = (
                    value,
                    datetime.now(timezone.utc) - timedelta(seconds=1),
                )
            assert auth._take_oauth_verifier("nonce-expired") is None
            assert auth._take_oauth_verifier(None) is None

    def test_oauth_state_fails_closed_without_a_secret_store(self, monkeypatch):
        from crate.api.auth import _build_oauth_state

        monkeypatch.delenv("JWT_SECRET", raising=False)

        def _unavailable(*_args, **_kwargs):
            raise RuntimeError("settings unavailable")

        monkeypatch.setattr("crate.auth.get_setting", _unavailable)

        with pytest.raises(RuntimeError):
            _build_oauth_state(
                provider="google",
                return_to=None,
                mode="login",
                user_id=None,
                invite_token=None,
            )

    def test_oauth_invite_storage_falls_back_to_memory(self, monkeypatch):
        from crate.api import auth

        monkeypatch.setenv("CRATE_ENV", "test")
        with auth._oauth_pending_lock:
            auth._oauth_pending_memory.clear()

        with patch("crate.api.auth._get_rate_limit_redis", return_value=None):
            auth._store_oauth_invite_token("invite-key", "invite-token")
            assert auth._retrieve_oauth_invite_token("invite-key") == "invite-token"
            assert auth._retrieve_oauth_invite_token("invite-key") is None

    @pytest.mark.parametrize("environment", ["production", ""])
    def test_oauth_pending_data_needs_redis_outside_dev(self, monkeypatch, environment):
        from crate.api import auth

        monkeypatch.setenv("CRATE_ENV", environment)
        with patch("crate.api.auth._get_rate_limit_redis", return_value=None):
            for call in (
                lambda: auth._store_oauth_verifier("nonce-prod", "stored-verifier"),
                lambda: auth._take_oauth_verifier("nonce-prod"),
                lambda: auth._store_oauth_invite_token("invite-key", "invite-token"),
                lambda: auth._retrieve_oauth_invite_token("invite-key"),
            ):
                with pytest.raises(HTTPException) as exc_info:
                    call()
                assert exc_info.value.status_code == 503

        with auth._oauth_pending_lock:
            assert "crate:auth:oauth_verifier:nonce-prod" not in (
                auth._oauth_pending_memory
            )

    @pytest.mark.parametrize("environment", ["production", "test"])
    def test_redis_errors_never_fall_back_to_memory(self, monkeypatch, environment):
        from crate.api import auth

        monkeypatch.setenv("CRATE_ENV", environment)
        redis_client = MagicMock()
        redis_client.setex.side_effect = ConnectionError("redis down")
        redis_client.getdel.side_effect = ConnectionError("redis down")
        with patch("crate.api.auth._get_rate_limit_redis", return_value=redis_client):
            with pytest.raises(HTTPException) as store_error:
                auth._store_oauth_verifier("nonce-down", "stored-verifier")
            with pytest.raises(HTTPException) as take_error:
                auth._take_oauth_verifier("nonce-down")

        assert store_error.value.status_code == 503
        assert take_error.value.status_code == 503
        with auth._oauth_pending_lock:
            assert "crate:auth:oauth_verifier:nonce-down" not in (
                auth._oauth_pending_memory
            )


class TestOAuthStart:
    @staticmethod
    def _request(
        headers: list[tuple[bytes, bytes]] | None = None, query_string: bytes = b""
    ) -> Request:
        return Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/auth/oauth/google/start",
                "query_string": query_string,
                "headers": headers or [],
                "client": ("127.0.0.1", 12345),
                "scheme": "http",
                "server": ("listen.lespedants.org", 80),
            }
        )

    @patch.dict(
        "os.environ",
        {
            "JWT_SECRET": "test-secret-key-1234-12345678901234",
            "GOOGLE_CLIENT_ID": "google-client",
            "CRATE_ENV": "production",
        },
        clear=False,
    )
    def test_oauth_start_fails_closed_in_production_without_redis(self, monkeypatch):
        from crate.api.auth import oauth_start
        from crate.api.schemas.auth import OAuthStartRequest

        monkeypatch.delenv("REDIS_URL", raising=False)
        with (
            patch("crate.api.auth._provider_available", return_value=True),
            pytest.raises(HTTPException) as exc_info,
        ):
            _run(
                oauth_start(
                    self._request(),
                    "google",
                    OAuthStartRequest(
                        return_to="https://listen.lespedants.org/auth/callback"
                    ),
                )
            )

        assert exc_info.value.status_code == 503
        assert exc_info.value.detail == "OAuth sign-in is temporarily unavailable"

    @patch.dict(
        "os.environ",
        {
            "JWT_SECRET": "test-secret-key-1234-12345678901234",
            "GOOGLE_CLIENT_ID": "google-client",
            "CRATE_ENV": "test",
        },
        clear=False,
    )
    def test_oauth_start_uses_memory_in_test_without_redis(self, monkeypatch):
        from urllib.parse import parse_qs, urlparse

        from crate.api.auth import (
            _parse_oauth_state,
            _pkce_challenge,
            _take_oauth_verifier,
            oauth_start,
        )
        from crate.api.schemas.auth import OAuthStartRequest

        monkeypatch.delenv("REDIS_URL", raising=False)
        with patch("crate.api.auth._provider_available", return_value=True):
            result = _run(
                oauth_start(
                    self._request(),
                    "google",
                    OAuthStartRequest(
                        return_to="https://listen.lespedants.org/auth/callback"
                    ),
                )
            )

        query = parse_qs(urlparse(result["login_url"]).query)
        nonce = _parse_oauth_state(query["state"][0])["nonce"]
        verifier = _take_oauth_verifier(nonce)
        assert verifier
        assert query["code_challenge"] == [_pkce_challenge(verifier)]

    def test_public_google_login_uses_identity_scopes_without_offline_access(self):
        from urllib.parse import parse_qs, urlparse

        from crate.api.auth import oauth_start
        from crate.api.schemas.auth import OAuthStartRequest

        captured_state: dict[str, Any] = {}
        request = self._request()
        request.state.user = {"id": 7, "email": "admin@cratemusic.app", "role": "admin"}

        with (
            patch("crate.api.auth._provider_available", return_value=True),
            patch(
                "crate.api.auth._build_oauth_state",
                side_effect=lambda **kwargs: (
                    captured_state.update(kwargs) or ("state-token", "verifier")
                ),
            ),
            patch("crate.api.auth._pkce_challenge", return_value="challenge"),
            patch.dict("os.environ", {"GOOGLE_CLIENT_ID": "google-client"}),
        ):
            result = _run(
                oauth_start(
                    request,
                    "google",
                    OAuthStartRequest(
                        return_to="https://listen.lespedants.org/auth/callback"
                    ),
                )
            )

        assert result["provider"] == "google"
        assert captured_state["mode"] == "login"
        assert captured_state["user_id"] is None
        query = parse_qs(urlparse(result["login_url"]).query)
        assert query["scope"] == ["openid email profile"]
        assert "prompt" not in query
        assert "access_type" not in query

    def test_google_oauth_start_does_not_force_consent_for_existing_grants(self):
        from urllib.parse import parse_qs, urlparse

        from crate.api.auth import oauth_start
        from crate.api.schemas.auth import OAuthStartRequest

        request = self._request(headers=[(b"x-crate-app", b"listen-tauri")])
        with (
            patch("crate.api.auth._provider_available", return_value=True),
            patch(
                "crate.api.auth._build_oauth_state",
                return_value=("state-token", "verifier"),
            ),
            patch("crate.api.auth._pkce_challenge", return_value="challenge"),
            patch.dict(
                "os.environ",
                {
                    "GOOGLE_CLIENT_ID": "google-client",
                    "NATIVE_OAUTH_EXCHANGE_ENABLED": "true",
                },
            ),
        ):
            result = _run(
                oauth_start(
                    request,
                    "google",
                    OAuthStartRequest(
                        return_to="cratemusic://oauth/callback",
                        native_code_challenge="c" * 43,
                        native_state="s" * 43,
                    ),
                )
            )

        query = parse_qs(urlparse(result["login_url"]).query)
        assert "prompt" not in query
        assert "access_type" not in query

    @pytest.mark.parametrize(
        ("app_id", "return_to"),
        [
            ("listen-web", "cratemusic://oauth/callback"),
            ("listen-android", "cratemusic://unexpected/callback"),
            ("listen-ios", "cratemusic://oauth/other"),
            ("listen-android", "https://unknown.example/auth/callback"),
        ],
    )
    def test_native_oauth_start_rejects_untrusted_callback(
        self, app_id: str, return_to: str
    ):
        from fastapi import HTTPException

        from crate.api.auth import oauth_start
        from crate.api.schemas.auth import OAuthStartRequest

        request = self._request(headers=[(b"x-crate-app", app_id.encode())])
        with (
            patch("crate.api.auth._provider_available", return_value=True),
            patch.dict(
                "os.environ",
                {"NATIVE_OAUTH_EXCHANGE_ENABLED": "true"},
                clear=False,
            ),
            pytest.raises(HTTPException) as exc_info,
        ):
            oauth_start(
                request,
                "google",
                OAuthStartRequest(
                    return_to=return_to,
                    native_code_challenge="c" * 43,
                    native_state="s" * 43,
                ),
            )

        assert exc_info.value.status_code == 400

    def test_native_oauth_start_requires_complete_pkce_binding(self):
        from fastapi import HTTPException

        from crate.api.auth import oauth_start
        from crate.api.schemas.auth import OAuthStartRequest

        request = self._request(headers=[(b"x-crate-app", b"listen-android")])
        with (
            patch("crate.api.auth._provider_available", return_value=True),
            patch.dict(
                "os.environ",
                {"NATIVE_OAUTH_EXCHANGE_ENABLED": "true"},
                clear=False,
            ),
            pytest.raises(HTTPException) as exc_info,
        ):
            oauth_start(
                request,
                "google",
                OAuthStartRequest(
                    return_to="cratemusic://oauth/callback",
                    native_state="s" * 43,
                ),
            )

        assert exc_info.value.status_code == 400

    def test_native_oauth_start_adds_app_binding_to_signed_state(self):
        from crate.api.auth import oauth_start
        from crate.api.schemas.auth import OAuthStartRequest

        captured_state: dict[str, Any] = {}
        request = self._request(headers=[(b"x-crate-app", b"listen-android")])
        with (
            patch("crate.api.auth._provider_available", return_value=True),
            patch(
                "crate.api.auth._build_oauth_state",
                side_effect=lambda **kwargs: (
                    captured_state.update(kwargs)
                    or ("state-token", "provider-verifier")
                ),
            ),
            patch("crate.api.auth._pkce_challenge", return_value="provider-challenge"),
            patch.dict(
                "os.environ",
                {
                    "GOOGLE_CLIENT_ID": "google-client",
                    "NATIVE_OAUTH_EXCHANGE_ENABLED": "true",
                },
                clear=False,
            ),
        ):
            oauth_start(
                request,
                "google",
                OAuthStartRequest(
                    return_to="cratemusic://oauth/callback",
                    native_code_challenge="c" * 43,
                    native_state="s" * 43,
                ),
            )

        assert captured_state["native_code_challenge"] == "c" * 43
        assert captured_state["native_state"] == "s" * 43
        assert captured_state["app_id"] == "listen-android"

    def test_native_oauth_start_accepts_isolated_debug_callback(self):
        from crate.api.auth import oauth_start
        from crate.api.schemas.auth import OAuthStartRequest

        captured_state: dict[str, Any] = {}
        request = self._request(headers=[(b"x-crate-app", b"listen-android")])
        with (
            patch("crate.api.auth._provider_available", return_value=True),
            patch(
                "crate.api.auth._build_oauth_state",
                side_effect=lambda **kwargs: (
                    captured_state.update(kwargs)
                    or ("state-token", "provider-verifier")
                ),
            ),
            patch("crate.api.auth._pkce_challenge", return_value="provider-challenge"),
            patch.dict(
                "os.environ",
                {
                    "GOOGLE_CLIENT_ID": "google-client",
                    "NATIVE_OAUTH_EXCHANGE_ENABLED": "true",
                },
                clear=False,
            ),
        ):
            oauth_start(
                request,
                "google",
                OAuthStartRequest(
                    return_to="cratemusic-dbg://oauth/callback",
                    native_code_challenge="c" * 43,
                    native_state="s" * 43,
                ),
            )

        assert captured_state["return_to"] == "cratemusic-dbg://oauth/callback"

    def test_oauth_link_uses_link_mode_for_current_user(self):
        from urllib.parse import parse_qs, urlparse

        from crate.api.auth import oauth_link
        from crate.api.schemas.auth import OAuthStartRequest

        captured_state: dict[str, Any] = {}
        request = self._request()
        request.state.user = {"id": 7, "email": "admin@cratemusic.app", "role": "admin"}

        with (
            patch("crate.api.auth._provider_available", return_value=True),
            patch(
                "crate.api.auth._build_oauth_state",
                side_effect=lambda **kwargs: (
                    captured_state.update(kwargs) or ("state-token", "verifier")
                ),
            ),
            patch("crate.api.auth._pkce_challenge", return_value="challenge"),
            patch.dict("os.environ", {"GOOGLE_CLIENT_ID": "google-client"}),
        ):
            result = _run(
                oauth_link(
                    request,
                    "google",
                    OAuthStartRequest(
                        return_to="https://listen.lespedants.org/settings"
                    ),
                )
            )

        assert result["provider"] == "google"
        query = parse_qs(urlparse(result["login_url"]).query)
        assert query["prompt"] == ["select_account"]
        assert "access_type" not in query
        assert captured_state["mode"] == "link"
        assert captured_state["user_id"] == 7

    def test_oauth_link_requires_authentication(self):
        from fastapi import HTTPException

        from crate.api.auth import oauth_link
        from crate.api.schemas.auth import OAuthStartRequest

        request = self._request()
        request.state.user = None

        with pytest.raises(HTTPException) as exc_info:
            _run(
                oauth_link(request, "google", OAuthStartRequest(return_to="/settings"))
            )

        assert exc_info.value.status_code == 401

    def test_provider_login_urls_keep_https_behind_proxy(self):
        from crate.api.auth import _provider_status

        request = self._request(headers=[(b"host", b"listen.lespedants.org")])

        with (
            patch.dict(
                "os.environ",
                {
                    "DOMAIN": "lespedants.org",
                    "GOOGLE_CLIENT_ID": "id",
                    "GOOGLE_CLIENT_SECRET": "secret",
                },
            ),
            patch("crate.api.auth.get_setting", return_value=None),
        ):
            providers = _provider_status(request)

        assert (
            providers["google"]["login_url"]
            == "https://listen.lespedants.org/api/auth/google"
        )

    def test_oauth_start_infers_listen_web_from_return_to(self):
        from crate.api.auth import oauth_start
        from crate.api.schemas.auth import OAuthStartRequest

        captured_state: dict[str, Any] = {}
        request = self._request()
        request.state.user = None

        with (
            patch("crate.api.auth._provider_available", return_value=True),
            patch(
                "crate.api.auth._build_oauth_state",
                side_effect=lambda **kwargs: (
                    captured_state.update(kwargs) or ("state-token", "verifier")
                ),
            ),
            patch("crate.api.auth._pkce_challenge", return_value="challenge"),
            patch.dict("os.environ", {"GOOGLE_CLIENT_ID": "google-client"}),
        ):
            _run(
                oauth_start(
                    request,
                    "google",
                    OAuthStartRequest(
                        return_to="https://listen.lespedants.org/auth/callback"
                    ),
                )
            )

        assert captured_state["app_id"] == "listen-web"

    def test_oauth_start_infers_listen_native_from_deep_link(self):
        from crate.api.auth import oauth_start
        from crate.api.schemas.auth import OAuthStartRequest

        captured_state: dict[str, Any] = {}
        request = self._request()
        request.state.user = None

        with (
            patch("crate.api.auth._provider_available", return_value=True),
            patch(
                "crate.api.auth._build_oauth_state",
                side_effect=lambda **kwargs: (
                    captured_state.update(kwargs) or ("state-token", "verifier")
                ),
            ),
            patch("crate.api.auth._pkce_challenge", return_value="challenge"),
            patch.dict("os.environ", {"GOOGLE_CLIENT_ID": "google-client"}),
        ):
            _run(
                oauth_start(
                    request,
                    "google",
                    OAuthStartRequest(
                        return_to="cratemusic://oauth/callback",
                        native_code_challenge="a" * 43,
                        native_state="b" * 32,
                    ),
                )
            )

        assert captured_state["app_id"] == "listen-native"

    @patch.dict("os.environ", {"DOMAIN": "lespedants.org"}, clear=False)
    def test_native_oauth_callback_uses_listen_origin(self):
        from crate.api.auth import _oauth_callback_url

        assert (
            _oauth_callback_url("google", "cratemusic://oauth/callback")
            == "https://listen.lespedants.org/api/auth/oauth/google/callback"
        )

    @patch.dict("os.environ", {"DOMAIN": "lespedants.org"}, clear=False)
    def test_tauri_native_oauth_callback_uses_listen_origin(self):
        from crate.api.auth import _oauth_callback_url

        assert (
            _oauth_callback_url(
                "google",
                "cratemusic://oauth/callback",
                app_id="listen-tauri",
            )
            == "https://listen.lespedants.org/api/auth/oauth/google/callback"
        )

    def test_validate_native_oauth_start_accepts_tauri_app_id(self):
        from crate.api.auth import _validate_native_oauth_start

        with patch(
            "crate.api.native_oauth_auth.native_oauth_exchange_enabled",
            return_value=True,
        ):
            assert (
                _validate_native_oauth_start(
                    app_id="listen-tauri",
                    mode="login",
                    return_to="cratemusic://oauth/callback",
                    challenge="a" * 43,
                    state="b" * 32,
                )
                is True
            )

    def test_validate_native_oauth_start_rejects_tauri_without_pkce(self):
        from crate.api.auth import _validate_native_oauth_start

        with (
            patch(
                "crate.api.native_oauth_auth.native_oauth_exchange_enabled",
                return_value=True,
            ),
            pytest.raises(Exception) as exc_info,
        ):
            _validate_native_oauth_start(
                app_id="listen-tauri",
                mode="login",
                return_to="cratemusic://oauth/callback",
                challenge=None,
                state=None,
            )

        assert getattr(exc_info.value, "status_code", None) == 426

    def test_validate_native_oauth_start_rejects_custom_callback_without_pkce_for_web_app(
        self,
    ):
        from crate.api.auth import _validate_native_oauth_start

        with pytest.raises(Exception) as exc_info:
            _validate_native_oauth_start(
                app_id="listen-web",
                mode="login",
                return_to="cratemusic://oauth/callback",
                challenge=None,
                state=None,
            )

        assert getattr(exc_info.value, "status_code", None) == 426

    def test_native_oauth_secure_flow_is_enabled_by_default(self):
        from crate.api.auth import _native_oauth_exchange_enabled

        with patch.dict("os.environ", {}, clear=True):
            assert _native_oauth_exchange_enabled() is True

    def test_oauth_start_preserves_tauri_app_id_from_query(self):
        from crate.api.auth import oauth_start
        from crate.api.schemas.auth import OAuthStartRequest

        captured_state: dict[str, Any] = {}
        request = self._request(query_string=b"app_id=listen-tauri")
        request.state.user = None

        with (
            patch("crate.api.auth._provider_available", return_value=True),
            patch(
                "crate.api.auth._build_oauth_state",
                side_effect=lambda **kwargs: (
                    captured_state.update(kwargs) or ("state-token", "verifier")
                ),
            ),
            patch("crate.api.auth._pkce_challenge", return_value="challenge"),
            patch.dict("os.environ", {"GOOGLE_CLIENT_ID": "google-client"}),
        ):
            _run(
                oauth_start(
                    request,
                    "google",
                    OAuthStartRequest(
                        return_to="cratemusic://oauth/callback",
                        native_code_challenge="a" * 43,
                        native_state="b" * 32,
                    ),
                )
            )

        assert captured_state["app_id"] == "listen-tauri"

    def test_listen_tauri_is_native_listen_app_id(self):
        from crate.api.auth import _is_native_listen_app_id

        assert _is_native_listen_app_id("listen-tauri") is True


class TestAuthUserAvatarProxy:
    @staticmethod
    def _request() -> Request:
        request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/auth/users/7/avatar",
                "query_string": b"",
                "headers": [],
                "client": ("127.0.0.1", 12345),
                "scheme": "http",
                "server": ("listen.lespedants.org", 80),
            }
        )
        request.state.user = {"id": 1, "email": "user@test.com", "role": "user"}
        return request

    def test_auth_user_avatar_proxies_google_image(self):
        from crate.api.auth import auth_user_avatar

        upstream = MagicMock(
            status_code=200,
            headers={"content-type": "image/jpeg"},
            content=b"avatar-bytes",
        )
        upstream.iter_content.return_value = [b"avatar-bytes"]

        with (
            patch(
                "crate.api.auth.get_user_by_id",
                return_value={"avatar": "https://lh3.googleusercontent.com/a/avatar"},
            ),
            patch("crate.api.auth.requests.get", return_value=upstream) as get,
        ):
            response = auth_user_avatar(self._request(), 7)

        assert response.body == b"avatar-bytes"
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["cache-control"] == "private, max-age=86400"
        get.assert_called_once()

    def test_auth_user_avatar_rejects_untrusted_hosts(self):
        from fastapi import HTTPException

        from crate.api.auth import auth_user_avatar

        with patch(
            "crate.api.auth.get_user_by_id",
            return_value={"avatar": "https://example.test/avatar.jpg"},
        ):
            with pytest.raises(HTTPException) as exc_info:
                auth_user_avatar(self._request(), 7)

        assert exc_info.value.status_code == 404


@pytest.mark.usefixtures("pending_oauth_verifier")
class TestOAuthCallback:
    @staticmethod
    def _request(path: str = "/api/auth/oauth/google/callback") -> Request:
        return Request(
            {
                "type": "http",
                "method": "GET",
                "path": path,
                "query_string": b"",
                "headers": [],
                "client": ("127.0.0.1", 12345),
                "scheme": "https",
                "server": ("api.example.com", 443),
            }
        )

    @patch.dict("os.environ", {"DOMAIN": "lespedants.org"}, clear=False)
    def test_native_tauri_login_uses_https_fragment_completion_handoff(self):
        from crate.api.auth import oauth_callback

        state = {
            "provider": "google",
            "return_to": "cratemusic://oauth/callback",
            "mode": "login",
            "nonce": "oauth-nonce",
            "app_id": "listen-tauri",
            "native_code_challenge": "c" * 43,
            "native_state": "s" * 43,
        }
        user = {"id": 7, "status": "active"}
        with (
            patch("crate.api.auth._enforce_login_rate_limit"),
            patch("crate.api.auth._clear_failed_login"),
            patch("crate.api.auth._parse_oauth_state", return_value=state),
            patch(
                "crate.api.native_oauth_auth.native_oauth_exchange_enabled",
                return_value=True,
            ),
            patch(
                "crate.api.auth._google_userinfo",
                return_value={"id": "google-user", "email": "user@example.test"},
            ),
            patch("crate.api.auth.get_user_by_external_identity", return_value=user),
            patch(
                "crate.api.auth.issue_native_oauth_handoff",
                return_value="one-time-handoff-code",
            ),
        ):
            response = oauth_callback(
                self._request(),
                "google",
                code="provider-code",
                state="signed-state",
            )

        assert response.headers["location"] == (
            "https://listen.lespedants.org/auth/callback#desktop=tauri"
            "&code=one-time-handoff-code&state=" + "s" * 43
        )

    @patch.dict("os.environ", {"DOMAIN": "lespedants.org"}, clear=False)
    def test_callback_uses_the_stored_verifier_once(self, pending_oauth_verifier):
        from crate.api.auth import oauth_callback

        state = {
            "provider": "google",
            "return_to": "cratemusic://oauth/callback",
            "mode": "login",
            "nonce": "oauth-nonce",
            "app_id": "listen-tauri",
            "native_code_challenge": "c" * 43,
            "native_state": "s" * 43,
        }
        with (
            patch("crate.api.auth._enforce_login_rate_limit"),
            patch("crate.api.auth._clear_failed_login"),
            patch("crate.api.auth._record_failed_login") as record_failure,
            patch("crate.api.auth._parse_oauth_state", return_value=state),
            patch(
                "crate.api.native_oauth_auth.native_oauth_exchange_enabled",
                return_value=True,
            ),
            patch(
                "crate.api.auth._google_userinfo",
                return_value={"id": "google-user", "email": "user@example.test"},
            ) as exchange_provider,
            patch(
                "crate.api.auth.get_user_by_external_identity",
                return_value={"id": 7, "status": "active"},
            ),
            patch(
                "crate.api.auth.issue_native_oauth_handoff",
                return_value="one-time-handoff-code",
            ),
        ):
            response = oauth_callback(
                self._request(), "google", code="provider-code", state="signed-state"
            )
            with pytest.raises(HTTPException) as replay:
                oauth_callback(
                    self._request(),
                    "google",
                    code="provider-code",
                    state="signed-state",
                )

        assert response.status_code in {302, 307}
        exchange_provider.assert_called_once()
        assert exchange_provider.call_args.args[2] == pending_oauth_verifier
        assert replay.value.status_code == 400
        record_failure.assert_called_once()

    @pytest.mark.parametrize("nonce", [None, "unknown-nonce"])
    def test_callback_without_a_stored_verifier_fails_closed(self, nonce):
        from crate.api.auth import oauth_callback

        state = {"provider": "google", "mode": "login", "return_to": None}
        if nonce:
            state["nonce"] = nonce
        with (
            patch("crate.api.auth._enforce_login_rate_limit"),
            patch("crate.api.auth._record_failed_login"),
            patch("crate.api.auth._parse_oauth_state", return_value=state),
            patch("crate.api.auth._google_userinfo") as exchange_provider,
            pytest.raises(HTTPException) as exc_info,
        ):
            oauth_callback(
                self._request(), "google", code="provider-code", state="signed-state"
            )

        assert exc_info.value.status_code == 400
        exchange_provider.assert_not_called()

    def test_google_userinfo_does_not_expose_provider_refresh_token(self):
        from crate.api.auth import (
            GOOGLE_TOKEN_URL,
            GOOGLE_USERINFO_URL,
            _google_userinfo,
        )

        token_response = MagicMock(status_code=200)
        token_response.json.return_value = {
            "access_token": "google-access-token",
            "refresh_token": "google-refresh-token",
        }
        userinfo_response = MagicMock(status_code=200)
        userinfo = {
            "id": "google-sub-123",
            "email": "listener@example.com",
            "name": "Listener",
        }
        userinfo_response.json.return_value = userinfo

        with (
            patch.dict(
                "os.environ",
                {
                    "GOOGLE_CLIENT_ID": "google-client",
                    "GOOGLE_CLIENT_SECRET": "google-secret",
                },
            ),
            patch(
                "crate.api.auth.requests.post", return_value=token_response
            ) as exchange_code,
            patch(
                "crate.api.auth.requests.get", return_value=userinfo_response
            ) as fetch_userinfo,
        ):
            result = _google_userinfo(
                "authorization-code",
                "https://listen.example.com/api/auth/oauth/google/callback",
                "pkce-verifier",
            )

        assert result == userinfo
        assert "refresh_token" not in result
        exchange_code.assert_called_once_with(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": "google-client",
                "client_secret": "google-secret",
                "code": "authorization-code",
                "grant_type": "authorization_code",
                "redirect_uri": "https://listen.example.com/api/auth/oauth/google/callback",
                "code_verifier": "pkce-verifier",
            },
            timeout=10,
        )
        fetch_userinfo.assert_called_once_with(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": "Bearer google-access-token"},
            timeout=10,
        )

    def test_google_callback_reuses_legacy_google_id_user(self):
        from crate.api.auth import oauth_callback

        legacy_user = {
            "id": 42,
            "email": "legacy@test.com",
            "role": "user",
            "username": "legacy",
            "name": "Legacy User",
            "google_id": "google-sub-123",
        }

        with (
            patch(
                "crate.api.auth._parse_oauth_state",
                return_value={
                    "provider": "google",
                    "return_to": "/",
                    "mode": "login",
                    "nonce": "oauth-nonce",
                    "app_id": "listen-web",
                },
            ),
            patch(
                "crate.api.auth._google_userinfo",
                return_value={
                    "id": "google-sub-123",
                    "email": "legacy@test.com",
                    "name": "Legacy User",
                },
            ),
            patch("crate.api.auth.get_user_by_external_identity", return_value=None),
            patch("crate.api.auth.get_user_by_google_id", return_value=legacy_user),
            patch("crate.api.auth.upsert_user_external_identity") as mock_upsert,
            patch("crate.api.auth.update_user_last_login") as mock_last_login,
            patch(
                "crate.api.auth._create_login_session",
                return_value=("jwt-token", {"id": "sess-1"}, "refresh-token"),
            ),
        ):
            response = _run(
                oauth_callback(self._request(), "google", code="code", state="state")
            )

        assert response.headers["location"] == "/"
        mock_upsert.assert_called_once_with(
            legacy_user["id"],
            "google",
            external_user_id="google-sub-123",
            external_username="legacy@test.com",
            status="linked",
            last_error=None,
            metadata={"email": "legacy@test.com"},
        )
        mock_last_login.assert_called_once_with(legacy_user["id"])

    def test_google_link_callback_does_not_store_provider_refresh_token(self):
        from crate.api.auth import oauth_callback

        target_user = {
            "id": 7,
            "email": "listener@example.com",
            "role": "user",
            "username": "listener",
            "name": "Listener",
            "google_id": "google-sub-123",
        }
        provider_profile = {
            "id": "google-sub-123",
            "email": "listener@example.com",
            "name": "Listener",
            "refresh_token": "google-refresh-token",
        }

        with (
            patch("crate.api.auth._enforce_login_rate_limit"),
            patch("crate.api.auth._clear_failed_login"),
            patch(
                "crate.api.auth._parse_oauth_state",
                return_value={
                    "provider": "google",
                    "return_to": "https://listen.example.com/settings",
                    "mode": "link",
                    "user_id": target_user["id"],
                    "nonce": "oauth-nonce",
                },
            ),
            patch("crate.api.auth._google_userinfo", return_value=provider_profile),
            patch("crate.api.auth.get_user_by_external_identity", return_value=None),
            patch("crate.api.auth.get_user_by_google_id", return_value=None),
            patch("crate.api.auth.get_user_by_id", return_value=target_user),
            patch("crate.api.auth._validate_return_to", return_value="/settings"),
            patch("crate.api.auth.upsert_user_external_identity") as upsert_identity,
        ):
            response = _run(
                oauth_callback(self._request(), "google", code="code", state="state")
            )

        assert response.headers["location"] == "/settings"
        upsert_identity.assert_called_once_with(
            target_user["id"],
            "google",
            external_user_id="google-sub-123",
            external_username="listener@example.com",
            status="linked",
            last_error=None,
            metadata={"email": "listener@example.com"},
        )

    def test_native_callback_without_pkce_never_issues_tokens_for_spoofed_web_app(
        self,
    ):
        from fastapi import HTTPException

        from crate.api.auth import oauth_callback

        user = {
            "id": 42,
            "email": "native@test.com",
            "role": "user",
            "username": "native",
            "name": "Native User",
            "status": "active",
        }
        with (
            patch(
                "crate.api.auth._parse_oauth_state",
                return_value={
                    "provider": "google",
                    "return_to": "cratemusic://oauth/callback",
                    "mode": "login",
                    "nonce": "oauth-nonce",
                    "app_id": "listen-web",
                },
            ),
            patch(
                "crate.api.auth._google_userinfo",
                return_value={
                    "id": "google-native",
                    "email": "native@test.com",
                    "name": "Native User",
                },
            ),
            patch(
                "crate.api.auth.get_user_by_external_identity",
                return_value=user,
            ),
            patch("crate.api.auth.update_user_last_login"),
            patch("crate.api.auth._create_login_session") as create_session,
            pytest.raises(HTTPException) as exc_info,
        ):
            _run(oauth_callback(self._request(), "google", code="code", state="state"))

        assert exc_info.value.status_code == 426
        create_session.assert_not_called()

    @pytest.mark.parametrize(
        ("app_id", "expected_location"),
        [
            (
                "listen-android",
                f"cratemusic://oauth/callback?code=one-time-code&state={'s' * 43}",
            ),
            (
                "listen-tauri",
                "https://listen.lespedants.org/auth/callback#desktop=tauri"
                f"&code=one-time-code&state={'s' * 43}",
            ),
        ],
    )
    def test_native_callback_redirects_with_code_only(self, app_id, expected_location):
        from crate.api.auth import oauth_callback

        user = {
            "id": 42,
            "email": "native@test.com",
            "role": "user",
            "username": "native",
            "name": "Native User",
            "status": "active",
        }
        with (
            patch(
                "crate.api.auth._parse_oauth_state",
                return_value={
                    "provider": "google",
                    "return_to": "cratemusic://oauth/callback",
                    "mode": "login",
                    "nonce": "oauth-nonce",
                    "app_id": app_id,
                    "native_code_challenge": "c" * 43,
                    "native_state": "s" * 43,
                },
            ),
            patch(
                "crate.api.auth._google_userinfo",
                return_value={
                    "id": "google-native",
                    "email": "native@test.com",
                    "name": "Native User",
                },
            ),
            patch(
                "crate.api.auth.get_user_by_external_identity",
                return_value=user,
            ),
            patch(
                "crate.api.auth.issue_native_oauth_handoff",
                return_value="one-time-code",
            ) as issue_handoff,
            patch("crate.api.auth.update_user_last_login") as update_last_login,
            patch("crate.api.auth._create_login_session") as create_session,
            patch.dict(
                "os.environ",
                {
                    "NATIVE_OAUTH_EXCHANGE_ENABLED": "true",
                    "DOMAIN": "lespedants.org",
                },
                clear=False,
            ),
        ):
            response = _run(
                oauth_callback(self._request(), "google", code="code", state="state")
            )

        assert response.headers["location"] == expected_location
        assert "token=" not in response.headers["location"]
        assert "refresh_token=" not in response.headers["location"]
        issue_handoff.assert_called_once_with(
            user_id=42,
            app_id=app_id,
            state="s" * 43,
            challenge="c" * 43,
        )
        update_last_login.assert_not_called()
        create_session.assert_not_called()

    @pytest.mark.parametrize("user_id", [None, "not-a-number", True])
    def test_native_link_callback_rejects_invalid_target_user_id(self, user_id):
        from fastapi import HTTPException

        from crate.api.auth import oauth_callback

        with (
            patch(
                "crate.api.auth._parse_oauth_state",
                return_value={
                    "provider": "google",
                    "return_to": "cratemusic://oauth/callback",
                    "mode": "native_link",
                    "nonce": "oauth-nonce",
                    "app_id": "listen-macos",
                    "native_code_challenge": "c" * 43,
                    "native_state": "s" * 43,
                    "user_id": user_id,
                    "session_id": "session-1",
                },
            ),
            patch("crate.api.auth._validate_native_oauth_link_start"),
            patch(
                "crate.api.auth._google_userinfo",
                return_value={
                    "id": "google-native",
                    "email": "native@test.com",
                    "name": "Native User",
                },
            ),
            patch("crate.api.auth.get_user_by_id", return_value={"id": 1}),
            patch("crate.api.auth._ensure_user_active"),
            patch(
                "crate.api.native_oauth_auth.native_oauth_link_session_is_valid",
                return_value=True,
            ),
            patch(
                "crate.api.auth.issue_native_oauth_link_handoff",
                return_value="link-code",
            ),
            patch.dict(
                "os.environ",
                {"NATIVE_OAUTH_EXCHANGE_ENABLED": "true"},
                clear=False,
            ),
            pytest.raises(HTTPException) as exc_info,
        ):
            _run(oauth_callback(self._request(), "google", code="code", state="state"))

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "Missing user for native account linking"

    def test_google_callback_identity_conflict_returns_409(self):
        from fastapi import HTTPException
        from sqlalchemy.exc import IntegrityError

        from crate.api.auth import oauth_callback

        existing_user = {
            "id": 7,
            "email": "conflict@test.com",
            "role": "user",
            "username": "conflict",
            "name": "Conflict User",
            "google_id": None,
        }

        with (
            patch(
                "crate.api.auth._parse_oauth_state",
                return_value={
                    "provider": "google",
                    "return_to": "cratemusic://oauth/callback",
                    "mode": "login",
                    "nonce": "oauth-nonce",
                },
            ),
            patch(
                "crate.api.auth._google_userinfo",
                return_value={
                    "id": "google-sub-999",
                    "email": "conflict@test.com",
                    "name": "Conflict User",
                },
            ),
            patch("crate.api.auth.get_user_by_external_identity", return_value=None),
            patch("crate.api.auth.get_user_by_google_id", return_value=None),
            patch("crate.api.auth.get_user_by_email", return_value=existing_user),
            patch(
                "crate.api.auth.upsert_user_external_identity",
                side_effect=IntegrityError(
                    "INSERT INTO user_external_identities ...",
                    {},
                    Exception(
                        "duplicate key value violates unique constraint idx_user_external_identities_provider_user_id"
                    ),
                ),
            ),
        ):
            with pytest.raises(HTTPException) as exc_info:
                _run(
                    oauth_callback(
                        self._request(), "google", code="code", state="state"
                    )
                )

        assert exc_info.value.status_code == 409
        assert "already linked" in exc_info.value.detail

    def test_google_callback_blocks_new_user_when_registration_is_closed(self):
        from fastapi import HTTPException

        from crate.api.auth import oauth_callback

        def setting(key: str, default: str | None = None):
            return {
                "auth_invite_only": "false",
                "open_registration": "false",
            }.get(key, default)

        with (
            patch(
                "crate.api.auth._parse_oauth_state",
                return_value={
                    "provider": "google",
                    "return_to": "cratemusic://oauth/callback",
                    "mode": "login",
                    "nonce": "oauth-nonce",
                },
            ),
            patch(
                "crate.api.auth._google_userinfo",
                return_value={
                    "id": "google-sub-new",
                    "email": "new-google@test.com",
                    "name": "New Google User",
                },
            ),
            patch("crate.api.auth.get_user_by_external_identity", return_value=None),
            patch("crate.api.auth.get_user_by_google_id", return_value=None),
            patch("crate.api.auth.get_user_by_email", return_value=None),
            patch("crate.api.auth.count_users", return_value=1),
            patch("crate.api.auth.get_setting", side_effect=setting),
            patch("crate.api.auth.create_user") as mock_create_user,
        ):
            with pytest.raises(HTTPException) as exc_info:
                _run(
                    oauth_callback(
                        self._request(), "google", code="code", state="state"
                    )
                )

        assert exc_info.value.status_code == 403
        assert (
            exc_info.value.detail
            == "Invite token required or does not match this email"
        )
        mock_create_user.assert_not_called()

    def test_google_callback_rejects_new_user_without_email(self):
        from fastapi import HTTPException

        from crate.api.auth import oauth_callback

        with (
            patch(
                "crate.api.auth._parse_oauth_state",
                return_value={
                    "provider": "google",
                    "return_to": "cratemusic://oauth/callback",
                    "mode": "login",
                    "nonce": "oauth-nonce",
                },
            ),
            patch(
                "crate.api.auth._google_userinfo",
                return_value={
                    "id": "google-sub-no-email",
                    "name": "No Email User",
                },
            ),
            patch("crate.api.auth.get_user_by_external_identity", return_value=None),
            patch("crate.api.auth.get_user_by_google_id", return_value=None),
            patch("crate.api.auth.create_user") as mock_create_user,
            patch("crate.api.auth.consume_auth_invite") as mock_consume,
        ):
            with pytest.raises(HTTPException) as exc_info:
                _run(
                    oauth_callback(
                        self._request(), "google", code="code", state="state"
                    )
                )

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "OAuth provider did not return an email address"
        mock_create_user.assert_not_called()
        mock_consume.assert_not_called()

    def test_google_callback_allows_new_user_with_invite_when_registration_is_closed(
        self,
    ):
        from crate.api.auth import oauth_callback

        created_user = {
            "id": 43,
            "email": "invited-google@test.com",
            "role": "user",
            "username": "invited",
            "name": "Invited User",
            "google_id": "google-sub-invited",
        }

        def setting(key: str, default: str | None = None):
            return {
                "auth_invite_only": "false",
                "open_registration": "false",
            }.get(key, default)

        with (
            patch(
                "crate.api.auth._parse_oauth_state",
                return_value={
                    "provider": "google",
                    "return_to": "/",
                    "mode": "login",
                    "nonce": "oauth-nonce",
                    "invite_key": "invite-key",
                    "app_id": "listen-web",
                },
            ),
            patch(
                "crate.api.auth._google_userinfo",
                return_value={
                    "id": "google-sub-invited",
                    "email": "invited-google@test.com",
                    "name": "Invited User",
                },
            ),
            patch("crate.api.auth.get_user_by_external_identity", return_value=None),
            patch("crate.api.auth.get_user_by_google_id", return_value=None),
            patch("crate.api.auth.get_user_by_email", return_value=None),
            patch("crate.api.auth.count_users", return_value=1),
            patch("crate.api.auth.get_setting", side_effect=setting),
            patch(
                "crate.api.auth._retrieve_oauth_invite_token",
                return_value="invite-token",
            ) as mock_retrieve,
            patch(
                "crate.api.auth.consume_auth_invite", return_value=True
            ) as mock_consume,
            patch(
                "crate.api.auth.create_user", return_value=created_user
            ) as mock_create_user,
            patch("crate.api.auth.upsert_user_external_identity") as mock_upsert,
            patch("crate.api.auth.update_user_last_login"),
            patch(
                "crate.api.auth._create_login_session",
                return_value=("jwt-token", {"id": "sess-1"}, "refresh-token"),
            ),
        ):
            response = _run(
                oauth_callback(self._request(), "google", code="code", state="state")
            )

        assert response.headers["location"] == "/"
        mock_retrieve.assert_called_once_with("invite-key")
        mock_consume.assert_called_once_with(
            "invite-token", email="invited-google@test.com"
        )
        mock_create_user.assert_called_once()
        mock_upsert.assert_called_once()


class TestLoginSessionExpiry:
    @staticmethod
    def _request(headers: list[tuple[bytes, bytes]] | None = None) -> Request:
        return Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/auth/login",
                "query_string": b"",
                "headers": headers or [],
                "client": ("127.0.0.1", 12345),
                "scheme": "https",
                "server": ("listen.lespedants.org", 443),
            }
        )

    def test_listen_sessions_last_at_least_30_days(self):
        from crate.api.auth import _create_login_session
        from crate.auth import LISTEN_ACCESS_TOKEN_EXPIRY_HOURS

        user = {
            "id": 7,
            "email": "listener@test.com",
            "role": "user",
            "username": "listener",
            "name": "Listener",
        }
        captured: dict[str, Any] = {}

        def fake_create_session(
            session_id: str, user_id: int, expires_at: str, **kwargs
        ):
            captured["session_id"] = session_id
            captured["user_id"] = user_id
            captured["expires_at"] = expires_at
            captured["kwargs"] = kwargs
            return {"id": session_id, "expires_at": expires_at}

        before = datetime.now(timezone.utc)
        with (
            patch("crate.api.auth.create_session", side_effect=fake_create_session),
            patch(
                "crate.api.auth.create_jwt", return_value="jwt-token"
            ) as mock_create_jwt,
            patch(
                "crate.api.auth.create_refresh_jwt", return_value="refresh-token"
            ) as mock_create_refresh,
        ):
            token, session, refresh_token = _create_login_session(
                user,
                self._request(
                    headers=[
                        (b"x-crate-app", b"listen-web"),
                        (b"x-device-fingerprint", b"device-123"),
                    ]
                ),
            )

        expires_at = datetime.fromisoformat(captured["expires_at"])
        assert token == "jwt-token"
        assert refresh_token == "refresh-token"
        assert session["id"] == captured["session_id"]
        assert expires_at - before >= timedelta(days=30) - timedelta(seconds=2)
        assert captured["kwargs"]["app_id"] == "listen-web"
        assert captured["kwargs"]["device_fingerprint"] == "device-123"
        assert (
            mock_create_jwt.call_args.kwargs["expires_in_hours"]
            == LISTEN_ACCESS_TOKEN_EXPIRY_HOURS
        )
        assert mock_create_refresh.called

    def test_admin_sessions_keep_default_one_day_expiry(self):
        from crate.api.auth import _create_login_session
        from crate.auth import JWT_EXPIRY_HOURS

        user = {
            "id": 1,
            "email": "admin@test.com",
            "role": "admin",
            "username": "admin",
            "name": "Admin",
        }
        captured: dict[str, Any] = {}

        def fake_create_session(
            session_id: str, user_id: int, expires_at: str, **kwargs
        ):
            captured["expires_at"] = expires_at
            captured["kwargs"] = kwargs
            return {"id": session_id, "expires_at": expires_at}

        before = datetime.now(timezone.utc)
        with (
            patch("crate.api.auth.create_session", side_effect=fake_create_session),
            patch(
                "crate.api.auth.create_jwt", return_value="jwt-token"
            ) as mock_create_jwt,
        ):
            _token, _session, refresh_token = _create_login_session(
                user,
                self._request(headers=[(b"host", b"admin.lespedants.org")]),
            )

        expires_at = datetime.fromisoformat(captured["expires_at"])
        assert (
            timedelta(hours=JWT_EXPIRY_HOURS) - timedelta(seconds=2)
            <= expires_at - before
            <= timedelta(hours=JWT_EXPIRY_HOURS, seconds=2)
        )
        assert captured["kwargs"]["app_id"] is None
        assert refresh_token is None
        assert mock_create_jwt.call_args.kwargs["expires_in_hours"] == JWT_EXPIRY_HOURS


# ── API endpoint tests ─────────────────────────────────────────────


class TestLoginEndpoint:
    def test_login_success(self, test_app):
        fake_user = {
            "id": 1,
            "email": "test@test.com",
            "name": "Test",
            "avatar": None,
            "role": "admin",
            "username": "admin",
            "password_hash": "$2b$12$realhashdoesntmatterhere",
        }
        fake_session = {
            "id": "sess-123",
            "expires_at": datetime.now(timezone.utc).isoformat(),
        }
        with (
            patch("crate.api.auth.get_user_by_email", return_value=fake_user),
            patch("crate.api.auth.get_setting", return_value=None),
            patch("crate.api.auth.verify_password", return_value=True),
            patch("crate.api.auth.update_user_last_login"),
            patch(
                "crate.api.auth._create_login_session",
                return_value=("fake-jwt", fake_session, None),
            ),
        ):
            resp = test_app.post(
                "/api/auth/login", json={"email": "test@test.com", "password": "pass"}
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["email"] == "test@test.com"
            assert data["session"]["id"] == "sess-123"
            # Cookie is set with secure=True so TestClient (HTTP) may not expose it in resp.cookies;
            # check the Set-Cookie header directly
            set_cookie = resp.headers.get("set-cookie", "")
            assert "crate_session" in set_cookie

    def test_login_sets_a_secure_lax_session_cookie_by_default(
        self, test_app, monkeypatch
    ):
        monkeypatch.setenv("DOMAIN", "lespedants.org")
        for key in (
            "CRATE_AUTH_COOKIE_DOMAIN",
            "CRATE_AUTH_COOKIE_SECURE",
            "CRATE_AUTH_COOKIE_SAMESITE",
        ):
            monkeypatch.delenv(key, raising=False)
        fake_user = {
            "id": 1,
            "email": "test@test.com",
            "name": "Test",
            "avatar": None,
            "role": "admin",
            "username": "admin",
            "password_hash": "$2b$12$realhashdoesntmatterhere",
        }
        fake_session = {
            "id": "sess-123",
            "expires_at": datetime.now(timezone.utc).isoformat(),
        }
        with (
            patch("crate.api.auth.get_user_by_email", return_value=fake_user),
            patch("crate.api.auth.get_setting", return_value=None),
            patch("crate.api.auth.verify_password", return_value=True),
            patch("crate.api.auth.update_user_last_login"),
            patch(
                "crate.api.auth._create_login_session",
                return_value=("fake-jwt", fake_session, None),
            ),
        ):
            resp = test_app.post(
                "/api/auth/login",
                json={"email": "test@test.com", "password": "pass"},
                headers={
                    "x-forwarded-host": "admin.lespedants.org",
                    "x-forwarded-proto": "https",
                },
            )

        assert resp.status_code == 200
        session_cookies = [
            value
            for value in resp.headers.get_list("set-cookie")
            if value.startswith("crate_session=fake-jwt")
        ]
        assert len(session_cookies) == 1
        assert "Secure" in session_cookies[0]
        assert "SameSite=lax" in session_cookies[0]

    def test_set_login_cookies_clears_stale_auth_cookie_variants(self):
        from crate.api import auth

        response = Response()
        request = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/auth/login",
                "headers": [(b"x-crate-app", b"listen-web")],
                "query_string": b"",
                "client": ("testclient", 50000),
                "server": ("testserver", 80),
                "scheme": "http",
            }
        )

        auth._set_login_cookies(
            response,
            request,
            "new-access-token",
            "new-refresh-token",
            app_id="listen-web",
        )

        set_cookies = [
            value.decode("latin1")
            for key, value in response.raw_headers
            if key == b"set-cookie"
        ]
        assert any(
            cookie.startswith('crate_session=""') and "Max-Age=0" in cookie
            for cookie in set_cookies
        )
        assert any(
            cookie.startswith('crate_session_listen=""') and "Max-Age=0" in cookie
            for cookie in set_cookies
        )
        assert any(
            cookie.startswith('crate_refresh_listen=""') and "Max-Age=0" in cookie
            for cookie in set_cookies
        )
        assert any(
            cookie.startswith("crate_session_listen=new-access-token")
            for cookie in set_cookies
        )
        assert any(
            cookie.startswith("crate_refresh_listen=new-refresh-token")
            for cookie in set_cookies
        )

    def test_login_wrong_password(self, test_app):
        fake_user = {
            "id": 1,
            "email": "test@test.com",
            "name": "Test",
            "avatar": None,
            "role": "admin",
            "password_hash": "somehash",
        }
        with (
            patch("crate.api.auth.get_user_by_email", return_value=fake_user),
            patch("crate.api.auth.get_setting", return_value=None),
            patch("crate.api.auth.verify_password", return_value=False),
        ):
            resp = test_app.post(
                "/api/auth/login", json={"email": "test@test.com", "password": "wrong"}
            )
            assert resp.status_code == 401

    def test_login_unknown_email(self, test_app):
        with (
            patch("crate.api.auth.get_user_by_email", return_value=None),
            patch("crate.api.auth.get_setting", return_value=None),
        ):
            resp = test_app.post(
                "/api/auth/login", json={"email": "nobody@x.com", "password": "x"}
            )
            assert resp.status_code == 401

    def test_login_rate_limit_blocks_repeated_failures(self, test_app):
        from crate.api import auth as auth_api

        auth_api._login_failure_memory.clear()
        try:
            with (
                patch.dict(
                    "os.environ",
                    {
                        "CRATE_LOGIN_RATE_LIMIT_MAX_ATTEMPTS": "2",
                        "CRATE_LOGIN_RATE_LIMIT_WINDOW_SECONDS": "300",
                    },
                    clear=False,
                ),
                patch("crate.api.auth._get_rate_limit_redis", return_value=None),
                patch("crate.api.auth.get_user_by_email", return_value=None),
                patch("crate.api.auth.get_setting", return_value=None),
            ):
                first = test_app.post(
                    "/api/auth/login",
                    json={"email": "limited@test.com", "password": "x"},
                )
                second = test_app.post(
                    "/api/auth/login",
                    json={"email": "limited@test.com", "password": "x"},
                )
                third = test_app.post(
                    "/api/auth/login",
                    json={"email": "limited@test.com", "password": "x"},
                )

            assert first.status_code == 401
            assert second.status_code == 401
            assert third.status_code == 429
        finally:
            auth_api._login_failure_memory.clear()


class TestRefreshEndpoint:
    def test_refresh_issues_new_listen_access_and_refresh_tokens(self, test_app):
        from crate.auth import LISTEN_ACCESS_TOKEN_EXPIRY_HOURS

        expires_at = datetime.now(timezone.utc) + timedelta(days=30)
        session = {
            "id": "sess-123",
            "user_id": 7,
            "expires_at": expires_at,
            "revoked_at": None,
            "app_id": "listen-android",
            "device_label": "Android (Listen)",
            "device_fingerprint": "device-123",
        }
        user = {
            "id": 7,
            "email": "listener@test.com",
            "role": "user",
            "username": "listener",
            "name": "Listener",
        }

        with (
            patch(
                "crate.api.auth.verify_refresh_jwt",
                return_value={"user_id": 7, "sid": "sess-123"},
            ),
            patch("crate.api.auth.get_session", return_value=session),
            patch("crate.api.auth.get_user_by_id", return_value=user),
            patch("crate.api.auth.touch_session", return_value=session),
            patch(
                "crate.api.auth.create_jwt", return_value="new-access"
            ) as mock_create_jwt,
            patch("crate.api.auth.create_refresh_jwt", return_value="new-refresh"),
        ):
            resp = test_app.post(
                "/api/auth/refresh",
                json={"refresh_token": "old-refresh"},
                headers={
                    "x-crate-app": "listen-android",
                    "x-device-fingerprint": "device-123",
                },
            )

        assert resp.status_code == 200
        assert resp.json()["token"] == "new-access"
        assert resp.json()["refresh_token"] == "new-refresh"
        assert resp.json()["session"]["id"] == "sess-123"
        assert (
            mock_create_jwt.call_args.kwargs["expires_in_hours"]
            == LISTEN_ACCESS_TOKEN_EXPIRY_HOURS
        )


class TestRegisterEndpoint:
    def test_first_user_no_auth_needed(self, test_app):
        """First user registration should work without admin auth."""
        fake_user = {
            "id": 1,
            "email": "new@test.com",
            "name": "New",
            "avatar": None,
            "role": "user",
            "username": None,
        }
        fake_session = {"id": "sess123", "user_id": 1}

        with (
            patch("crate.api.auth.count_users", return_value=0),
            patch("crate.api.auth.get_setting", return_value=None),
            patch("crate.api.auth.get_user_by_email", return_value=None),
            patch("crate.api.auth.hash_password", return_value="hashed"),
            patch("crate.api.auth.create_user", return_value=fake_user),
            patch("crate.api.auth.update_user_last_login"),
            patch("crate.api.auth.create_session", return_value=fake_session),
            patch("crate.api.auth.create_jwt", return_value="jwt-token"),
        ):
            resp = test_app.post(
                "/api/auth/register",
                json={"email": "new@test.com", "password": "secretpw1"},
            )
            assert resp.status_code == 201

    def test_duplicate_email_returns_409(self, test_app):
        existing_user = {"id": 1, "email": "taken@test.com"}

        with (
            patch("crate.api.auth.count_users", return_value=0),
            patch("crate.api.auth.get_setting", return_value=None),
            patch("crate.api.auth.get_user_by_email", return_value=existing_user),
        ):
            resp = test_app.post(
                "/api/auth/register",
                json={"email": "taken@test.com", "password": "longpassword1"},
            )
            assert resp.status_code == 409

    def test_invite_allows_registration_when_registration_is_closed(self, test_app):
        fake_user = {
            "id": 2,
            "email": "invited@test.com",
            "name": None,
            "avatar": None,
            "role": "user",
            "username": None,
        }
        fake_session = {"id": "sess456", "user_id": 2}

        def setting(key: str, default: str | None = None):
            return {
                "open_registration": "false",
                "auth_invite_only": "false",
            }.get(key, default)

        with (
            patch("crate.api.auth.count_users", return_value=1),
            patch("crate.api.auth.get_setting", side_effect=setting),
            patch("crate.api.auth._request_user_is_admin", return_value=False),
            patch(
                "crate.api.auth.consume_auth_invite", return_value=True
            ) as mock_consume,
            patch("crate.api.auth.get_user_by_email", return_value=None),
            patch("crate.api.auth.hash_password", return_value="hashed"),
            patch("crate.api.auth.create_user", return_value=fake_user),
            patch("crate.api.auth.update_user_last_login"),
            patch("crate.api.auth.create_session", return_value=fake_session),
            patch("crate.api.auth.create_jwt", return_value="jwt-token"),
        ):
            resp = test_app.post(
                "/api/auth/register",
                json={
                    "email": "invited@test.com",
                    "password": "longpassword1",
                    "invite_token": "invite-token",
                },
            )

        assert resp.status_code == 201
        mock_consume.assert_called_once_with("invite-token", email="invited@test.com")

    def test_closed_registration_does_not_consume_invite_for_short_password(
        self, test_app
    ):
        def setting(key: str, default: str | None = None):
            return {
                "open_registration": "false",
                "auth_invite_only": "false",
            }.get(key, default)

        with (
            patch("crate.api.auth.count_users", return_value=1),
            patch("crate.api.auth.get_setting", side_effect=setting),
            patch("crate.api.auth._request_user_is_admin", return_value=False),
            patch("crate.api.auth.consume_auth_invite") as mock_consume,
        ):
            resp = test_app.post(
                "/api/auth/register",
                json={
                    "email": "invited@test.com",
                    "password": "short",
                    "invite_token": "invite-token",
                },
            )

        assert resp.status_code == 400
        mock_consume.assert_not_called()

    def test_closed_registration_does_not_consume_invite_for_duplicate_email(
        self, test_app
    ):
        existing_user = {"id": 7, "email": "invited@test.com"}

        def setting(key: str, default: str | None = None):
            return {
                "open_registration": "false",
                "auth_invite_only": "false",
            }.get(key, default)

        with (
            patch("crate.api.auth.count_users", return_value=1),
            patch("crate.api.auth.get_setting", side_effect=setting),
            patch("crate.api.auth._request_user_is_admin", return_value=False),
            patch("crate.api.auth.get_user_by_email", return_value=existing_user),
            patch("crate.api.auth.consume_auth_invite") as mock_consume,
        ):
            resp = test_app.post(
                "/api/auth/register",
                json={
                    "email": "invited@test.com",
                    "password": "longpassword1",
                    "invite_token": "invite-token",
                },
            )

        assert resp.status_code == 409
        mock_consume.assert_not_called()


class TestAdminCreateUser:
    def test_admin_create_user_rejects_short_password(self, test_app):
        resp = test_app.post(
            "/api/auth/users",
            json={
                "email": "short-password@test.com",
                "password": "short",
                "role": "user",
            },
        )

        assert resp.status_code == 400
        assert resp.json()["detail"] == "Password must be at least 8 characters"


class TestAuthMiddleware:
    """Test the AuthMiddleware without mocking (test_app mocks it, so we test the class directly)."""

    def test_require_auth_raises_401_when_no_user(self):
        from crate.api.auth import _require_auth
        from fastapi import HTTPException

        mock_request = MagicMock()
        mock_request.state.user = None
        with pytest.raises(HTTPException) as exc_info:
            _require_auth(mock_request)
        assert exc_info.value.status_code == 401

    def test_require_admin_raises_403_for_non_admin(self):
        from crate.api.auth import _require_admin
        from fastapi import HTTPException

        mock_request = MagicMock()
        mock_request.state.user = {"id": 1, "email": "a@b.com", "role": "user"}
        with pytest.raises(HTTPException) as exc_info:
            _require_admin(mock_request)
        assert exc_info.value.status_code == 403

    def test_require_admin_passes_for_admin(self):
        from crate.api.auth import _require_admin

        mock_request = MagicMock()
        mock_request.state.user = {"id": 1, "email": "a@b.com", "role": "admin"}
        user = _require_admin(mock_request)
        assert user["role"] == "admin"

    @patch(
        "crate.auth._get_jwt_secret", return_value="test-secret-key-1234-12345678901234"
    )
    def test_auth_middleware_does_not_touch_session_on_authenticated_reads(
        self, _mock_secret
    ):
        from crate.api.auth import AuthMiddleware
        from crate.auth import create_jwt

        token = create_jwt(1, "admin@cratemusic.app", "admin", session_id="sess-123")

        app = FastAPI()
        app.add_middleware(AuthMiddleware)

        @app.get("/ping")
        def ping(request: Request):
            return {"user": request.state.user["email"]}

        with (
            patch(
                "crate.api.auth_cache.get_cached_session",
                return_value={
                    "id": "sess-123",
                    "user_id": 1,
                    "expires_at": datetime.now(timezone.utc) + timedelta(hours=1),
                    "revoked_at": None,
                },
            ),
            patch(
                "crate.api.auth_cache.get_cached_user",
                return_value={
                    "id": 1,
                    "email": "admin@cratemusic.app",
                    "role": "admin",
                },
            ),
            patch("crate.api.auth.touch_session") as mock_touch,
        ):
            with TestClient(app) as client:
                client.cookies.set("crate_session", token)
                response = client.get("/ping")

        assert response.status_code == 200
        assert response.json()["user"] == "admin@cratemusic.app"
        mock_touch.assert_not_called()

    @patch(
        "crate.auth._get_jwt_secret", return_value="test-secret-key-1234-12345678901234"
    )
    def test_auth_middleware_accepts_listen_cookie_without_origin_hint(
        self, _mock_secret
    ):
        from crate.api.auth import AuthMiddleware
        from crate.auth import create_jwt

        token = create_jwt(1, "admin@cratemusic.app", "admin", session_id="sess-123")

        app = FastAPI()
        app.add_middleware(AuthMiddleware)

        @app.get("/asset")
        def asset(request: Request):
            return {"user": request.state.user["email"]}

        with (
            patch(
                "crate.api.auth_cache.get_cached_session",
                return_value={
                    "id": "sess-123",
                    "user_id": 1,
                    "expires_at": datetime.now(timezone.utc) + timedelta(hours=1),
                    "revoked_at": None,
                },
            ),
            patch(
                "crate.api.auth_cache.get_cached_user",
                return_value={
                    "id": 1,
                    "email": "admin@cratemusic.app",
                    "role": "admin",
                },
            ),
        ):
            with TestClient(app) as client:
                client.cookies.set("crate_session_listen", token)
                response = client.get("/asset")

        assert response.status_code == 200
        assert response.json()["user"] == "admin@cratemusic.app"

    @patch(
        "crate.auth._get_jwt_secret", return_value="test-secret-key-1234-12345678901234"
    )
    def test_auth_middleware_falls_back_when_preferred_cookie_is_stale(
        self, _mock_secret
    ):
        from crate.api.auth import AuthMiddleware
        from crate.auth import create_jwt

        stale_token = create_jwt(
            1,
            "admin@cratemusic.app",
            "admin",
            session_id="stale-session",
        )
        valid_token = create_jwt(
            1,
            "admin@cratemusic.app",
            "admin",
            session_id="valid-session",
        )

        app = FastAPI()
        app.add_middleware(AuthMiddleware)

        @app.get("/asset")
        def asset(request: Request):
            return {"user": request.state.user["email"]}

        def get_session(session_id):
            if session_id == "valid-session":
                return {
                    "id": "valid-session",
                    "user_id": 1,
                    "expires_at": datetime.now(timezone.utc) + timedelta(hours=1),
                    "revoked_at": None,
                }
            return None

        with (
            patch("crate.api.auth_cache.get_cached_session", side_effect=get_session),
            patch(
                "crate.api.auth_cache.get_cached_user",
                return_value={
                    "id": 1,
                    "email": "admin@cratemusic.app",
                    "role": "admin",
                },
            ),
        ):
            with TestClient(app) as client:
                client.cookies.set("crate_session_listen", stale_token)
                client.cookies.set("crate_session", valid_token)
                response = client.get("/asset", headers={"X-Crate-App": "listen-web"})

        assert response.status_code == 200
        assert response.json()["user"] == "admin@cratemusic.app"

    @staticmethod
    def _remote_user_request(headers: dict[str, str]) -> Request:
        return Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/protected",
                "query_string": b"",
                "headers": [
                    (key.lower().encode(), value.encode())
                    for key, value in headers.items()
                ],
                "client": ("172.18.0.10", 12345),
                "scheme": "http",
                "server": ("crate-api", 8585),
            }
        )

    def test_auth_middleware_ignores_remote_user_without_shared_secret(self):
        from crate.api.auth import AuthMiddleware

        request = self._remote_user_request(
            {
                "Remote-User": "admin@cratemusic.app",
                "Remote-Role": "admin",
            }
        )

        with patch.dict(
            "os.environ",
            {"FORWARD_AUTH_SECRET": "", "CRATE_FORWARD_AUTH_SECRET": ""},
            clear=False,
        ):
            user = _run(AuthMiddleware(lambda *_args: None).resolve_user(request))

        assert user is None

    def test_auth_middleware_accepts_remote_user_with_shared_secret(self):
        from crate.api.auth import AuthMiddleware

        request = self._remote_user_request(
            {
                "Remote-User": "admin@cratemusic.app",
                "Remote-Role": "admin",
                "X-Forward-Auth-Secret": "shared-secret",
            }
        )

        with patch.dict(
            "os.environ", {"FORWARD_AUTH_SECRET": "shared-secret"}, clear=False
        ):
            user = _run(AuthMiddleware(lambda *_args: None).resolve_user(request))

        assert user == {
            "id": None,
            "email": "admin@cratemusic.app",
            "role": "admin",
        }


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")
class TestAuthIntegration:
    @pytest.fixture
    def real_auth_client(self, pg_db, tmp_path):
        from fastapi.testclient import TestClient

        mock_config = {
            "library_path": str(tmp_path),
            "audio_extensions": [".flac", ".mp3", ".m4a"],
            "exclude_dirs": [],
        }

        with patch("crate.api._deps.load_config", return_value=mock_config):
            from crate.api import create_app

            app = create_app()
            with TestClient(app) as client:
                yield client

    def test_pg_db_seeds_default_admin(self, pg_db):
        admin = pg_db.get_user_by_email("admin@cratemusic.app")

        assert admin is not None
        assert admin["username"] == "admin"
        assert admin["role"] == "admin"
        assert admin["password_hash"]

    def test_login_seeded_admin_creates_session(self, real_auth_client, pg_db):
        admin = pg_db.get_user_by_email("admin@cratemusic.app")

        resp = real_auth_client.post(
            "/api/auth/login",
            json={"email": "admin@cratemusic.app", "password": "admin"},
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["email"] == "admin@cratemusic.app"
        assert data["session"]["id"]

        sessions = pg_db.list_sessions(admin["id"])
        assert any(session["id"] == data["session"]["id"] for session in sessions)

    def test_create_session_reuses_active_listen_device_fingerprint(self, pg_db):
        user = pg_db.create_user("session-device@test.com")
        now = datetime.now(timezone.utc)

        first = pg_db.create_session(
            "listen-a",
            user["id"],
            (now + timedelta(days=30)).isoformat(),
            app_id="listen-web",
            device_label="Web (Listen)",
            device_fingerprint="device-abc",
        )
        second = pg_db.create_session(
            "listen-b",
            user["id"],
            (now + timedelta(days=30)).isoformat(),
            app_id="listen-web",
            device_label="Web (Listen)",
            device_fingerprint="device-abc",
        )

        sessions = pg_db.list_sessions(user["id"], include_revoked=True)
        assert first["id"] == "listen-a"
        assert second["id"] == "listen-a"
        assert [session["id"] for session in sessions].count("listen-a") == 1
        assert "listen-b" not in {session["id"] for session in sessions}

    def test_create_session_reuses_the_same_id_without_a_fingerprint(self, pg_db):
        user = pg_db.create_user("session-idempotency@test.com")
        now = datetime.now(timezone.utc)

        first = pg_db.create_session(
            "native-session",
            user["id"],
            (now + timedelta(days=30)).isoformat(),
            app_id="listen-tauri",
            device_label="Desktop A",
        )
        second = pg_db.create_session(
            "native-session",
            user["id"],
            (now + timedelta(days=30)).isoformat(),
            app_id="listen-tauri",
            device_label="Desktop B",
        )

        sessions = pg_db.list_sessions(user["id"], include_revoked=True)
        assert first["id"] == "native-session"
        assert second["id"] == "native-session"
        assert [session["id"] for session in sessions].count("native-session") == 1
        assert second["device_label"] == "Desktop B"

    def test_create_session_does_not_reassign_an_existing_id(self, pg_db):
        first_user = pg_db.create_user("session-owner@test.com")
        second_user = pg_db.create_user("session-attacker@test.com")
        expires_at = datetime.now(timezone.utc) + timedelta(days=30)
        pg_db.create_session(
            "owned-session",
            first_user["id"],
            expires_at,
            app_id="listen-tauri",
        )

        with pytest.raises(ValueError, match="already in use"):
            pg_db.create_session(
                "owned-session",
                second_user["id"],
                expires_at,
                app_id="listen-tauri",
            )

    def test_create_user_reuses_shared_session_for_username_lookup(self, pg_db):
        from crate.db.auth import create_user, get_user_by_id
        from crate.db.tx import transaction_scope

        with transaction_scope() as session:
            with patch(
                "crate.db.auth.transaction_scope",
                side_effect=AssertionError("nested scope"),
            ):
                user = create_user("composed-user@test.com", session=session)
                loaded = get_user_by_id(user["id"], session=session)

        assert loaded is not None
        assert loaded["email"] == "composed-user@test.com"

    def test_update_user_without_fields_reuses_shared_session(self, pg_db):
        from crate.db.auth import create_user, update_user
        from crate.db.tx import transaction_scope

        with transaction_scope() as session:
            user = create_user("update-user@test.com", session=session)
            with patch(
                "crate.db.auth.transaction_scope",
                side_effect=AssertionError("nested scope"),
            ):
                same_user = update_user(user["id"], session=session)

        assert same_user is not None
        assert same_user["id"] == user["id"]

    def test_auth_middleware_uses_current_role_from_db(self, pg_db):
        from crate.api.auth import AuthMiddleware
        from crate.auth import create_jwt

        user = pg_db.create_user("stale-role@test.com", role="user")
        token = create_jwt(
            user["id"],
            user["email"],
            "user",
            username=user["username"],
            name=user["name"],
        )
        pg_db.update_user(user["id"], role="admin")

        app = FastAPI()
        app.add_middleware(AuthMiddleware)

        @app.get("/admin-check")
        def admin_check(request: Request):
            from crate.api.auth import _require_admin

            user = _require_admin(request)
            return {"role": user["role"]}

        with TestClient(app) as client:
            client.cookies.set("crate_session", token)
            resp = client.get("/admin-check")

        assert resp.status_code == 200
        assert resp.json()["role"] == "admin"

    def test_parse_device_details_returns_structured_mobile_client_metadata(self):
        from crate.db.repositories.auth_shared import (
            parse_device_details,
            parse_device_label,
        )

        user_agent = (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 "
            "Mobile/15E148 Safari/604.1"
        )

        details = parse_device_details(user_agent)

        assert details["client_name"] == "Mobile Safari"
        assert details["os_name"] == "iOS"
        assert details["device_brand"] == "Apple"
        assert details["device_model"] == "iPhone"
        assert details["device_type"] == "smartphone"
        assert parse_device_label(user_agent) == "Apple iPhone · iOS 17.4"

    def test_user_presence_counts_only_active_sessions_from_active_devices(self, pg_db):
        from sqlalchemy import text

        from crate.db.queries.auth_presence import get_users_presence
        from crate.db.repositories.auth_sessions import list_sessions
        from crate.db.tx import transaction_scope

        user = pg_db.create_user("presence-auth@test.com")
        now = datetime.now(timezone.utc)
        iphone_ua = (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 "
            "Mobile/15E148 Safari/604.1"
        )
        mac_ua = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
        )

        pg_db.create_session(
            "iphone-a",
            user["id"],
            (now + timedelta(days=7)).isoformat(),
            user_agent=iphone_ua,
            last_seen_ip="10.0.0.5",
        )
        pg_db.create_session(
            "iphone-b",
            user["id"],
            (now + timedelta(days=7)).isoformat(),
            user_agent=iphone_ua,
            last_seen_ip="10.0.0.5",
        )
        pg_db.create_session(
            "desktop-a",
            user["id"],
            (now + timedelta(days=7)).isoformat(),
            user_agent=mac_ua,
            last_seen_ip="10.0.0.8",
        )
        pg_db.create_session(
            "history-a",
            user["id"],
            (now + timedelta(days=7)).isoformat(),
            user_agent=iphone_ua,
            last_seen_ip="10.0.0.5",
        )

        with transaction_scope() as session:
            session.execute(
                text(
                    """
                    UPDATE sessions
                    SET last_seen_at = CASE id
                        WHEN 'iphone-a' THEN :active_one
                        WHEN 'iphone-b' THEN :active_two
                        WHEN 'desktop-a' THEN :active_three
                        WHEN 'history-a' THEN :history
                    END
                    WHERE id IN ('iphone-a', 'iphone-b', 'desktop-a', 'history-a')
                    """
                ),
                {
                    "active_one": now - timedelta(seconds=45),
                    "active_two": now - timedelta(seconds=75),
                    "active_three": now - timedelta(seconds=90),
                    "history": now - timedelta(days=12),
                },
            )

        presence = get_users_presence([user["id"]])[user["id"]]
        sessions = list_sessions(user["id"], include_revoked=True)
        session_map = {session["id"]: session for session in sessions}

        assert presence["online_now"] is True
        assert presence["active_sessions"] == 3
        assert presence["active_devices"] == 2
        assert session_map["iphone-a"]["activity_state"] == "active"
        assert session_map["history-a"]["activity_state"] == "history"
        assert session_map["iphone-a"]["display_label"] == "Apple iPhone · iOS 17.4"
        assert session_map["desktop-a"]["client_name"] == "Chrome"

    def test_listen_now_playing_promotes_hidden_listen_session_to_active(self, pg_db):
        from sqlalchemy import text

        from crate.db.queries.auth_presence import get_users_presence
        from crate.db.repositories.auth_sessions import list_sessions
        from crate.db.tx import transaction_scope

        user = pg_db.create_user("presence-listen@test.com")
        now = datetime.now(timezone.utc)
        mac_ua = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
        )

        pg_db.create_session(
            "admin-active",
            user["id"],
            (now + timedelta(days=7)).isoformat(),
            user_agent=mac_ua,
            last_seen_ip="10.0.0.8",
            app_id="admin-web",
        )
        pg_db.create_session(
            "listen-hidden",
            user["id"],
            (now + timedelta(days=7)).isoformat(),
            user_agent=mac_ua,
            last_seen_ip="10.0.0.8",
            app_id="listen-web",
        )

        with transaction_scope() as session:
            session.execute(
                text(
                    """
                    UPDATE sessions
                    SET last_seen_at = CASE id
                        WHEN 'admin-active' THEN :admin_seen
                        WHEN 'listen-hidden' THEN :listen_seen
                    END
                    WHERE id IN ('admin-active', 'listen-hidden')
                    """
                ),
                {
                    "admin_seen": now - timedelta(seconds=30),
                    "listen_seen": now - timedelta(minutes=10),
                },
            )

        def fake_get_cache(
            key: str, max_age_seconds: int | None = None
        ) -> dict[str, Any] | None:
            if key == f"now_playing:{user['id']}":
                return {
                    "title": "Mind's A Lie",
                    "artist": "High Vis",
                    "album": "Guided Tour",
                    "heartbeat_at": now.isoformat(),
                    "app_platform": "listen-web",
                }
            return None

        with (
            patch(
                "crate.db.repositories.auth_sessions.get_cache",
                side_effect=fake_get_cache,
            ),
            patch(
                "crate.db.cache_store.get_cache",
                side_effect=fake_get_cache,
            ),
        ):
            presence = get_users_presence([user["id"]])[user["id"]]
            sessions = list_sessions(user["id"], include_revoked=True)

        session_map = {session["id"]: session for session in sessions}

        assert presence["listening_now"] is True
        assert presence["active_sessions"] == 2
        assert presence["active_devices"] == 1
        assert session_map["listen-hidden"]["activity_state"] == "active"
        assert session_map["admin-active"]["activity_state"] == "active"

    def test_admin_can_set_password_for_sso_only_user_and_revoke_sessions(
        self, real_auth_client, pg_db
    ):
        from crate.auth import verify_password

        now = datetime.now(timezone.utc)
        user = pg_db.create_user(
            "sso-only@test.com", password_hash=None, google_id="google-123"
        )
        pg_db.create_session("target-sess-a", user["id"], now + timedelta(days=7))
        pg_db.create_session("target-sess-b", user["id"], now + timedelta(days=7))

        login = real_auth_client.post(
            "/api/auth/login",
            json={"email": "admin@cratemusic.app", "password": "admin"},
        )
        assert login.status_code == 200
        token = login.json()["token"]

        response = real_auth_client.post(
            f"/api/auth/users/{user['id']}/set-password",
            json={"new_password": "BetterPass123!", "revoke_all_sessions": True},
            headers={"Authorization": f"Bearer {token}"},
        )

        assert response.status_code == 200
        assert response.json()["ok"] is True
        assert response.json()["revoked"] == 2

        updated = pg_db.get_user_by_id(user["id"])
        assert updated is not None
        assert verify_password("BetterPass123!", updated["password_hash"])

        sessions = pg_db.list_sessions(user["id"], include_revoked=True)
        assert all(session["revoked_at"] is not None for session in sessions)


class TestLogout:
    def test_logout_clears_cookie(self, test_app):
        resp = test_app.post("/api/auth/logout")
        assert resp.status_code == 200
        assert resp.json() == {"ok": True}


def _cookie_request(host: str, *, scheme: str = "http", proto: str | None = None):
    headers = [(b"host", host.encode())]
    if proto:
        headers.append((b"x-forwarded-proto", proto.encode()))
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/login",
            "headers": headers,
            "query_string": b"",
            "client": ("testclient", 50000),
            "server": (host.split(":", 1)[0], 80),
            "scheme": scheme,
        }
    )


def _set_cookie_headers(response: Response) -> list[str]:
    return [
        value.decode("latin1")
        for key, value in response.raw_headers
        if key == b"set-cookie"
    ]


class TestRequestAwareAuthCookies:
    @pytest.fixture(autouse=True)
    def _cookie_env(self, monkeypatch):
        monkeypatch.setenv("DOMAIN", "dev.lespedants.org")
        for key in (
            "CRATE_AUTH_COOKIE_DOMAIN",
            "CRATE_AUTH_COOKIE_SECURE",
            "CRATE_AUTH_COOKIE_SAMESITE",
        ):
            monkeypatch.delenv(key, raising=False)

    def test_matching_host_keeps_domain_and_secure(self):
        from crate.api import auth

        response = Response()
        auth._set_auth_cookie(
            response,
            "token",
            request=_cookie_request("listen.dev.lespedants.org", proto="https"),
        )

        (cookie,) = _set_cookie_headers(response)
        assert "Domain=.dev.lespedants.org" in cookie
        assert "Secure" in cookie
        assert "SameSite=lax" in cookie

    def test_secure_cookies_use_none_only_when_explicitly_configured(self, monkeypatch):
        from crate.api import auth

        monkeypatch.setenv("CRATE_AUTH_COOKIE_SAMESITE", "none")
        response = Response()
        auth._set_auth_cookie(
            response,
            "token",
            request=_cookie_request("listen.dev.lespedants.org", proto="https"),
        )

        (cookie,) = _set_cookie_headers(response)
        assert "Secure" in cookie
        assert "SameSite=none" in cookie

    def test_matching_host_keeps_configured_secure_even_over_internal_http(self):
        from crate.api import auth

        response = Response()
        auth._set_auth_cookie(
            response,
            "token",
            request=_cookie_request("dev.lespedants.org"),
        )

        (cookie,) = _set_cookie_headers(response)
        assert "Domain=.dev.lespedants.org" in cookie
        assert "Secure" in cookie

    @pytest.mark.parametrize("host", ["localhost:8585", "127.0.0.1:5174", "[::1]:8585"])
    def test_localhost_over_http_omits_domain_and_secure(self, host):
        from crate.api import auth

        response = Response()
        auth._set_auth_cookie(response, "token", request=_cookie_request(host))

        (cookie,) = _set_cookie_headers(response)
        assert cookie.startswith("crate_session=token")
        assert "Domain=" not in cookie
        assert "Secure" not in cookie
        assert "SameSite=lax" in cookie

    def test_non_matching_host_uses_secure_only_for_forwarded_https(self):
        from crate.api import auth

        response = Response()
        auth._set_auth_cookie(
            response,
            "token",
            request=_cookie_request("crate.example.net", proto="https"),
        )

        (cookie,) = _set_cookie_headers(response)
        assert "Domain=" not in cookie
        assert "Secure" in cookie

    def test_logout_clears_cookies_with_same_attributes_as_login(self):
        from crate.api import auth

        for host, proto in (
            ("localhost:5174", None),
            ("listen.dev.lespedants.org", "https"),
        ):
            request = _cookie_request(host, proto=proto)
            login_response = Response()
            auth._set_auth_cookie(login_response, "token", request=request)
            clear_response = Response()
            auth._clear_auth_cookie(clear_response, request=request)

            (set_cookie,) = _set_cookie_headers(login_response)
            (clear_cookie,) = _set_cookie_headers(clear_response)
            assert "Max-Age=0" in clear_cookie

            def attributes(cookie: str) -> set[str]:
                return {
                    part.strip()
                    for part in cookie.split(";")[1:]
                    if not part.strip().lower().startswith(("max-age", "expires"))
                }

            assert attributes(set_cookie) == attributes(clear_cookie)

    def test_logout_endpoint_on_localhost_omits_domain(self, test_app):
        resp = test_app.post("/api/auth/logout", headers={"host": "localhost:8585"})

        assert resp.status_code == 200
        cookies = resp.headers.get_list("set-cookie")
        assert cookies
        assert all("Domain=" not in cookie for cookie in cookies)
        assert all("Secure" not in cookie for cookie in cookies)
