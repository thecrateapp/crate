import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from threading import RLock
from typing import Literal, TypedDict, overload
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from uuid import UUID

import jwt
import requests
from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.exc import IntegrityError as SAIntegrityError
from starlette.concurrency import run_in_threadpool
from starlette.requests import cookie_parser
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from crate.api import native_oauth_auth
from crate.api.auth_dependencies import require_auth as _require_auth
from crate.api.native_auth_store import local_memory_allowed
from crate.api.native_oauth import (
    InvalidNativeOAuthHandoff,
    NativeOAuthCompletionUnknown,
    NativeOAuthUnavailable,
)
from crate.api.native_oauth import (
    complete_exchange as complete_native_oauth_exchange,
)
from crate.api.native_oauth import (
    consume_handoff as consume_native_oauth_handoff,
)
from crate.api.native_oauth import (
    exchange_session_id as native_oauth_exchange_session_id,
)
from crate.api.native_oauth import (
    get_completed_exchange as get_completed_native_oauth_exchange,
)
from crate.api.native_oauth import (
    issue_handoff as issue_native_oauth_handoff,
)
from crate.api.native_oauth import (
    restore_handoff as restore_native_oauth_handoff,
)
from crate.api.native_oauth_link import (
    InvalidNativeOAuthLink,
    NativeOAuthLinkHandoff,
    NativeOAuthLinkUnavailable,
)
from crate.api.native_oauth_link import (
    claim_link_handoff as claim_native_oauth_link_handoff,
)
from crate.api.native_oauth_link import (
    complete_link_handoff as complete_native_oauth_link_handoff,
)
from crate.api.native_oauth_link import (
    discard_link_handoff as discard_native_oauth_link_handoff,
)
from crate.api.native_oauth_link import (
    issue_link_handoff as issue_native_oauth_link_handoff,
)
from crate.api.native_oauth_link import (
    restore_link_handoff as restore_native_oauth_link_handoff,
)
from crate.api.openapi_responses import (
    AUTH_ERROR_RESPONSES,
    error_response,
    merge_responses,
)
from crate.api.permissions import (
    ALL_CAPABILITIES,
    ROLE_CAPABILITIES,
    get_user_capabilities,
    require_permission,
    validate_roles,
)
from crate.api.schemas.auth import (
    AdminAuthConfigResponse,
    AdminSetPasswordRequest,
    AdminUserDetailResponse,
    AdminUserSummaryResponse,
    AuthConfigResponse,
    AuthConfigUpdateRequest,
    AuthInviteRequest,
    AuthInviteResponse,
    AuthLoginResponse,
    AuthMeResponse,
    AuthProviderResponse,
    AuthProvidersResponse,
    AuthRefreshResponse,
    AuthSessionResponse,
    AuthUserPublicResponse,
    ChangePasswordRequest,
    CreateUserRequest,
    HeartbeatRequest,
    LoginRequest,
    NativeOAuthExchangeRequest,
    NativeOAuthLinkCompleteRequest,
    NativeOAuthLinkStartRequest,
    OAuthStartRequest,
    OAuthStartResponse,
    ProviderToggleRequest,
    RefreshTokenRequest,
    RegisterRequest,
    RevokeSessionsResponse,
    SubsonicCredentialCreatedResponse,
    SubsonicCredentialStatusResponse,
    UpdateProfileRequest,
    UpdateUserRoleRequest,
    UpdateUserStatusRequest,
)
from crate.api.schemas.common import OkResponse
from crate.auth import (
    _get_jwt_secret,
    JWT_EXPIRY_HOURS,
    LISTEN_ACCESS_TOKEN_EXPIRY_HOURS,
    LISTEN_REFRESH_TOKEN_EXPIRY_DAYS,
    create_jwt,
    create_refresh_jwt,
    hash_password,
    verify_jwt,
    verify_password,
    verify_refresh_jwt,
)
from crate.db.audit import log_audit
from crate.db.cache_settings import get_setting, set_setting
from crate.db.queries.auth_user_activity import derive_user_activity
from crate.db.repositories.auth import (
    consume_auth_invite,
    count_users,
    create_auth_invite,
    create_session,
    create_user,
    delete_session,
    get_session,
    get_user_by_email,
    get_user_by_external_identity,
    get_user_by_google_id,
    get_user_by_id,
    get_user_external_identity,
    get_user_presence,
    list_auth_invites,
    list_sessions,
    list_user_external_identities,
    list_users,
    revoke_other_sessions,
    revoke_session,
    set_user_roles,
    touch_session,
    unlink_user_external_identity,
    update_user,
    update_user_last_login,
    update_user_status,
    upsert_user_external_identity,
)
from crate.db.repositories.access_tokens import revoke_user_access_tokens
from crate.db.repositories.auth_identities import link_oauth_user_identity
from crate.db.repositories.library_contributions import list_user_album_contributions
from crate.db.instance_stats_dashboard_surface import (
    schedule_instance_stats_dashboard_refresh,
)
from crate.db.repositories.tasks import create_task, create_task_dedup
from crate.db.repositories.user_library_aggregate_runner import (
    schedule_user_listening_refresh,
)
from crate.user_avatars import (
    AvatarProxyError,
    AvatarUnavailable,
    fetch_avatar,
    is_proxyable_avatar_url,
)
from crate.config import vdj_enabled
from crate.user_data_export import USER_DATA_EXPORT_CLEANUP_TASK_TYPE

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])
admin_router = APIRouter(prefix="/api/admin/auth", tags=["admin-auth"])

COOKIE_NAME = "crate_session"
COOKIE_NAME_LISTEN = "crate_session_listen"
COOKIE_NAME_LISTEN_REFRESH = "crate_refresh_listen"
FORWARD_AUTH_SECRET_HEADER = "X-Forward-Auth-Secret"
_LOGIN_FAILURE_PREFIX = "crate:auth:login_failures"
_OAUTH_INVITE_PREFIX = "crate:auth:oauth_invite"
_OAUTH_VERIFIER_PREFIX = "crate:auth:oauth_verifier"
_OAUTH_PENDING_TTL_SECONDS = 900
_OAUTH_STATE_KEY_CONTEXT = b"crate:oauth-state:v1"
_login_failure_memory: dict[str, tuple[int, datetime]] = {}
_oauth_pending_memory: dict[str, tuple[str, datetime]] = {}
_login_failure_lock = RLock()
_oauth_pending_lock = RLock()


_ENTITY_SEGMENT = r"[^/]+"
_VDJ_ACCESS_TOKEN_ROUTES: tuple[tuple[frozenset[str], re.Pattern[str]], ...] = tuple(
    (frozenset(methods), re.compile(pattern))
    for methods, pattern in (
        ({"GET"}, r"/api/search"),
        ({"GET"}, r"/api/auth/me"),
        ({"GET"}, r"/api/capabilities"),
        ({"GET"}, r"/api/vdj/catalog/folders"),
        ({"GET"}, r"/api/vdj/catalog/folders/[^/]+"),
        ({"POST"}, r"/api/auth/media-access"),
        ({"POST"}, r"/api/playback/transition-plans"),
        ({"POST"}, r"/api/me/play-events"),
        (
            {"GET"},
            rf"/api/tracks/by-entity/{_ENTITY_SEGMENT}/(?:mix-profile|compatible|playback)",
        ),
        ({"GET", "HEAD"}, rf"/api/tracks/by-entity/{_ENTITY_SEGMENT}/stream"),
        ({"GET"}, rf"/api/vdj/tracks/by-entity/{_ENTITY_SEGMENT}/playback"),
        ({"GET", "HEAD"}, rf"/api/vdj/tracks/by-entity/{_ENTITY_SEGMENT}/stream"),
    )
)


_CONTINUATION_ACCESS_TOKEN_ROUTES: tuple[
    tuple[frozenset[str], re.Pattern[str]], ...
] = tuple(
    (frozenset(methods), re.compile(pattern))
    for methods, pattern in (
        ({"POST"}, r"/api/playback/transition-plans"),
        ({"POST"}, r"/api/playback/continuation"),
        ({"GET", "HEAD"}, rf"/api/tracks/by-entity/{_ENTITY_SEGMENT}/stream"),
        ({"GET", "HEAD"}, rf"/api/catalog/tracks/{_ENTITY_SEGMENT}/stream"),
    )
)


# A path segment other than "." or "..", for the open-ended device prefix.
_SAFE_SEGMENT = r"(?!\.\.?(?:/|$))[^/]+"
# The native device credential (scope device.native, AA2). It reads and streams
# the owner's library, writes their plays and asks for Cast tickets; nothing
# here writes settings, the library or other users.
_NATIVE_DEVICE_ACCESS_TOKEN_ROUTES: tuple[
    tuple[frozenset[str], re.Pattern[str]], ...
] = tuple(
    (frozenset(methods), re.compile(pattern))
    for methods, pattern in (
        ({"GET"}, r"/api/auth/me"),
        ({"GET"}, r"/api/capabilities"),
        # Device browse and search reads, and queue resolution (AA3). The
        # queue only reads: it turns a container into stream URLs.
        ({"GET"}, rf"/api/me/device(?:/{_SAFE_SEGMENT})+"),
        ({"POST"}, r"/api/me/device/queue"),
        # Streams.
        ({"GET", "HEAD"}, rf"/api/tracks/by-entity/{_ENTITY_SEGMENT}/stream"),
        ({"GET", "HEAD"}, rf"/api/catalog/tracks/{_ENTITY_SEGMENT}/stream"),
        ({"GET", "HEAD"}, r"/api/tracks/\d+/stream"),
        ({"GET", "HEAD"}, r"/api/stream/.+"),
        ({"GET", "HEAD"}, rf"/api/playback/variants/{_ENTITY_SEGMENT}/stream"),
        # Playback resolution.
        ({"GET"}, rf"/api/tracks/by-entity/{_ENTITY_SEGMENT}/playback"),
        ({"GET"}, r"/api/tracks/\d+/playback"),
        ({"GET"}, rf"/api/catalog/tracks/{_ENTITY_SEGMENT}/playback"),
        # Album and artist artwork.
        ({"GET", "HEAD"}, r"/api/albums/\d+/cover"),
        ({"GET", "HEAD"}, rf"/api/albums/by-entity/{_ENTITY_SEGMENT}/cover"),
        ({"GET", "HEAD"}, rf"/api/catalog/albums/{_ENTITY_SEGMENT}/cover"),
        ({"GET", "HEAD"}, r"/api/artists/\d+/(?:photo|background)"),
        (
            {"GET", "HEAD"},
            rf"/api/artists/by-entity/{_ENTITY_SEGMENT}/(?:photo|background)",
        ),
        (
            {"GET", "HEAD"},
            rf"/api/catalog/artists/{_ENTITY_SEGMENT}/(?:photo|background)",
        ),
        # The owner's plays, transitions, continuation and Cast.
        ({"POST"}, r"/api/me/play-events"),
        ({"POST"}, r"/api/playback/transition-plans"),
        ({"POST"}, r"/api/playback/continuation"),
        ({"POST"}, r"/api/me/cast/tickets"),
        # Artwork and stream tickets for the Cast queue refill; the handler
        # refuses sse/ws audiences and paths outside this allowlist.
        ({"POST"}, r"/api/auth/media-access"),
    )
)

NATIVE_DEVICE_ROUTE_REFUSED_DETAIL = "This device token cannot be used on this route"


def _matches_routes(
    routes: tuple[tuple[frozenset[str], re.Pattern[str]], ...],
    method: str,
    path: str,
) -> bool:
    normalized_method = method.upper()
    return any(
        normalized_method in methods and pattern.fullmatch(path)
        for methods, pattern in routes
    )


def _is_vdj_access_token_request(method: str, path: str) -> bool:
    return _matches_routes(_VDJ_ACCESS_TOKEN_ROUTES, method, path)


def _is_native_device_token_user(user: dict | None) -> bool:
    from crate.db.repositories.access_tokens import NATIVE_DEVICE_TOKEN_TYPE

    return bool(
        user
        and user.get("auth_type") == "access_token"
        and user.get("token_type") == NATIVE_DEVICE_TOKEN_TYPE
    )


def _is_access_token_request(user: dict, method: str, path: str) -> bool:
    from crate.db.repositories.access_tokens import (
        NATIVE_DEVICE_TOKEN_TYPE,
        PLAYBACK_CONTINUATION_TOKEN_TYPE,
    )

    token_type = user.get("token_type")
    if token_type == PLAYBACK_CONTINUATION_TOKEN_TYPE:
        return _matches_routes(_CONTINUATION_ACCESS_TOKEN_ROUTES, method, path)
    if token_type == NATIVE_DEVICE_TOKEN_TYPE:
        return _matches_routes(_NATIVE_DEVICE_ACCESS_TOKEN_ROUTES, method, path)
    return _is_vdj_access_token_request(method, path)


def _refuse_access_token_user(request: Request, user: dict) -> None:
    """Remember that a device token was refused so the middleware answers 403."""
    if _is_native_device_token_user(user):
        request.state.native_device_token_refused = True


def _parse_allowed_email_domains() -> list[str]:
    raw = os.environ.get("CRATE_ALLOWED_EMAIL_DOMAINS") or os.environ.get(
        "ALLOWED_EMAIL_DOMAINS", ""
    )
    return [d.strip().lower() for d in raw.split(",") if d.strip()]


def _validate_email_domain(email: str) -> None:
    """Raise 403 if email domain is not in the optional allowlist."""
    allowed = _parse_allowed_email_domains()
    if not allowed:
        return
    domain = email.split("@")[-1].lower()
    if domain not in allowed:
        raise HTTPException(
            status_code=403,
            detail=f"Email domain @{domain} is not authorized for this instance.",
        )


def _login_rate_limit_enabled() -> bool:
    return os.environ.get("CRATE_LOGIN_RATE_LIMIT_ENABLED", "1").lower() not in {
        "0",
        "false",
        "no",
    }


def _login_rate_limit_max_attempts() -> int:
    try:
        return max(1, int(os.environ.get("CRATE_LOGIN_RATE_LIMIT_MAX_ATTEMPTS", "5")))
    except ValueError:
        return 5


def _login_rate_limit_window_seconds() -> int:
    try:
        return max(
            60, int(os.environ.get("CRATE_LOGIN_RATE_LIMIT_WINDOW_SECONDS", "900"))
        )
    except ValueError:
        return 900


def _client_ip(request: Request) -> str:
    forwarded_for = (
        (request.headers.get("x-forwarded-for") or "").split(",", 1)[0].strip()
    )
    if forwarded_for:
        return forwarded_for
    return request.client.host if request.client else "unknown"


def _rate_limit_key(kind: str, value: str) -> str:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return f"{_LOGIN_FAILURE_PREFIX}:{kind}:{digest}"


def _login_rate_limit_keys(email: str, request: Request) -> list[str]:
    normalized_email = (email or "").strip().lower() or "unknown"
    keys = [_rate_limit_key("email", normalized_email)]
    ip = _client_ip(request)
    if ip and ip != "unknown":
        keys.append(_rate_limit_key("ip", ip))
    return keys


def _get_rate_limit_redis():
    if not os.environ.get("REDIS_URL"):
        return None
    try:
        from crate.db.cache_runtime import get_redis

        return get_redis()
    except Exception as exc:
        log.warning("Login rate limiter could not use Redis: %s", exc)
        return None


def _memory_failure_count(key: str, now: datetime, window_seconds: int) -> int:
    count, expires_at = _login_failure_memory.get(key, (0, now))
    if expires_at <= now:
        _login_failure_memory.pop(key, None)
        return 0
    return count


def _enforce_login_rate_limit(email: str, request: Request) -> None:
    if not _login_rate_limit_enabled():
        return
    max_attempts = _login_rate_limit_max_attempts()
    window_seconds = _login_rate_limit_window_seconds()
    keys = _login_rate_limit_keys(email, request)
    redis_client = _get_rate_limit_redis()
    if redis_client is not None:
        for key in keys:
            try:
                if int(redis_client.get(key) or 0) >= max_attempts:
                    raise HTTPException(
                        status_code=429,
                        detail="Too many login attempts. Try again later.",
                    )
            except HTTPException:
                raise
            except Exception as exc:
                log.warning("Login rate limiter Redis read failed: %s", exc)
                break
        else:
            return

    now = datetime.now(timezone.utc)
    with _login_failure_lock:
        for key in keys:
            if _memory_failure_count(key, now, window_seconds) >= max_attempts:
                raise HTTPException(
                    status_code=429, detail="Too many login attempts. Try again later."
                )


def _record_failed_login(email: str, request: Request) -> None:
    if not _login_rate_limit_enabled():
        return
    max_attempts = _login_rate_limit_max_attempts()
    window_seconds = _login_rate_limit_window_seconds()
    keys = _login_rate_limit_keys(email, request)
    redis_client = _get_rate_limit_redis()
    if redis_client is not None:
        locked = False
        try:
            for key in keys:
                count = int(redis_client.incr(key))
                if count == 1:
                    redis_client.expire(key, window_seconds)
                locked = locked or count > max_attempts
            if locked:
                raise HTTPException(
                    status_code=429, detail="Too many login attempts. Try again later."
                )
            return
        except HTTPException:
            raise
        except Exception as exc:
            log.warning("Login rate limiter Redis write failed: %s", exc)

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=window_seconds)
    locked = False
    with _login_failure_lock:
        for key in keys:
            count = _memory_failure_count(key, now, window_seconds) + 1
            _login_failure_memory[key] = (count, expires_at)
            locked = locked or count > max_attempts
    if locked:
        raise HTTPException(
            status_code=429, detail="Too many login attempts. Try again later."
        )


def _clear_failed_login(email: str, request: Request) -> None:
    if not _login_rate_limit_enabled():
        return
    keys = _login_rate_limit_keys(email, request)
    redis_client = _get_rate_limit_redis()
    if redis_client is not None:
        try:
            redis_client.delete(*keys)
            return
        except Exception as exc:
            log.warning("Login rate limiter Redis cleanup failed: %s", exc)
    with _login_failure_lock:
        for key in keys:
            _login_failure_memory.pop(key, None)


def _reject_invalid_login(email: str, request: Request) -> None:
    _record_failed_login(email, request)
    raise HTTPException(status_code=401, detail="Invalid credentials")


def _forward_auth_secret() -> str | None:
    return os.environ.get("FORWARD_AUTH_SECRET") or os.environ.get(
        "CRATE_FORWARD_AUTH_SECRET"
    )


def _has_valid_forward_auth_secret(request: Request) -> bool:
    expected = _forward_auth_secret()
    provided = request.headers.get(FORWARD_AUTH_SECRET_HEADER)
    return bool(expected and provided and secrets.compare_digest(provided, expected))


def _is_listen_app_id(app_id: str | None) -> bool:
    return (app_id or "").strip().lower().startswith("listen")


_is_native_listen_app_id = native_oauth_auth.is_native_listen_app_id


def _is_mobile_native_listen_app_id(app_id: str | None) -> bool:
    normalized = (app_id or "").strip().lower()
    return normalized in {"listen-android", "listen-ios", "listen-native"}


# Compatibility aliases for existing auth callers. New cross-router code imports
# the shared helpers from native_oauth_auth directly.
def _native_oauth_exchange_enabled() -> bool:
    return native_oauth_auth.native_oauth_exchange_enabled()


_NATIVE_CALLBACK_URL = native_oauth_auth.NATIVE_OAUTH_CALLBACK_URL
_NATIVE_LINK_CALLBACK_URL = native_oauth_auth.NATIVE_OAUTH_LINK_CALLBACK_URL
_NATIVE_CHALLENGE_RE = native_oauth_auth.NATIVE_OAUTH_CHALLENGE_RE
_NATIVE_STATE_RE = native_oauth_auth.NATIVE_OAUTH_STATE_RE
_NATIVE_VERIFIER_RE = native_oauth_auth.NATIVE_OAUTH_VERIFIER_RE
_validate_native_oauth_start = native_oauth_auth.validate_native_oauth_start
_validate_native_oauth_link_start = native_oauth_auth.validate_native_oauth_link_start


def _native_oauth_link_session_is_valid(user_id: int, session_id: str) -> bool:
    return native_oauth_auth.native_oauth_link_session_is_valid(user_id, session_id)


def _require_native_oauth_link_auth(request: Request) -> tuple[dict, str]:
    return native_oauth_auth.require_native_oauth_link_auth(request)


def _is_listen_return_to(return_to: str | None) -> bool:
    value = (return_to or "").strip()
    if native_oauth_auth.is_native_callback_url(value):
        return True
    if not value.startswith(("http://", "https://")):
        return False
    try:
        host = (urlparse(value).hostname or "").lower()
    except Exception:
        return False
    return host == "listen" or host.startswith("listen.")


def _request_host(request: Request) -> str:
    host = (
        request.headers.get("x-forwarded-host")
        or request.headers.get("host")
        or request.url.netloc
        or ""
    )
    return host.split(",", 1)[0].split(":", 1)[0].strip().lower()


def _is_listen_request(
    request: Request, *, app_id: str | None = None, return_to: str | None = None
) -> bool:
    if _is_listen_app_id(app_id) or _is_listen_app_id(
        request.headers.get("x-crate-app")
    ):
        return True
    if _is_listen_return_to(return_to):
        return True
    if _request_host(request).startswith("listen."):
        return True
    origin = request.headers.get("origin", "") or request.headers.get("referer", "")
    return "listen." in origin


def _is_decks_client(request: Request, *, app_id: str | None = None) -> bool:
    return native_oauth_auth.is_decks_app_id(
        app_id
    ) or native_oauth_auth.is_decks_app_id(request.headers.get("x-crate-app"))


def _session_app_id(app_id: str | None) -> str | None:
    """Store every Decks build's session under `crate-decks`.

    The header carries the version (`decks/0.1.0`), so storing it raw would stop
    a device from finding its own session after an upgrade.
    """
    return native_oauth_auth.native_binding_app_id(app_id)


def _is_refresh_capable_client(
    request: Request, *, app_id: str | None = None, return_to: str | None = None
) -> bool:
    """Listen and Crate Decks get refresh tokens and the Listen session policy.

    Cookie naming stays on `_is_listen_request`: Decks is bearer-only and never
    receives auth cookies.
    """
    return _is_listen_request(
        request, app_id=app_id, return_to=return_to
    ) or _is_decks_client(request, app_id=app_id)


def _access_expiry_hours(
    request: Request, *, app_id: str | None = None, return_to: str | None = None
) -> int:
    return (
        LISTEN_ACCESS_TOKEN_EXPIRY_HOURS
        if _is_refresh_capable_client(request, app_id=app_id, return_to=return_to)
        else JWT_EXPIRY_HOURS
    )


def _session_expiry_hours(
    request: Request, *, app_id: str | None = None, return_to: str | None = None
) -> int:
    return (
        24 * LISTEN_REFRESH_TOKEN_EXPIRY_DAYS
        if _is_refresh_capable_client(request, app_id=app_id, return_to=return_to)
        else JWT_EXPIRY_HOURS
    )


def _session_max_age_seconds(
    request: Request, *, app_id: str | None = None, return_to: str | None = None
) -> int:
    return _session_expiry_hours(request, app_id=app_id, return_to=return_to) * 3600


def _access_max_age_seconds(
    request: Request, *, app_id: str | None = None, return_to: str | None = None
) -> int:
    return _access_expiry_hours(request, app_id=app_id, return_to=return_to) * 3600


def _infer_oauth_app_id(request: Request, return_to: str | None) -> str | None:
    app_id = request.headers.get("x-crate-app") or request.query_params.get("app_id")
    if app_id:
        return app_id
    if _is_listen_return_to(return_to):
        return (
            "listen-native"
            if native_oauth_auth.is_native_callback_url(return_to)
            else "listen-web"
        )
    return None


def _cookie_name_for_request(request) -> str:
    """Return the appropriate cookie name based on the app making the request."""
    if _is_listen_request(request):
        return COOKIE_NAME_LISTEN
    return COOKIE_NAME


def _cookie_name_for_context(
    request: Request, *, app_id: str | None = None, return_to: str | None = None
) -> str:
    return (
        COOKIE_NAME_LISTEN
        if _is_listen_request(request, app_id=app_id, return_to=return_to)
        else COOKIE_NAME
    )


def _auth_cookie_candidates(request) -> tuple[str, ...]:
    preferred = _cookie_name_for_request(request)
    candidates = [preferred]
    for cookie_name in (COOKIE_NAME_LISTEN, COOKIE_NAME):
        if cookie_name not in candidates:
            candidates.append(cookie_name)
    return tuple(candidates)


GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
APPLE_AUTH_URL = "https://appleid.apple.com/auth/authorize"
APPLE_TOKEN_URL = "https://appleid.apple.com/auth/token"
APPLE_KEYS_URL = "https://appleid.apple.com/auth/keys"


def _cookie_domain() -> str | None:
    override = os.environ.get("CRATE_AUTH_COOKIE_DOMAIN")
    if override is not None:
        domain = override.strip()
        if not domain or domain in {"localhost", "127.0.0.1", "::1"}:
            return None
        return domain if domain.startswith(".") else f".{domain}"

    domain = os.environ.get("DOMAIN")
    if domain and domain != "localhost":
        return f".{domain}"
    return None


def _is_secure() -> bool:
    override = os.environ.get("CRATE_AUTH_COOKIE_SECURE")
    if override is not None:
        return override.strip().lower() in {"1", "true", "yes", "on"}

    domain = os.environ.get("DOMAIN", "localhost")
    return domain != "localhost"


def _cookie_samesite() -> Literal["lax", "strict", "none"]:
    override = (os.environ.get("CRATE_AUTH_COOKIE_SAMESITE") or "").strip().lower()
    if override == "strict":
        return "strict"
    if override == "none":
        return "none"
    return "lax"


_LOCAL_COOKIE_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class _CookieAttributes(TypedDict):
    secure: bool
    samesite: Literal["lax", "strict", "none"]
    domain: str | None


def _request_hostname(request: Request) -> str:
    forwarded_host = (
        (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    )
    host = forwarded_host or request.headers.get("host") or request.url.netloc
    return (urlparse(f"//{host}").hostname or "").lower()


def _request_is_https(request: Request) -> bool:
    forwarded_proto = (
        (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    )
    return (forwarded_proto or request.url.scheme) == "https"


def _host_matches_cookie_domain(hostname: str, domain: str | None) -> bool:
    if not hostname or hostname in _LOCAL_COOKIE_HOSTS:
        return False
    if domain is None:
        return True
    bare_domain = domain.lstrip(".").lower()
    return hostname == bare_domain or hostname.endswith(f".{bare_domain}")


def _cookie_attributes(request: Request | None) -> _CookieAttributes:
    domain = _cookie_domain()
    if request is None or _host_matches_cookie_domain(
        _request_hostname(request), domain
    ):
        return {
            "secure": _is_secure(),
            "samesite": _cookie_samesite(),
            "domain": domain,
        }

    secure = _request_is_https(request)
    samesite = _cookie_samesite()
    if samesite == "none" and not secure:
        samesite = "lax"
    return {"secure": secure, "samesite": samesite, "domain": None}


def _set_auth_cookie(
    response: Response,
    token: str,
    cookie_name: str = COOKIE_NAME,
    *,
    max_age: int | None = None,
    request: Request | None = None,
):
    response.set_cookie(
        key=cookie_name,
        value=token,
        httponly=True,
        max_age=max_age or JWT_EXPIRY_HOURS * 3600,
        path="/",
        **_cookie_attributes(request),
    )


def _set_refresh_cookie(
    response: Response,
    refresh_token: str,
    *,
    max_age: int,
    request: Request | None = None,
):
    response.set_cookie(
        key=COOKIE_NAME_LISTEN_REFRESH,
        value=refresh_token,
        httponly=True,
        max_age=max_age,
        path="/api/auth",
        **_cookie_attributes(request),
    )


def _clear_auth_cookie(
    response: Response,
    cookie_name: str = COOKIE_NAME,
    *,
    request: Request | None = None,
):
    response.delete_cookie(
        key=cookie_name,
        httponly=True,
        path="/",
        **_cookie_attributes(request),
    )


def _clear_refresh_cookie(response: Response, *, request: Request | None = None):
    response.delete_cookie(
        key=COOKIE_NAME_LISTEN_REFRESH,
        httponly=True,
        path="/api/auth",
        **_cookie_attributes(request),
    )


def _clear_cookies_for_context(
    response: Response,
    request: Request,
    *,
    app_id: str | None = None,
    return_to: str | None = None,
) -> None:
    cookie_name = _cookie_name_for_context(
        request,
        app_id=app_id,
        return_to=return_to,
    )
    _clear_auth_cookie(response, cookie_name, request=request)
    if cookie_name == COOKIE_NAME_LISTEN:
        _clear_auth_cookie(response, COOKIE_NAME, request=request)
        _clear_refresh_cookie(response, request=request)


def _clean_header_value(value: str | None, *, max_length: int = 160) -> str | None:
    normalized = (value or "").strip()
    if not normalized:
        return None
    return normalized[:max_length]


def _request_device_fingerprint(
    request: Request, *, app_id: str | None = None
) -> str | None:
    explicit = _clean_header_value(
        request.headers.get("x-device-fingerprint"), max_length=128
    )
    if explicit:
        return explicit
    if not _is_refresh_capable_client(request, app_id=app_id):
        return None
    if _is_decks_client(request, app_id=app_id):
        # Every machine running the same Decks build sends the same headers, so
        # a derived fingerprint would merge them into one session. Only the
        # client's per-install X-Device-Fingerprint identifies a Decks device.
        return None
    source = "|".join(
        part
        for part in (
            app_id or request.headers.get("x-crate-app") or "listen",
            request.headers.get("x-device-label") or "",
            request.headers.get("user-agent") or "",
        )
        if part
    )
    if not source:
        return None
    return f"ua:{hashlib.sha256(source.encode('utf-8')).hexdigest()[:32]}"


def _user_public(user: dict) -> dict:
    roles = validate_roles(user.get("roles") or [user.get("role")])
    return {
        "id": user["id"],
        "email": user["email"],
        "name": user["name"],
        "avatar": user["avatar"],
        "role": roles[0],
        "roles": roles,
    }


def _user_status(user: dict | None) -> str:
    return str((user or {}).get("status") or "active").strip().lower() or "active"


def _ensure_user_active(user: dict | None) -> dict:
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    status = _user_status(user)
    if status != "active":
        raise HTTPException(status_code=403, detail=f"User account is {status}")
    return user


def _with_capabilities(user: dict) -> dict:
    payload = dict(user)
    payload["status"] = _user_status(payload)
    roles = validate_roles(payload.get("roles") or [payload.get("role")])
    payload["role"] = roles[0]
    payload["roles"] = roles
    payload["capabilities"] = sorted(get_user_capabilities(payload))
    return payload


def _admin_capable_roles() -> set[str]:
    return {
        role
        for role in ("owner", "admin")
        if "admin.access" in get_user_capabilities({"role": role})
    }


def _is_active_admin_capable(user: dict) -> bool:
    return _user_status(user) == "active" and "admin.access" in get_user_capabilities(
        user
    )


def _ensure_role_change_is_safe(
    actor: dict, target: dict, next_roles: list[str]
) -> None:
    next_roles = validate_roles(next_roles)
    next_capabilities = get_user_capabilities({"roles": next_roles})
    if actor.get("id") == target.get("id") and "admin.access" not in next_capabilities:
        raise HTTPException(
            status_code=400, detail="Cannot remove your own admin access"
        )
    if not _is_active_admin_capable(target) or "admin.access" in next_capabilities:
        return

    remaining_admins = [
        user
        for user in list_users()
        if user.get("id") != target.get("id") and _is_active_admin_capable(user)
    ]
    if not remaining_admins:
        raise HTTPException(
            status_code=400, detail="At least one owner or admin must remain"
        )


def _ensure_admin_remains(target: dict, *, status_code: int = 400) -> None:
    if not _is_active_admin_capable(target):
        return
    remaining_admins = [
        user
        for user in list_users()
        if user.get("id") != target.get("id") and _is_active_admin_capable(user)
    ]
    if not remaining_admins:
        raise HTTPException(
            status_code=status_code, detail="At least one owner or admin must remain"
        )


def _ensure_status_change_is_safe(actor: dict, target: dict, next_status: str) -> None:
    current_status = _user_status(target)
    if current_status == next_status:
        return
    if actor.get("id") == target.get("id") and next_status != "active":
        raise HTTPException(status_code=400, detail="Cannot disable your own account")
    if next_status == "active":
        return
    _ensure_admin_remains(target)


def _invalidate_auth_user(user_id: int) -> None:
    from crate.api.auth_cache import invalidate_user

    invalidate_user(user_id)


def _invalidate_auth_session(session_id: str) -> None:
    from crate.api.auth_cache import invalidate_session

    invalidate_session(session_id)


def _revoke_user_sessions(user_id: int, current_session_id: str | None = None) -> int:
    open_session_ids = [
        session["id"]
        for session in list_sessions(user_id, include_revoked=False, limit=None)
        if not current_session_id or session["id"] != current_session_id
    ]
    revoked = revoke_other_sessions(user_id, current_session_id)
    for session_id in open_session_ids:
        _invalidate_auth_session(session_id)
    return revoked


def _revoke_user_credentials(user_id: int) -> dict[str, int]:
    from crate.subsonic.auth import revoke_user_credential

    return {
        "sessions": _revoke_user_sessions(user_id, None),
        "access_tokens": revoke_user_access_tokens(user_id),
        "subsonic": int(revoke_user_credential(user_id)),
    }


def _delete_user_account(
    actor: dict, target: dict, *, source: str, reason: str
) -> dict | None:
    user_id = int(target["id"])
    contributions = list_user_album_contributions(user_id)
    if contributions:
        create_task(
            "library_cleanup_user_contributions",
            {"user_id": user_id, "contributions": contributions},
        )
    updated = update_user_status(
        user_id,
        "deleted",
        reason=reason,
        actor_user_id=actor.get("id"),
    )
    revoked = _revoke_user_credentials(user_id)
    _invalidate_auth_user(user_id)
    create_task(USER_DATA_EXPORT_CLEANUP_TASK_TYPE, {"user_id": user_id})
    log_audit(
        "delete_user",
        "user",
        target["email"],
        details={
            "before": {"status": _user_status(target)},
            "after": {"status": "deleted"},
            "changed_fields": ["status"],
            "source": source,
            "soft_delete": True,
            "contributions": len(contributions),
            "revoked": revoked,
        },
        user_id=actor.get("id"),
    )
    return updated


def _is_proxyable_avatar_url(value: str) -> bool:
    return is_proxyable_avatar_url(value)


def _google_configured() -> bool:
    return bool(
        os.environ.get("GOOGLE_CLIENT_ID") and os.environ.get("GOOGLE_CLIENT_SECRET")
    )


def _apple_configured() -> bool:
    return bool(
        os.environ.get("APPLE_CLIENT_ID")
        and os.environ.get("APPLE_TEAM_ID")
        and os.environ.get("APPLE_KEY_ID")
        and os.environ.get("APPLE_PRIVATE_KEY")
    )


def _provider_enabled(provider: str, *, default: bool = True) -> bool:
    value = get_setting(f"auth_{provider}_enabled")
    if value is None:
        return default
    return value.lower() == "true"


def _password_enabled() -> bool:
    return _provider_enabled("password", default=True)


def _provider_status(request: Request | None = None) -> dict[str, dict]:
    domain = os.environ.get("DOMAIN", "localhost")
    if request is not None:
        base_origin = _request_base_origin(request)
    else:
        scheme = "http" if domain == "localhost" else "https"
        host = os.environ.get("API_HOST")
        if host:
            base_origin = f"{scheme}://{host}"
        elif domain == "localhost":
            base_origin = "http://localhost:8585"
        else:
            base_origin = f"{scheme}://api.{domain}"
    return {
        "password": {
            "enabled": _password_enabled(),
            "configured": True,
            "login_url": None,
        },
        "google": {
            "enabled": _provider_enabled("google", default=True),
            "configured": _google_configured(),
            "login_url": f"{base_origin}/api/auth/google",
        },
        "apple": {
            "enabled": _provider_enabled("apple", default=True),
            "configured": _apple_configured(),
            "login_url": f"{base_origin}/api/auth/apple",
        },
    }


def _request_base_origin(request: Request) -> str:
    forwarded_proto = (
        (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    )
    forwarded_host = (
        (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    )
    host = forwarded_host or request.headers.get("host") or request.url.netloc
    scheme = forwarded_proto or request.url.scheme
    domain = os.environ.get("DOMAIN", "localhost")
    hostname = host.split(":", 1)[0].lower()

    if (
        scheme == "http"
        and domain != "localhost"
        and (hostname == domain or hostname.endswith(f".{domain}"))
    ):
        scheme = "https"

    return f"{scheme}://{host}".rstrip("/")


def _provider_available(provider: str) -> bool:
    status = _provider_status()
    item = status.get(provider)
    return bool(item and item["enabled"] and item["configured"])


def _allowed_redirect_origins() -> set[str]:
    domain = os.environ.get("DOMAIN", "localhost")
    origins = set()
    if domain == "localhost":
        origins.update({"http://localhost:5173", "http://localhost:5174"})
    else:
        origins.update(
            {
                f"https://admin.{domain}",
                f"https://listen.{domain}",
            }
        )
    dev_domain = os.environ.get("DEV_DOMAIN")
    if dev_domain:
        origins.update(
            {
                f"https://admin.{dev_domain}",
                f"https://listen.{dev_domain}",
            }
        )
    return origins


def _callback_origin(return_to: str | None = None, *, app_id: str | None = None) -> str:
    allowed = _allowed_redirect_origins()
    if return_to and (
        native_oauth_auth.is_native_callback_url(return_to)
        or native_oauth_auth.is_native_app_id(app_id)
    ):
        # Native/Tauri OAuth still needs an HTTPS callback registered with
        # Google/Apple. Keep it on Listen, not Admin, so desktop/mobile auth
        # does not visibly bounce through the admin surface.
        domain = os.environ.get("DOMAIN", "localhost")
        return (
            "http://localhost:5174"
            if domain == "localhost"
            else f"https://listen.{domain}"
        )
    elif return_to and return_to.startswith(("http://", "https://")):
        parts = return_to.split("/", 3)
        origin = "/".join(parts[:3])
        if origin in allowed:
            return origin
    domain = os.environ.get("DOMAIN", "localhost")
    if domain == "localhost":
        return "http://localhost:5173"
    return f"https://admin.{domain}"


def _is_mcp_return_to(return_to: str) -> bool:
    from crate.mcp.oauth_config import oauth_enabled, oauth_settings

    if "#" in return_to or any(
        ord(char) < 33 or ord(char) == 127 for char in return_to
    ):
        return False
    try:
        issuer = oauth_settings().issuer
    except ValueError:
        return False
    paths = ["/oauth/connections"]
    if oauth_enabled():
        paths.append("/oauth/authorize")
    return any(
        return_to == issuer + path or return_to.startswith(issuer + path + "?")
        for path in paths
    )


def _validate_return_to(return_to: str | None, *, app_id: str | None = None) -> str:
    """Allow frontend origins and exact configured MCP human destinations."""
    if not return_to:
        return "/"
    if native_oauth_auth.is_native_callback_url(return_to):
        return return_to
    if return_to.startswith("/") and not return_to.startswith("//"):
        return return_to
    if _is_mcp_return_to(return_to):
        return return_to
    if return_to.startswith(("http://", "https://")):
        parts = return_to.split("/", 3)
        origin = "/".join(parts[:3])
        if origin in _allowed_redirect_origins():
            return return_to
    return "/"


def _oauth_callback_url(
    provider: str, return_to: str | None = None, *, app_id: str | None = None
) -> str:
    return f"{_callback_origin(return_to, app_id=app_id)}/api/auth/oauth/{provider}/callback"


def _append_query_param(url: str, key: str, value: str) -> str:
    parsed = urlparse(url)
    params = [
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k != key
    ]
    params.append((key, value))
    return urlunparse(parsed._replace(query=urlencode(params)))


def _native_oauth_completion_redirect_url(
    *,
    app_id: str | None,
    code: str,
    state: str,
    return_to: str | None = None,
) -> str:
    if (app_id or "").strip().lower() == "listen-tauri":
        redirect_url = (
            f"{_callback_origin(_NATIVE_CALLBACK_URL, app_id=app_id)}/auth/callback"
        )
        fragment = urlencode({"desktop": "tauri", "code": code, "state": state})
        return f"{redirect_url}#{fragment}"

    if native_oauth_auth.is_decks_app_id(app_id):
        if not native_oauth_auth.is_decks_loopback_callback_url(return_to):
            raise HTTPException(status_code=400, detail="Invalid native OAuth callback")
        redirect_url = _append_query_param(str(return_to), "code", code)
        return _append_query_param(redirect_url, "state", state)

    redirect_url = (
        return_to
        if return_to in native_oauth_auth.NATIVE_OAUTH_CALLBACK_URLS
        else _NATIVE_CALLBACK_URL
    )
    redirect_url = _append_query_param(redirect_url, "code", code)
    return _append_query_param(redirect_url, "state", state)


def _post_auth_redirect_url(return_to: str, token: str) -> str:
    parsed = urlparse(return_to)
    if parsed.path in {"/auth/callback", "/oauth/callback"}:
        return _append_query_param(return_to, "token", token)
    return return_to


def _raise_oauth_identity_conflict(provider: str, exc: SAIntegrityError) -> None:
    lower = str(exc).lower()
    if (
        "google_id" in lower
        or "idx_user_external_identities" in lower
        or "user_external_identities" in lower
    ):
        raise HTTPException(
            status_code=409,
            detail=f"{provider.title()} account is already linked to another user",
        ) from exc
    raise exc


def _consume_oauth_signup_invite(
    invite_token: str | None, *, email: str | None
) -> None:
    """Require an invite or admin setup for OAuth-created accounts."""
    if count_users() <= 0:
        raise HTTPException(
            status_code=403,
            detail="No users configured yet. Set up the admin account first.",
        )

    invite_required = get_setting("auth_invite_only", "false") == "true"
    registration_open = get_setting("open_registration") == "true"
    if registration_open and not invite_required:
        return

    if not invite_token or not consume_auth_invite(invite_token, email=email):
        raise HTTPException(
            status_code=403, detail="Invite token required or does not match this email"
        )


def _consume_registration_invite(
    invite_token: str | None, *, email: str | None
) -> None:
    if not invite_token:
        raise HTTPException(status_code=403, detail="Invite token required")
    if not consume_auth_invite(invite_token, email=email):
        raise HTTPException(
            status_code=403,
            detail="Invite token invalid, expired, or does not match this email",
        )


def _request_user_is_admin(request: Request) -> bool:
    user = getattr(request.state, "user", None)
    return bool(user and user.get("role") == "admin")


def _build_oauth_state(
    *,
    provider: str,
    return_to: str | None,
    mode: str,
    user_id: int | None,
    invite_token: str | None,
    app_id: str | None = None,
    native_code_challenge: str | None = None,
    native_state: str | None = None,
    session_id: str | None = None,
) -> tuple[str, str]:
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    invite_key = None
    if invite_token:
        invite_key = secrets.token_urlsafe(32)
        _store_oauth_invite_token(invite_key, invite_token)
    payload = {
        "provider": provider,
        "return_to": return_to,
        "mode": mode,
        "user_id": user_id,
        "invite_key": invite_key,
        "app_id": app_id,
        "native_code_challenge": native_code_challenge,
        "native_state": native_state,
        "session_id": session_id,
        "nonce": nonce,
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
    }
    state = jwt.encode(payload, _oauth_state_secret(), algorithm="HS256")
    _store_oauth_verifier(nonce, verifier)
    return state, verifier


def _oauth_pending_unavailable() -> HTTPException:
    return HTTPException(
        status_code=503, detail="OAuth sign-in is temporarily unavailable"
    )


def _store_oauth_pending(prefix: str, key: str, value: str) -> None:
    redis_key = f"{prefix}:{key}"
    r = _get_rate_limit_redis()
    if r is not None:
        try:
            r.setex(redis_key, _OAUTH_PENDING_TTL_SECONDS, value)
        except Exception as exc:
            log.warning("Failed to store pending OAuth data in Redis", exc_info=True)
            raise _oauth_pending_unavailable() from exc
        return
    if not local_memory_allowed():
        raise _oauth_pending_unavailable()
    now = datetime.now(timezone.utc)
    with _oauth_pending_lock:
        for expired_key in [
            k
            for k, (_, expires_at) in _oauth_pending_memory.items()
            if expires_at <= now
        ]:
            del _oauth_pending_memory[expired_key]
        _oauth_pending_memory[redis_key] = (
            value,
            now + timedelta(seconds=_OAUTH_PENDING_TTL_SECONDS),
        )


def _take_oauth_pending(prefix: str, key: str | None) -> str | None:
    if not key:
        return None
    redis_key = f"{prefix}:{key}"
    r = _get_rate_limit_redis()
    if r is not None:
        try:
            value = r.getdel(redis_key)
        except Exception as exc:
            log.warning("Failed to read pending OAuth data from Redis", exc_info=True)
            raise _oauth_pending_unavailable() from exc
        if isinstance(value, bytes):
            return value.decode("utf-8")
        return str(value) if value else None
    if not local_memory_allowed():
        raise _oauth_pending_unavailable()
    with _oauth_pending_lock:
        record = _oauth_pending_memory.pop(redis_key, None)
    if not record:
        return None
    value, expires_at = record
    if expires_at <= datetime.now(timezone.utc):
        return None
    return value


def _store_oauth_invite_token(key: str, token: str) -> None:
    """Store an invite token server-side so it never appears in OAuth redirect URLs."""
    _store_oauth_pending(_OAUTH_INVITE_PREFIX, key, token)


def _retrieve_oauth_invite_token(key: str | None) -> str | None:
    """Retrieve an invite token stored server-side during OAuth flow."""
    return _take_oauth_pending(_OAUTH_INVITE_PREFIX, key)


def _store_oauth_verifier(nonce: str, verifier: str) -> None:
    _store_oauth_pending(_OAUTH_VERIFIER_PREFIX, nonce, verifier)


def _take_oauth_verifier(nonce: str | None) -> str | None:
    return _take_oauth_pending(_OAUTH_VERIFIER_PREFIX, nonce)


def _oauth_state_secret() -> bytes:
    return hmac.new(
        _get_jwt_secret().encode("utf-8"), _OAUTH_STATE_KEY_CONTEXT, hashlib.sha256
    ).digest()


def _parse_oauth_state(state: str) -> dict:
    try:
        return jwt.decode(state, _oauth_state_secret(), algorithms=["HS256"])
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=400, detail="Invalid OAuth state") from exc


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _associated_app_ids() -> list[str]:
    configured = os.environ.get("APPLE_ASSOCIATED_APP_IDS", "")
    if configured.strip():
        return [part.strip() for part in configured.split(",") if part.strip()]
    team_id = os.environ.get("APPLE_TEAM_ID", "").strip()
    if not team_id:
        return []
    bundle_id = os.environ.get(
        "APPLE_LISTEN_BUNDLE_ID", "org.lespedants.crate.listen"
    ).strip()
    return [f"{team_id}.{bundle_id}"]


@router.get("/apple-app-site-association", include_in_schema=False)
def apple_app_site_association():
    app_ids = _associated_app_ids()
    if not app_ids:
        raise HTTPException(
            status_code=404, detail="Apple associated app id is not configured"
        )
    return JSONResponse(
        {
            "applinks": {
                "apps": [],
                "details": [
                    {
                        "appID": app_id,
                        "paths": ["/auth/callback*"],
                    }
                    for app_id in app_ids
                ],
            },
        }
    )


def _build_apple_client_secret() -> str:
    now = datetime.now(timezone.utc)
    team_id = os.environ["APPLE_TEAM_ID"]
    client_id = os.environ["APPLE_CLIENT_ID"]
    key_id = os.environ["APPLE_KEY_ID"]
    private_key = os.environ["APPLE_PRIVATE_KEY"].replace("\\n", "\n")
    return jwt.encode(
        {
            "iss": team_id,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(days=180)).timestamp()),
            "aud": "https://appleid.apple.com",
            "sub": client_id,
        },
        private_key,
        algorithm="ES256",
        headers={"kid": key_id},
    )


def _create_login_session(
    user: dict,
    request: Request,
    *,
    app_id: str | None = None,
    session_id: str | None = None,
) -> tuple[str, dict, str | None]:
    user = _ensure_user_active(user)
    app = _session_app_id(app_id or request.headers.get("x-crate-app"))
    session_expiry_hours = _session_expiry_hours(request, app_id=app)
    access_expiry_hours = _access_expiry_hours(request, app_id=app)
    expires_at_dt = datetime.now(timezone.utc) + timedelta(hours=session_expiry_hours)
    expires_at = expires_at_dt.isoformat()
    session_id = session_id or secrets.token_urlsafe(24)
    session = create_session(
        session_id,
        user["id"],
        expires_at,
        last_seen_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        app_id=app,
        device_label=request.headers.get("x-device-label"),
        device_fingerprint=_request_device_fingerprint(request, app_id=app),
    )
    session_id = str(session["id"])
    token = create_jwt(
        user["id"],
        user["email"],
        user["role"],
        username=user.get("username"),
        name=user.get("name"),
        session_id=session_id,
        expires_in_hours=access_expiry_hours,
    )
    refresh_token = (
        create_refresh_jwt(user["id"], session_id, expires_at_dt)
        if _is_refresh_capable_client(request, app_id=app)
        else None
    )
    return token, session, refresh_token


def _resolve_provider_subject(
    provider: str, payload: dict
) -> tuple[str, str, str | None, str | None]:
    if provider == "google":
        return (
            payload["id"],
            payload.get("email") or "",
            payload.get("name"),
            payload.get("picture"),
        )
    if provider == "apple":
        return payload["sub"], payload.get("email") or "", payload.get("name"), None
    raise HTTPException(status_code=400, detail="Unsupported provider")


@overload
def _iso_datetime(value: datetime) -> str: ...


@overload
def _iso_datetime(value: str) -> str: ...


@overload
def _iso_datetime(value: None) -> None: ...


def _iso_datetime(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _access_expires_at_from_token(token: str) -> datetime | None:
    try:
        payload = jwt.decode(
            token,
            options={"verify_signature": False, "verify_exp": False},
        )
    except Exception:
        return None
    exp = payload.get("exp")
    if isinstance(exp, datetime):
        return exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)
    if isinstance(exp, (int, float)):
        return datetime.fromtimestamp(exp, timezone.utc)
    return None


def _coerce_aware_datetime(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _auth_login_payload(
    user: dict, token: str, session: dict, refresh_token: str | None = None
) -> dict:
    payload = {
        **_user_public(user),
        "token": token,
        "access_expires_at": _iso_datetime(_access_expires_at_from_token(token)),
        "refresh_token": refresh_token,
    }
    payload["session"] = {
        "id": session["id"],
        "expires_at": _iso_datetime(session.get("expires_at")),
    }
    return payload


def _set_login_cookies(
    response: Response,
    request: Request,
    token: str,
    refresh_token: str | None = None,
    *,
    app_id: str | None = None,
    return_to: str | None = None,
) -> None:
    if _is_decks_client(request, app_id=app_id):
        return
    _clear_cookies_for_context(
        response,
        request,
        app_id=app_id,
        return_to=return_to,
    )
    _set_auth_cookie(
        response,
        token,
        _cookie_name_for_context(request, app_id=app_id, return_to=return_to),
        max_age=_access_max_age_seconds(request, app_id=app_id, return_to=return_to),
        request=request,
    )
    if refresh_token:
        _set_refresh_cookie(
            response,
            refresh_token,
            max_age=_session_max_age_seconds(
                request, app_id=app_id, return_to=return_to
            ),
            request=request,
        )


_AUTH_PUBLIC_RESPONSES = merge_responses(
    {
        400: error_response("The request could not be processed."),
        401: error_response("Authentication failed or the credentials were invalid."),
        403: error_response(
            "This authentication flow is disabled or requires additional access."
        ),
        404: error_response("The requested auth resource could not be found."),
        409: error_response(
            "The request conflicts with the current authentication state."
        ),
        422: error_response("The request payload failed validation."),
    }
)

_AUTH_PRIVATE_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        400: error_response("The request could not be processed."),
        404: error_response("The requested auth resource could not be found."),
        409: error_response(
            "The request conflicts with the current authentication state."
        ),
        422: error_response("The request payload failed validation."),
    },
)

_AUTH_ADMIN_RESPONSES = merge_responses(
    AUTH_ERROR_RESPONSES,
    {
        400: error_response("The request could not be processed."),
        404: error_response("The requested auth resource could not be found."),
        409: error_response(
            "The request conflicts with the current authentication state."
        ),
        422: error_response("The request payload failed validation."),
    },
)


# ── Middleware ───────────────────────────────────────────────────


def _is_agent_resource(path: str) -> bool:
    path = path.rstrip("/")
    if path == "/mcp":
        return True
    if not path.startswith("/mcp/artifacts/"):
        return False
    identifier = path.removeprefix("/mcp/artifacts/")
    try:
        return str(UUID(identifier)) == identifier.lower()
    except ValueError:
        return False


def _has_machine_credential(request: Request) -> bool:
    credentials = request.headers.getlist("Authorization")
    credentials.extend(
        value
        for name, value in request.query_params.multi_items()
        if name in {"token", "media_ticket"}
    )
    cookie_names = {
        COOKIE_NAME,
        COOKIE_NAME_LISTEN,
        COOKIE_NAME_LISTEN_REFRESH,
        "crate_token",
    }
    # Inspect each value before normal cookie lookup collapses duplicate names.
    for header in request.headers.getlist("Cookie"):
        for cookie in header.split(";"):
            credentials.extend(
                value
                for name, value in cookie_parser(cookie).items()
                if name in cookie_names
            )
    return any("crate_mcp_" in value for value in credentials)


PASSWORD_CHANGE_REQUIRED_DETAIL = "Password change required"
_PASSWORD_CHANGE_ALLOWED_REQUESTS = frozenset(
    {
        ("GET", "/api/auth/me"),
        ("POST", "/api/auth/change-password"),
        ("PUT", "/api/me/password"),
        ("POST", "/api/auth/logout"),
        ("POST", "/api/auth/heartbeat"),
        ("POST", "/api/auth/refresh"),
    }
)


def _password_change_blocks(user: dict | None, method: str, path: str) -> bool:
    return (
        bool(user and user.get("password_change_required"))
        and method != "OPTIONS"
        and path.startswith("/api/")
        and (method, path.rstrip("/")) not in _PASSWORD_CHANGE_ALLOWED_REQUESTS
    )


class AuthMiddleware:
    """Resolve auth via Bearer header, media ticket, or cookie (in that order).

    Falls back to Remote-User headers from trusted reverse proxy.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    def _resolve_session_user(
        self, user_id: int, session_id: str | None
    ) -> dict | None:
        from crate.api.auth_cache import get_cached_session, get_cached_user

        session = get_cached_session(session_id) if session_id else None
        if session_id and (
            not session
            or int(session.get("user_id") or 0) != user_id
            or session.get("revoked_at") is not None
            or (
                session.get("expires_at")
                and session["expires_at"] <= datetime.now(timezone.utc)
            )
        ):
            return None

        current_user = get_cached_user(user_id)
        if not current_user or _user_status(current_user) != "active":
            return None

        return {
            "id": current_user["id"],
            "email": current_user["email"],
            "role": current_user.get("role", "user"),
            "username": current_user.get("username"),
            "name": current_user.get("name"),
            "session_id": session_id,
            "password_change_required": bool(
                current_user.get("password_change_required")
            ),
        }

    def _resolve_token_user(self, token: str) -> dict | None:
        payload = verify_jwt(token)
        if not payload:
            return None
        try:
            user_id = int(payload["user_id"])
        except (KeyError, TypeError, ValueError):
            return None
        session_id = payload.get("sid")
        return self._resolve_session_user(
            user_id,
            str(session_id) if session_id else None,
        )

    def _access_token_user(self, resolved: dict | None) -> dict | None:
        if not resolved:
            return None
        bound_session_id = resolved.get("session_id")
        if bound_session_id and not self._resolve_session_user(
            resolved["user_id"], str(bound_session_id)
        ):
            return None
        return {
            "id": resolved["user_id"],
            "email": resolved["email"],
            "role": resolved.get("role", "user"),
            "username": resolved.get("username"),
            "name": resolved.get("name"),
            "session_id": None,
            "auth_type": "access_token",
            "access_token_id": resolved["id"],
            "token_type": resolved.get("token_type"),
            "scopes": resolved["scopes"],
        }

    def _resolve_access_token_user(self, token: str) -> dict | None:
        from crate.db.repositories.access_tokens import resolve_access_token

        return self._access_token_user(resolve_access_token(token))

    def _resolve_access_token_user_by_id(self, token_id: int) -> dict | None:
        from crate.db.repositories.access_tokens import resolve_access_token_by_id

        return self._access_token_user(resolve_access_token_by_id(token_id))

    async def resolve_user(self, request: Request) -> dict | None:
        # Machine credentials never participate in the human fallback chain.
        if _is_agent_resource(request.url.path) or _has_machine_credential(request):
            return None
        user = None

        # 1. Bearer token auth (primary for all clients)
        token = None
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
        # 2. Media ticket (audio/image streams where headers can't be set)
        # 3. Cookie auth — try app-specific cookie first, then default
        if token:
            resolver = (
                self._resolve_access_token_user
                if token.startswith("crv_")
                else self._resolve_token_user
            )
            user = await run_in_threadpool(resolver, token)
        else:
            media_ticket = request.query_params.get("media_ticket")
            if media_ticket:
                from crate.media_access import (
                    media_audience_for_path,
                    validate_media_access_ticket,
                )

                audience = media_audience_for_path(request.url.path)
                validated = (
                    validate_media_access_ticket(
                        media_ticket,
                        audience=audience,
                        request_path=request.url.path,
                    )
                    if audience
                    else None
                )
                if validated:
                    if validated.access_token_id is not None:
                        user = await run_in_threadpool(
                            self._resolve_access_token_user_by_id,
                            validated.access_token_id,
                        )
                        if user and user.get("id") != validated.user_id:
                            user = None
                    else:
                        user = await run_in_threadpool(
                            self._resolve_session_user,
                            validated.user_id,
                            validated.session_id,
                        )

        if not user and not token:
            for cookie_name in _auth_cookie_candidates(request):
                cookie_token = request.cookies.get(cookie_name)
                if not cookie_token:
                    continue
                user = await run_in_threadpool(self._resolve_token_user, cookie_token)
                if user:
                    request.state.cookie_authenticated = True
                    break

        if not user:
            # Only trust Remote-User from a trusted reverse proxy that knows
            # the shared secret. Docker network source alone is not enough:
            # any compromised container on the network could forge headers.
            client_ip = request.client.host if request.client else ""
            is_trusted_proxy = (
                client_ip.startswith("172.")
                or client_ip.startswith("10.")
                or client_ip == "127.0.0.1"
            )
            remote_user = (
                request.headers.get("Remote-User")
                if is_trusted_proxy and _has_valid_forward_auth_secret(request)
                else None
            )
            if remote_user:
                groups_raw = request.headers.get("Remote-Groups", "")
                groups = [g.strip() for g in groups_raw.split(",") if g.strip()]
                role = (request.headers.get("Remote-Role") or "").strip().lower()
                user = {
                    "id": None,
                    "email": remote_user,
                    "role": "admin"
                    if role == "admin" or "admins" in groups
                    else "user",
                }
                request.state.proxy_authenticated = True

        if user and user.get("auth_type") == "access_token":
            if not _is_access_token_request(user, request.method, request.url.path):
                _refuse_access_token_user(request, user)
                return None
        return user

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive=receive)
        if not _is_agent_resource(request.url.path) and _has_machine_credential(
            request
        ):
            response = JSONResponse(
                {"error": "MCP_CREDENTIAL_WRONG_RESOURCE"}, status_code=401
            )
            await response(scope, receive, send)
            return
        scope.setdefault("state", {})
        user = await self.resolve_user(request)
        if user and user.get("auth_type") == "access_token":
            if not _is_access_token_request(user, request.method, request.url.path):
                _refuse_access_token_user(request, user)
                user = None
        if getattr(request.state, "native_device_token_refused", False):
            # A device token is refused outright, never downgraded to anonymous.
            response = JSONResponse(
                {"detail": NATIVE_DEVICE_ROUTE_REFUSED_DETAIL}, status_code=403
            )
            await response(scope, receive, send)
            return
        if _password_change_blocks(user, request.method, request.url.path):
            response = JSONResponse(
                {"detail": PASSWORD_CHANGE_REQUIRED_DETAIL}, status_code=403
            )
            await response(scope, receive, send)
            return
        scope["state"]["user"] = user
        await self.app(scope, receive, send)


def _require_admin(request: Request) -> dict:
    return require_permission(request, "admin.access")


def _require_users_view(request: Request) -> dict:
    return require_permission(request, "users.view")


def _require_users_manage(request: Request) -> dict:
    return require_permission(request, "users.manage")


def _require_users_create(request: Request) -> dict:
    return require_permission(request, "users.create")


def _require_users_status_manage(request: Request) -> dict:
    return require_permission(request, "users.status.manage")


def _require_users_password_manage(request: Request) -> dict:
    return require_permission(request, "users.password.manage")


def _require_users_sessions_manage(request: Request) -> dict:
    return require_permission(request, "users.sessions.manage")


def _require_users_delete(request: Request) -> dict:
    return require_permission(request, "users.delete")


def _require_roles_view(request: Request) -> dict:
    return require_permission(request, "roles.view")


def _require_roles_assign(request: Request) -> dict:
    return require_permission(request, "roles.assign")


def _require_roles_manage(request: Request) -> dict:
    return require_permission(request, "roles.manage")


def _require_auth_manage(request: Request) -> dict:
    return require_permission(request, "auth.manage")


def _require_vdj_scope(request: Request, scope: str) -> dict:
    user = _require_auth(request)
    if user.get("auth_type") != "access_token":
        return user
    if not vdj_enabled():
        raise HTTPException(
            status_code=403,
            detail="VirtualDJ integration is disabled on this server",
        )
    if scope not in set(user.get("scopes") or []):
        raise HTTPException(
            status_code=403,
            detail=f"Access token is missing required scope: {scope}",
        )
    return user


def _continuation_token_user(request: Request) -> dict | None:
    from crate.db.repositories.access_tokens import (
        PLAYBACK_CONTINUATION_SCOPE,
        PLAYBACK_CONTINUATION_TOKEN_TYPE,
    )

    user = _require_auth(request)
    if (
        user.get("auth_type") != "access_token"
        or user.get("token_type") != PLAYBACK_CONTINUATION_TOKEN_TYPE
    ):
        return None
    if PLAYBACK_CONTINUATION_SCOPE not in set(user.get("scopes") or []):
        raise HTTPException(
            status_code=403,
            detail=(
                f"Access token is missing required scope: {PLAYBACK_CONTINUATION_SCOPE}"
            ),
        )
    return user


def _require_continuation_token(request: Request) -> dict:
    user = _continuation_token_user(request)
    if user is None:
        raise HTTPException(
            status_code=403,
            detail="A playback continuation token is required",
        )
    return user


def _require_continuation_access(request: Request) -> dict:
    """A playback continuation token, or a native device token (AA4).

    Both read their queue descriptor from their own token row: JS mints a
    continuation token with it, and the device queue endpoint records it on
    the device token for the radios and mixes native code starts.
    """
    user = _continuation_token_user(request) or _native_device_token_user(request)
    if user is None:
        raise HTTPException(
            status_code=403,
            detail="A playback continuation token is required",
        )
    return user


def _native_device_token_user(request: Request) -> dict | None:
    """The caller when it holds a native device token, else None."""
    return _as_native_device_token_user(_require_auth(request))


def _as_native_device_token_user(user: dict) -> dict | None:
    """`user` when it is a native device token holding its scope, else None."""
    from crate.db.repositories.access_tokens import NATIVE_DEVICE_SCOPE

    if not _is_native_device_token_user(user):
        return None
    if NATIVE_DEVICE_SCOPE not in set(user.get("scopes") or []):
        raise HTTPException(
            status_code=403,
            detail=f"Access token is missing required scope: {NATIVE_DEVICE_SCOPE}",
        )
    return user


def _require_vdj_scope_or_native_device(request: Request, scope: str) -> dict:
    """A session, a native device token, or a VirtualDJ token holding `scope`.

    The middleware already limits device tokens to their route allowlist.
    """
    return _native_device_token_user(request) or _require_vdj_scope(request, scope)


def _require_stream_access(request: Request) -> dict:
    return _continuation_token_user(request) or _require_vdj_scope_or_native_device(
        request, "vdj.media.read"
    )


def _require_transition_plan_access(request: Request) -> dict:
    return _continuation_token_user(request) or _require_vdj_scope_or_native_device(
        request, "vdj.smart_mix.read"
    )


# ── Routes ───────────────────────────────────────────────────────


@router.post(
    "/login",
    response_model=AuthLoginResponse,
    responses=_AUTH_PUBLIC_RESPONSES,
    summary="Log in with email and password",
)
def login(request: Request, body: LoginRequest):
    if not _password_enabled():
        raise HTTPException(status_code=403, detail="Password login is disabled")
    _enforce_login_rate_limit(body.email, request)
    user = get_user_by_email(body.email)
    password_hash = user.get("password_hash") if user else None
    if not user or not password_hash:
        _reject_invalid_login(body.email, request)
        raise HTTPException(status_code=401, detail="Invalid email or password")
    _ensure_user_active(user)
    if not verify_password(body.password, str(password_hash)):
        _reject_invalid_login(body.email, request)
        raise HTTPException(status_code=401, detail="Invalid email or password")
    _clear_failed_login(body.email, request)
    update_user_last_login(user["id"])
    token, session, refresh_token = _create_login_session(user, request)
    response = JSONResponse(
        content=_auth_login_payload(user, token, session, refresh_token)
    )
    _set_login_cookies(response, request, token, refresh_token)
    return response


@router.post(
    "/register",
    response_model=AuthLoginResponse,
    responses=_AUTH_PUBLIC_RESPONSES,
    status_code=201,
    summary="Register a new user account",
)
def register(request: Request, body: RegisterRequest):
    rate_key = f"register:{body.email}"
    _enforce_login_rate_limit(rate_key, request)
    try:
        invite_token_to_consume: str | None = None
        user_count = count_users()
        if user_count > 0:
            open_registration = get_setting("open_registration") == "true"
            invite_only = get_setting("auth_invite_only", "false") == "true"
            is_admin = _request_user_is_admin(request)
            if not open_registration and not is_admin:
                invite_token_to_consume = body.invite_token
            elif open_registration and invite_only:
                invite_token_to_consume = body.invite_token
        if len(body.password) < 8:
            raise HTTPException(
                status_code=400, detail="Password must be at least 8 characters"
            )
        _validate_email_domain(body.email)
        existing = get_user_by_email(body.email)
        if existing:
            raise HTTPException(status_code=409, detail="Email already registered")
        if invite_token_to_consume is not None:
            _consume_registration_invite(invite_token_to_consume, email=body.email)
        pw_hash = hash_password(body.password)
        user = create_user(
            email=body.email,
            name=body.name,
            password_hash=pw_hash,
            role="user",
        )
        update_user_last_login(user["id"])
        token, session, refresh_token = _create_login_session(user, request)
    except HTTPException:
        _record_failed_login(rate_key, request)
        raise

    _clear_failed_login(rate_key, request)
    response = JSONResponse(
        content=_auth_login_payload(user, token, session, refresh_token),
        status_code=201,
    )
    _set_login_cookies(response, request, token, refresh_token)
    return response


@router.post(
    "/refresh",
    response_model=AuthRefreshResponse,
    responses=_AUTH_PUBLIC_RESPONSES,
    summary="Refresh a Listen access token",
)
def refresh_auth(request: Request, body: RefreshTokenRequest | None = None):
    refresh_token = (body.refresh_token if body else None) or request.cookies.get(
        COOKIE_NAME_LISTEN_REFRESH
    )
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token required")

    payload = verify_refresh_jwt(refresh_token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    session_id = payload.get("sid")
    user_id = payload.get("user_id")
    if not isinstance(user_id, (str, int)):
        raise HTTPException(status_code=401, detail="Invalid refresh token")
    try:
        user_id_int = int(user_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid refresh token") from None
    session = get_session(session_id) if session_id else None
    if not session or session.get("revoked_at") is not None:
        raise HTTPException(
            status_code=401, detail="Refresh session is no longer valid"
        )
    if int(session.get("user_id") or 0) != user_id_int:
        raise HTTPException(status_code=401, detail="Refresh token session mismatch")

    expires_at = _coerce_aware_datetime(session.get("expires_at"))
    now = datetime.now(timezone.utc)
    if expires_at is None or expires_at <= now:
        raise HTTPException(status_code=401, detail="Refresh session expired")

    user = get_user_by_id(user_id_int)
    if not user:
        raise HTTPException(status_code=401, detail="Refresh user no longer exists")
    _ensure_user_active(user)

    session_app_id = session.get("app_id")
    refreshed = (
        touch_session(
            session["id"],
            last_seen_ip=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            app_id=_session_app_id(
                session_app_id or request.headers.get("x-crate-app")
            ),
            device_label=request.headers.get("x-device-label")
            or session.get("device_label"),
            device_fingerprint=_request_device_fingerprint(
                request, app_id=session_app_id
            )
            or session.get("device_fingerprint"),
        )
        or session
    )
    access_token = create_jwt(
        user["id"],
        user["email"],
        user["role"],
        username=user.get("username"),
        name=user.get("name"),
        session_id=refreshed["id"],
        expires_in_hours=_access_expiry_hours(request, app_id=session_app_id),
    )
    next_refresh_token = create_refresh_jwt(user["id"], refreshed["id"], expires_at)
    access_expires_at = _access_expires_at_from_token(access_token)
    response = JSONResponse(
        content={
            "token": access_token,
            "access_expires_at": _iso_datetime(access_expires_at),
            "refresh_token": next_refresh_token,
            "session": {
                "id": refreshed["id"],
                "expires_at": _iso_datetime(refreshed.get("expires_at")),
            },
        }
    )
    if _is_decks_client(request, app_id=session_app_id):
        return response
    _clear_cookies_for_context(response, request, app_id=session_app_id)
    _set_auth_cookie(
        response,
        access_token,
        _cookie_name_for_context(request, app_id=session_app_id),
        max_age=_access_max_age_seconds(request, app_id=session_app_id),
        request=request,
    )
    if _is_listen_request(request, app_id=session_app_id):
        _set_refresh_cookie(
            response,
            next_refresh_token,
            max_age=max(1, int((expires_at - now).total_seconds())),
            request=request,
        )
    return response


@router.post(
    "/logout",
    response_model=OkResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Log out the current session",
)
def logout(request: Request):
    user = getattr(request.state, "user", None)
    if user and user.get("session_id"):
        revoke_session(user["session_id"])
        from crate.api.auth_cache import invalidate_session

        invalidate_session(user["session_id"])
    response = JSONResponse(content={"ok": True})
    _clear_cookies_for_context(response, request)
    return response


@router.get(
    "/me",
    response_model=AuthMeResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Get the authenticated user profile",
)
def auth_me(request: Request):
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    db_user = get_user_by_id(user["id"]) if user.get("id") else None
    if db_user and user.get("auth_type") == "access_token":
        payload = _user_public(db_user)
        payload["username"] = db_user.get("username")
        payload["auth_type"] = "access_token"
        payload["scopes"] = list(user.get("scopes") or [])
        payload["capabilities"] = []
        return payload
    if db_user:
        payload = _user_public(db_user)
        if db_user.get("password_change_required"):
            payload["password_change_required"] = True
        payload["username"] = db_user.get("username")
        payload["bio"] = db_user.get("bio")
        payload["instagram_handle"] = db_user.get("instagram_handle")
        payload["timezone"] = db_user.get("timezone")
        payload["pulse_listed"] = db_user.get("pulse_listed", True) is not False
        payload["session_id"] = user.get("session_id")
        payload["capabilities"] = sorted(get_user_capabilities(db_user))
        payload["connected_accounts"] = list_user_external_identities(user["id"])
        return payload
    return {
        "id": None,
        "email": user["email"],
        "name": None,
        "avatar": None,
        "role": validate_roles(user.get("roles") or [user.get("role")])[0],
        "roles": validate_roles(user.get("roles") or [user.get("role")]),
        "capabilities": sorted(get_user_capabilities(user)),
    }


@router.get(
    "/users/{user_id}/avatar",
    responses=AUTH_ERROR_RESPONSES,
    summary="Proxy a user's external avatar image",
)
def auth_user_avatar(request: Request, user_id: int):
    _require_auth(request)
    target = get_user_by_id(user_id)
    avatar = (target or {}).get("avatar")
    try:
        content, content_type = fetch_avatar(avatar)
    except AvatarUnavailable as exc:
        raise HTTPException(status_code=404, detail="Avatar not available") from exc
    except AvatarProxyError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail="Avatar fetch failed"
        ) from exc

    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Cache-Control": "private, max-age=86400",
            "Vary": "Authorization, Cookie",
        },
    )


@router.get("/verify")
def auth_verify(request: Request):
    """Hard verify: 401 + redirect if not authenticated (for admin, protected services)."""
    user = getattr(request.state, "user", None)
    if not user:
        domain = os.environ.get("DOMAIN", "localhost")
        # Validate X-Forwarded-Host against allowed domains to prevent open redirect
        allowed_hosts = {f"admin.{domain}", f"listen.{domain}", domain}
        original_host = request.headers.get("X-Forwarded-Host", f"admin.{domain}")
        if original_host not in allowed_hosts:
            original_host = f"admin.{domain}"
        original_url = request.headers.get("X-Forwarded-Uri", "/")
        original_proto = request.headers.get("X-Forwarded-Proto", "https")
        redirect_to = f"{original_proto}://{original_host}{original_url}"
        login_url = f"https://admin.{domain}/login?redirect={redirect_to}"
        return Response(status_code=401, headers={"Location": login_url})
    response = Response(status_code=200)
    response.headers["Remote-User"] = user["email"]
    response.headers["Remote-Name"] = user.get("name", "")
    response.headers["Remote-Role"] = user.get("role", "user")
    return response


@router.get("/verify-soft")
def auth_verify_soft(request: Request):
    """Soft verify: always 200 and injects identity headers if authenticated."""
    user = getattr(request.state, "user", None)
    response = Response(status_code=200)
    if user:
        response.headers["Remote-User"] = (
            user.get("username") or user.get("email") or "unknown"
        )
        response.headers["Remote-Name"] = user.get("name") or ""
        response.headers["Remote-Email"] = user.get("email") or ""
        response.headers["Remote-Role"] = user.get("role") or "user"
    return response


# ── Auth config (public) ───────────────────────────────────────


@router.get(
    "/config",
    response_model=AuthConfigResponse,
    summary="Get public authentication configuration",
)
def auth_config(request: Request):
    """Return available auth methods (no secrets exposed)."""
    providers = _provider_status(request)
    return {
        "google": providers["google"]["enabled"] and providers["google"]["configured"],
        "apple": providers["apple"]["enabled"] and providers["apple"]["configured"],
        "discogs": False,
        "password": providers["password"]["enabled"],
        "invite_only": get_setting("auth_invite_only", "false") == "true",
    }


@router.get(
    "/providers",
    response_model=AuthProvidersResponse,
    summary="List configured authentication providers",
)
def auth_providers(request: Request):
    return _provider_status(request)


@router.get(
    "/sessions",
    response_model=list[AuthSessionResponse],
    responses=AUTH_ERROR_RESPONSES,
    summary="List active sessions for the current user",
)
def auth_sessions(request: Request):
    user = _require_auth(request)
    return list_sessions(user["id"], include_revoked=False)


@router.post(
    "/heartbeat",
    response_model=OkResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Refresh the current session heartbeat",
)
def auth_heartbeat(request: Request, body: HeartbeatRequest):
    user = _require_auth(request)
    if user.get("session_id"):
        from crate.api.auth_cache import should_touch_session

        if should_touch_session(user["session_id"]):
            touch_session(
                user["session_id"],
                last_seen_ip=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                app_id=_session_app_id(
                    body.app_id or request.headers.get("x-crate-app")
                ),
                device_label=body.device_label or request.headers.get("x-device-label"),
                device_fingerprint=_request_device_fingerprint(
                    request, app_id=body.app_id or request.headers.get("x-crate-app")
                ),
            )
    return {"ok": True}


@router.delete(
    "/sessions/{session_id}",
    response_model=OkResponse,
    responses=_AUTH_PRIVATE_RESPONSES,
    summary="Revoke one of the current user's sessions",
)
def auth_revoke_session(request: Request, session_id: str):
    user = _require_auth(request)
    sessions = {
        session["id"] for session in list_sessions(user["id"], include_revoked=True)
    }
    if session_id not in sessions:
        raise HTTPException(status_code=404, detail="Session not found")
    revoke_session(session_id)
    # Drop the cached row now so the session and the tokens bound to it
    # (continuation, native device) stop working on this worker immediately.
    _invalidate_auth_session(session_id)
    response = JSONResponse({"ok": True})
    if user.get("session_id") == session_id:
        _clear_auth_cookie(response, _cookie_name_for_request(request), request=request)
        _clear_refresh_cookie(response, request=request)
    return response


@router.post(
    "/sessions/revoke-all",
    response_model=RevokeSessionsResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Revoke all other sessions for the current user",
)
def auth_revoke_all_sessions(request: Request):
    user = _require_auth(request)
    revoked = _revoke_user_sessions(user["id"], user.get("session_id"))
    return {"ok": True, "revoked": revoked}


# ── Profile ────────────────────────────────────────────────────


@router.put(
    "/profile",
    response_model=AuthUserPublicResponse,
    responses=_AUTH_PRIVATE_RESPONSES,
    summary="Update the authenticated user's profile",
)
def update_profile(request: Request, body: UpdateProfileRequest):
    user = _require_auth(request)
    fields = {}
    if body.name is not None:
        fields["name"] = body.name
    if body.username is not None:
        fields["username"] = body.username
    if body.bio is not None:
        fields["bio"] = body.bio
    if body.instagram_handle is not None:
        fields["instagram_handle"] = body.instagram_handle or None
    if body.timezone is not None:
        fields["timezone"] = body.timezone or None
    if body.pulse_listed is not None:
        fields["pulse_listed"] = body.pulse_listed
    if not fields:
        raise HTTPException(status_code=400, detail="No fields to update")
    try:
        updated = update_user(user["id"], **fields)
    except SAIntegrityError as exc:
        if "users_username_key" in str(exc):
            raise HTTPException(
                status_code=409, detail="Username is already taken"
            ) from exc
        raise
    if not updated:
        raise HTTPException(status_code=404, detail="User not found")
    if "timezone" in fields:
        schedule_user_listening_refresh(user["id"])
    if "pulse_listed" in fields:
        schedule_instance_stats_dashboard_refresh()
    # Re-issue the short-lived access token with updated display fields.
    expiry_hours = _access_expiry_hours(request)
    token = create_jwt(
        updated["id"],
        updated["email"],
        updated["role"],
        username=updated.get("username"),
        name=updated.get("name"),
        session_id=user.get("session_id"),
        expires_in_hours=expiry_hours,
    )
    response = JSONResponse(content=_user_public(updated))
    _set_auth_cookie(
        response,
        token,
        _cookie_name_for_request(request),
        max_age=expiry_hours * 3600,
        request=request,
    )
    return response


@router.post(
    "/change-password",
    response_model=OkResponse,
    responses=_AUTH_PRIVATE_RESPONSES,
    summary="Change the authenticated user's password",
)
def change_password(request: Request, body: ChangePasswordRequest):
    user = _require_auth(request)
    db_user = get_user_by_id(user["id"])
    if not db_user:
        raise HTTPException(status_code=404, detail="User not found")
    if db_user.get("password_hash"):
        if not verify_password(body.current_password, db_user["password_hash"]):
            raise HTTPException(status_code=401, detail="Current password is incorrect")
    if len(body.new_password) < 8:
        raise HTTPException(
            status_code=400, detail="Password must be at least 8 characters"
        )
    _ensure_required_password_change_differs(db_user, body.new_password)
    new_hash = hash_password(body.new_password)
    update_user(user["id"], password_hash=new_hash, password_change_required=False)
    _invalidate_auth_user(user["id"])
    return {"ok": True}


def _ensure_required_password_change_differs(db_user: dict, new_password: str) -> None:
    if (
        db_user.get("password_change_required")
        and db_user.get("password_hash")
        and verify_password(new_password, db_user["password_hash"])
    ):
        raise HTTPException(
            status_code=400,
            detail="Choose a password different from the initial one",
        )


@router.post(
    "/subsonic-token",
    response_model=SubsonicCredentialCreatedResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Create or rotate an OpenSubsonic API key",
)
def generate_subsonic_token(request: Request):
    """Generate or rotate a one-time-display OpenSubsonic API key."""
    from crate.subsonic.auth import create_user_credential

    user = _require_auth(request)
    return {"api_key": create_user_credential(user["id"])}


@router.delete(
    "/subsonic-token",
    response_model=OkResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Revoke the OpenSubsonic API key",
)
def delete_subsonic_token(request: Request):
    """Revoke the current user's OpenSubsonic API key."""
    from crate.subsonic.auth import revoke_user_credential

    user = _require_auth(request)
    revoke_user_credential(user["id"])
    return {"ok": True}


@router.get(
    "/subsonic-token",
    response_model=SubsonicCredentialStatusResponse,
    responses=AUTH_ERROR_RESPONSES,
    summary="Read OpenSubsonic API key status",
)
def get_subsonic_token(request: Request):
    """Report whether an OpenSubsonic key exists without revealing it."""
    from crate.subsonic.auth import has_user_credential

    user = _require_auth(request)
    return {"configured": has_user_credential(user["id"])}


@router.post(
    "/oauth/{provider}/start",
    response_model=OAuthStartResponse,
    responses=_AUTH_PUBLIC_RESPONSES,
    summary="Start an OAuth login flow",
)
def oauth_start(request: Request, provider: str, body: OAuthStartRequest):
    return _oauth_start_response(request, provider, body, mode="login")


def _oauth_start_response(
    request: Request,
    provider: str,
    body: OAuthStartRequest,
    *,
    mode: str,
    user_id: int | None = None,
    session_id: str | None = None,
):
    provider = provider.lower()
    if provider not in {"google", "apple"}:
        raise HTTPException(status_code=404, detail="Unknown auth provider")
    if not _provider_available(provider):
        raise HTTPException(
            status_code=403, detail=f"{provider.title()} login is unavailable"
        )

    app_id = native_oauth_auth.native_binding_app_id(
        _infer_oauth_app_id(request, body.return_to)
    )
    if mode == "native_link":
        _validate_native_oauth_link_start(
            app_id=app_id,
            return_to=body.return_to,
            challenge=body.native_code_challenge,
            state=body.native_state,
        )
        native_exchange = True
    else:
        native_exchange = _validate_native_oauth_start(
            app_id=app_id,
            mode=mode,
            return_to=body.return_to,
            challenge=body.native_code_challenge,
            state=body.native_state,
        )
    state, verifier = _build_oauth_state(
        provider=provider,
        return_to=body.return_to,
        mode=mode,
        user_id=user_id if mode in {"link", "native_link"} else None,
        invite_token=body.invite_token,
        app_id=app_id,
        native_code_challenge=(body.native_code_challenge if native_exchange else None),
        native_state=body.native_state if native_exchange else None,
        session_id=session_id if mode == "native_link" else None,
    )
    common_params = {
        "redirect_uri": _oauth_callback_url(provider, body.return_to, app_id=app_id),
        "response_type": "code",
        "state": state,
        "code_challenge": _pkce_challenge(verifier),
        "code_challenge_method": "S256",
    }
    if provider == "google":
        params = {
            **common_params,
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "scope": "openid email profile",
        }
        if mode in {"link", "native_link"}:
            params["prompt"] = "select_account"
        login_url = f"{GOOGLE_AUTH_URL}?{urlencode(params)}"
    else:
        params = {
            **common_params,
            "client_id": os.environ["APPLE_CLIENT_ID"],
            "scope": "name email",
            "response_mode": "query",
        }
        login_url = f"{APPLE_AUTH_URL}?{urlencode(params)}"
    return {"provider": provider, "login_url": login_url}


def _google_userinfo(code: str, redirect_uri: str, verifier: str) -> dict:
    token_resp = requests.post(
        GOOGLE_TOKEN_URL,
        data={
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        },
        timeout=10,
    )
    if token_resp.status_code != 200:
        raise HTTPException(status_code=401, detail="Google token exchange failed")
    access_token = token_resp.json().get("access_token")
    info_resp = requests.get(
        GOOGLE_USERINFO_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=10,
    )
    if info_resp.status_code != 200:
        raise HTTPException(status_code=401, detail="Failed to get Google user info")
    return info_resp.json()


def _apple_userinfo(code: str, redirect_uri: str, verifier: str) -> dict:
    token_resp = requests.post(
        APPLE_TOKEN_URL,
        data={
            "client_id": os.environ["APPLE_CLIENT_ID"],
            "client_secret": _build_apple_client_secret(),
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        },
        timeout=10,
    )
    if token_resp.status_code != 200:
        raise HTTPException(status_code=401, detail="Apple token exchange failed")
    id_token = token_resp.json().get("id_token")
    if not id_token:
        raise HTTPException(status_code=401, detail="Apple did not return id_token")
    keys_resp = requests.get(APPLE_KEYS_URL, timeout=10)
    keys_resp.raise_for_status()
    header = jwt.get_unverified_header(id_token)
    jwk = next(
        (
            key
            for key in keys_resp.json().get("keys", [])
            if key.get("kid") == header.get("kid")
        ),
        None,
    )
    if not jwk:
        raise HTTPException(status_code=401, detail="Unable to validate Apple token")
    pyjwk = jwt.PyJWK.from_dict(jwk)
    public_key = pyjwk.key
    payload = jwt.decode(
        id_token,
        public_key,
        algorithms=["RS256"],
        audience=os.environ["APPLE_CLIENT_ID"],
        issuer="https://appleid.apple.com",
    )
    return payload


@router.get("/oauth/{provider}/callback")
def oauth_callback(
    request: Request,
    provider: str,
    code: str = "",
    state: str = "",
    error: str = "",
):
    provider = provider.lower()
    if provider not in {"google", "apple"}:
        raise HTTPException(status_code=404, detail="Unknown auth provider")
    if not state or (not code and not error):
        raise HTTPException(status_code=400, detail="Invalid OAuth callback")

    # Key OAuth callback throttling by provider and client IP; using only the
    # provider would let one noisy client lock out everyone else.
    rate_key = f"oauth:{provider}:{_client_ip(request)}"
    _enforce_login_rate_limit(rate_key, request)

    try:
        parsed_state = _parse_oauth_state(state)
    except HTTPException:
        _record_failed_login(rate_key, request)
        raise
    if parsed_state.get("provider") != provider:
        _record_failed_login(rate_key, request)
        raise HTTPException(status_code=400, detail="OAuth provider mismatch")
    if error:
        mode = parsed_state.get("mode")
        if mode == "native_link":
            _validate_native_oauth_link_start(
                app_id=parsed_state.get("app_id"),
                return_to=parsed_state.get("return_to"),
                challenge=parsed_state.get("native_code_challenge"),
                state=parsed_state.get("native_state"),
            )
            callback_url = _NATIVE_LINK_CALLBACK_URL
        elif mode == "login":
            native_exchange = _validate_native_oauth_start(
                app_id=parsed_state.get("app_id"),
                mode=str(mode),
                return_to=parsed_state.get("return_to"),
                challenge=parsed_state.get("native_code_challenge"),
                state=parsed_state.get("native_state"),
            )
            if not native_exchange:
                raise HTTPException(
                    status_code=400, detail="OAuth authorization was denied"
                )
            callback_url = parsed_state.get("return_to") or _NATIVE_CALLBACK_URL
        else:
            raise HTTPException(
                status_code=400, detail="OAuth authorization was denied"
            )
        # Denied flows have no handoff code, so return directly to the
        # registered deep link. Successful Tauri logins use the HTTPS
        # completion page before opening the app.
        redirect_url = _append_query_param(
            callback_url,
            "state",
            str(parsed_state["native_state"]),
        )
        callback_error = (
            "cancelled"
            if error in {"access_denied", "user_cancelled_authorize"}
            else "provider_error"
        )
        return RedirectResponse(
            url=_append_query_param(redirect_url, "error", callback_error)
        )
    if not code:
        raise HTTPException(status_code=400, detail="Invalid OAuth callback")
    app_id = parsed_state.get("app_id")
    redirect_uri = _oauth_callback_url(
        provider, parsed_state.get("return_to"), app_id=app_id
    )
    verifier = _take_oauth_verifier(parsed_state.get("nonce"))
    if not verifier:
        _record_failed_login(rate_key, request)
        raise HTTPException(status_code=400, detail="OAuth state expired or reused")
    try:
        external_payload = (
            _google_userinfo(code, redirect_uri, verifier)
            if provider == "google"
            else _apple_userinfo(code, redirect_uri, verifier)
        )
    except HTTPException:
        _record_failed_login(rate_key, request)
        raise
    external_user_id, email, name, avatar = _resolve_provider_subject(
        provider, external_payload
    )
    if parsed_state.get("mode") == "native_link":
        _validate_native_oauth_link_start(
            app_id=app_id,
            return_to=parsed_state.get("return_to"),
            challenge=parsed_state.get("native_code_challenge"),
            state=parsed_state.get("native_state"),
        )
        raw_target_user_id = parsed_state.get("user_id")
        if isinstance(raw_target_user_id, bool) or not isinstance(
            raw_target_user_id, (int, str)
        ):
            raise HTTPException(
                status_code=400,
                detail="Missing user for native account linking",
            )
        try:
            target_user_id = int(raw_target_user_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail="Missing user for native account linking",
            ) from exc
        initiating_session_id = str(parsed_state.get("session_id") or "")
        _ensure_user_active(get_user_by_id(target_user_id))
        if not initiating_session_id or not _native_oauth_link_session_is_valid(
            target_user_id, initiating_session_id
        ):
            raise HTTPException(
                status_code=401,
                detail="Native OAuth link session expired",
            )
        native_state = str(parsed_state["native_state"])
        try:
            handoff_code = issue_native_oauth_link_handoff(
                user_id=target_user_id,
                session_id=initiating_session_id,
                provider=provider,
                external_user_id=external_user_id,
                external_username=email or None,
                app_id=str(app_id),
                state=native_state,
                challenge=str(parsed_state["native_code_challenge"]),
            )
        except NativeOAuthLinkUnavailable as exc:
            raise HTTPException(
                status_code=503,
                detail="Native OAuth link is temporarily unavailable",
            ) from exc
        _clear_failed_login(rate_key, request)
        redirect_url = _append_query_param(
            _NATIVE_LINK_CALLBACK_URL,
            "code",
            handoff_code,
        )
        return RedirectResponse(
            url=_append_query_param(redirect_url, "state", native_state)
        )

    user = get_user_by_external_identity(provider, external_user_id)
    resolved_via_legacy_google_id = False
    if not user and provider == "google":
        # Compatibility bridge for older installs that stored Google
        # identities only on users.google_id, before
        # user_external_identities became authoritative.
        user = get_user_by_google_id(external_user_id)
        resolved_via_legacy_google_id = user is not None
    # Always sync avatar from OAuth provider
    if user and avatar:
        update_user(user["id"], avatar=avatar)
        user = get_user_by_id(user["id"])
    if user and resolved_via_legacy_google_id:
        try:
            upsert_user_external_identity(
                user["id"],
                provider,
                external_user_id=external_user_id,
                external_username=email,
                status="linked",
                last_error=None,
                metadata={"email": email},
            )
        except SAIntegrityError as exc:
            _raise_oauth_identity_conflict(provider, exc)
    if parsed_state.get("mode") == "link":
        target_user_id = parsed_state.get("user_id")
        if not target_user_id:
            raise HTTPException(
                status_code=400, detail="Missing user for account linking"
            )
        user = get_user_by_id(int(target_user_id))
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        try:
            upsert_user_external_identity(
                user["id"],
                provider,
                external_user_id=external_user_id,
                external_username=email,
                status="linked",
                last_error=None,
                metadata={"email": email},
            )
            if provider == "google" and not user.get("google_id"):
                update_user(user["id"], google_id=external_user_id)
        except SAIntegrityError as exc:
            _raise_oauth_identity_conflict(provider, exc)
        redirect_to = _validate_return_to(parsed_state.get("return_to"))
        response = RedirectResponse(url=redirect_to)
        _clear_failed_login(rate_key, request)
        return response

    if not user:
        if email:
            user = get_user_by_email(email)
        if user:
            try:
                upsert_user_external_identity(
                    user["id"],
                    provider,
                    external_user_id=external_user_id,
                    external_username=email,
                    status="linked",
                    last_error=None,
                    metadata={"email": email},
                )
                if provider == "google" and not user.get("google_id"):
                    update_user(user["id"], google_id=external_user_id)
            except SAIntegrityError as exc:
                _raise_oauth_identity_conflict(provider, exc)
            if avatar:
                update_user(user["id"], avatar=avatar)
            user = get_user_by_id(user["id"])
        else:
            try:
                if not email:
                    raise HTTPException(
                        status_code=400,
                        detail="OAuth provider did not return an email address",
                    )
                _validate_email_domain(email)
                _consume_oauth_signup_invite(
                    _retrieve_oauth_invite_token(parsed_state.get("invite_key")),
                    email=email,
                )
            except HTTPException:
                _record_failed_login(rate_key, request)
                raise
            try:
                user = create_user(
                    email=email,
                    name=name,
                    avatar=avatar,
                    google_id=external_user_id if provider == "google" else None,
                )
                upsert_user_external_identity(
                    user["id"],
                    provider,
                    external_user_id=external_user_id,
                    external_username=email,
                    status="linked",
                    last_error=None,
                    metadata={"email": email},
                )
            except SAIntegrityError as exc:
                _raise_oauth_identity_conflict(provider, exc)

    if not user:
        raise HTTPException(status_code=401, detail="OAuth user could not be loaded")
    _ensure_user_active(user)

    native_challenge = parsed_state.get("native_code_challenge")
    native_state = parsed_state.get("native_state")
    native_exchange = _validate_native_oauth_start(
        app_id=app_id,
        mode=str(parsed_state.get("mode") or ""),
        return_to=parsed_state.get("return_to"),
        challenge=native_challenge,
        state=native_state,
    )
    if native_exchange:
        try:
            handoff_code = issue_native_oauth_handoff(
                user_id=int(user["id"]),
                app_id=str(app_id),
                state=str(native_state),
                challenge=str(native_challenge),
            )
        except NativeOAuthUnavailable as exc:
            raise HTTPException(
                status_code=503,
                detail="Native OAuth exchange is temporarily unavailable",
            ) from exc
        _clear_failed_login(rate_key, request)
        redirect_url = _native_oauth_completion_redirect_url(
            app_id=str(app_id) if app_id else None,
            return_to=parsed_state.get("return_to"),
            code=handoff_code,
            state=str(native_state),
        )
        return RedirectResponse(url=redirect_url)

    update_user_last_login(user["id"])
    token, _session, refresh_token = _create_login_session(user, request, app_id=app_id)
    _clear_failed_login(rate_key, request)

    return_to = parsed_state.get("return_to") or "/"
    safe_return = _validate_return_to(return_to, app_id=app_id)

    if safe_return.startswith("http"):
        redirect_url = _post_auth_redirect_url(safe_return, token)
        access_expires_at = _access_expires_at_from_token(token)
        if access_expires_at and not _is_mcp_return_to(safe_return):
            redirect_url = _append_query_param(
                redirect_url, "access_expires_at", _iso_datetime(access_expires_at)
            )
        if refresh_token and _is_native_listen_app_id(app_id):
            redirect_url = _append_query_param(
                redirect_url, "refresh_token", refresh_token
            )
        response = RedirectResponse(url=redirect_url)
        _set_login_cookies(
            response,
            request,
            token,
            refresh_token,
            app_id=app_id,
            return_to=safe_return,
        )
        return response

    redirect_url = _post_auth_redirect_url(safe_return, token)
    access_expires_at = _access_expires_at_from_token(token)
    if access_expires_at:
        redirect_url = _append_query_param(
            redirect_url, "access_expires_at", _iso_datetime(access_expires_at)
        )
    response = RedirectResponse(url=redirect_url)
    _set_login_cookies(
        response, request, token, refresh_token, app_id=app_id, return_to=safe_return
    )
    return response


@router.post(
    "/native/exchange",
    response_model=AuthLoginResponse,
    responses=_AUTH_PUBLIC_RESPONSES,
    summary="Exchange a native OAuth handoff code",
)
def native_oauth_exchange(request: Request, body: NativeOAuthExchangeRequest):
    if not _native_oauth_exchange_enabled():
        raise HTTPException(
            status_code=503,
            detail="Native OAuth exchange is not enabled",
        )
    app_id = (request.headers.get("x-crate-app") or "").strip().lower()
    if not native_oauth_auth.is_native_app_id(app_id):
        raise HTTPException(status_code=400, detail="Invalid native OAuth client")
    # The handoff is bound to the canonical app ID (`crate-decks` for every
    # `decks/<version>`); the session keeps the client's own header value.
    binding_app_id = native_oauth_auth.native_binding_app_id(app_id) or app_id
    if not _NATIVE_VERIFIER_RE.fullmatch(body.code_verifier):
        raise HTTPException(
            status_code=400,
            detail="Invalid native OAuth code verifier",
        )
    if not _NATIVE_STATE_RE.fullmatch(body.state):
        raise HTTPException(status_code=400, detail="Invalid native OAuth state")
    try:
        completed = get_completed_native_oauth_exchange(
            code=body.code,
            state=body.state,
            verifier=body.code_verifier,
            app_id=binding_app_id,
        )
        if completed is not None:
            return completed
        handoff = consume_native_oauth_handoff(
            code=body.code,
            state=body.state,
            verifier=body.code_verifier,
        )
    except InvalidNativeOAuthHandoff as exc:
        raise HTTPException(
            status_code=401,
            detail="Native OAuth handoff is invalid or expired",
        ) from exc
    except NativeOAuthUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Native OAuth exchange is temporarily unavailable",
        ) from exc
    if not secrets.compare_digest(handoff.app_id, binding_app_id):
        raise HTTPException(status_code=401, detail="Native OAuth client mismatch")
    try:
        user = get_user_by_id(handoff.user_id)
        user = _ensure_user_active(user)
        update_user_last_login(user["id"])
        requested_session_id = native_oauth_exchange_session_id(body.code)
        session_already_existed = get_session(requested_session_id) is not None
        token, session, refresh_token = _create_login_session(
            user,
            request,
            app_id=app_id,
            session_id=requested_session_id,
        )
        session_was_created = (
            not session_already_existed and session["id"] == requested_session_id
        )
        payload = _auth_login_payload(user, token, session, refresh_token)
    except Exception:
        try:
            restore_native_oauth_handoff(code=body.code, handoff=handoff)
        except NativeOAuthUnavailable:
            log.warning("Failed to restore native OAuth handoff", exc_info=True)
        raise
    try:
        complete_native_oauth_exchange(
            code=body.code,
            handoff=handoff,
            payload=payload,
        )
    except NativeOAuthUnavailable as exc:
        if session_was_created and not isinstance(exc, NativeOAuthCompletionUnknown):
            try:
                delete_session(str(session["id"]))
            except Exception:
                log.error(
                    "Failed to delete incomplete native OAuth session",
                    exc_info=True,
                )
        try:
            restore_native_oauth_handoff(code=body.code, handoff=handoff)
        except NativeOAuthUnavailable:
            log.error(
                "Failed to restore native OAuth handoff after cache failure",
                exc_info=True,
            )
        raise HTTPException(
            status_code=503,
            detail="Native OAuth exchange is temporarily unavailable",
        ) from exc
    return payload


@router.post(
    "/oauth/{provider}/unlink",
    response_model=OkResponse,
    responses=_AUTH_PRIVATE_RESPONSES,
    summary="Unlink an OAuth provider from the current account",
)
def oauth_unlink(request: Request, provider: str):
    user = _require_auth(request)
    db_user = get_user_by_id(user["id"])
    if not db_user:
        raise HTTPException(status_code=404, detail="User not found")
    identity = get_user_external_identity(user["id"], provider)
    if not identity or identity.get("status") == "unlinked":
        raise HTTPException(
            status_code=400, detail=f"No {provider.title()} account linked"
        )
    if (
        not db_user.get("password_hash")
        and len(list_user_external_identities(user["id"])) <= 1
    ):
        raise HTTPException(
            status_code=400,
            detail="Set a password or link another provider before unlinking this account",
        )
    unlink_user_external_identity(user["id"], provider)
    if provider == "google" and db_user.get("google_id"):
        update_user(user["id"], google_id=None)
    return {"ok": True}


@router.post(
    "/oauth/{provider}/link",
    response_model=OAuthStartResponse,
    responses=_AUTH_PRIVATE_RESPONSES,
    summary="Start linking an OAuth provider to the current account",
)
def oauth_link(request: Request, provider: str, body: OAuthStartRequest):
    user = _require_auth(request)
    return _oauth_start_response(
        request, provider, body, mode="link", user_id=user["id"]
    )


@router.post(
    "/oauth/{provider}/native-link/start",
    response_model=OAuthStartResponse,
    responses=_AUTH_PRIVATE_RESPONSES,
    summary="Start a session-bound native OAuth account link",
)
def native_oauth_link_start(
    request: Request, provider: str, body: NativeOAuthLinkStartRequest
):
    user, session_id = _require_native_oauth_link_auth(request)
    return _oauth_start_response(
        request,
        provider,
        OAuthStartRequest(
            return_to=_NATIVE_LINK_CALLBACK_URL,
            native_code_challenge=body.native_code_challenge,
            native_state=body.native_state,
        ),
        mode="native_link",
        user_id=int(user["id"]),
        session_id=session_id,
    )


def _apply_native_oauth_link(handoff: NativeOAuthLinkHandoff) -> None:
    user = _ensure_user_active(get_user_by_id(handoff.user_id))
    if not _native_oauth_link_session_is_valid(handoff.user_id, handoff.session_id):
        raise HTTPException(status_code=401, detail="Native OAuth link session expired")

    linked_user = get_user_by_external_identity(
        handoff.provider,
        handoff.external_user_id,
    )
    if linked_user and int(linked_user["id"]) != handoff.user_id:
        raise HTTPException(
            status_code=409,
            detail=f"{handoff.provider.title()} account is already linked to another user",
        )

    current_identity = get_user_external_identity(
        handoff.user_id,
        handoff.provider,
    )
    if (
        current_identity
        and current_identity.get("status") != "unlinked"
        and current_identity.get("external_user_id") != handoff.external_user_id
    ):
        raise HTTPException(
            status_code=409,
            detail=f"A different {handoff.provider.title()} account is already linked",
        )

    if handoff.provider == "google":
        legacy_user = get_user_by_google_id(handoff.external_user_id)
        if legacy_user and int(legacy_user["id"]) != handoff.user_id:
            raise HTTPException(
                status_code=409,
                detail="Google account is already linked to another user",
            )
        if user.get("google_id") not in (None, handoff.external_user_id):
            raise HTTPException(
                status_code=409,
                detail="A different Google account is already linked",
            )

    try:
        link_oauth_user_identity(
            handoff.user_id,
            handoff.provider,
            external_user_id=handoff.external_user_id,
            external_username=handoff.external_username,
            status="linked",
            last_error=None,
            metadata=(
                {"email": handoff.external_username}
                if handoff.external_username
                else {}
            ),
            legacy_google_id=(
                handoff.external_user_id
                if handoff.provider == "google" and not user.get("google_id")
                else None
            ),
        )
    except SAIntegrityError as exc:
        _raise_oauth_identity_conflict(handoff.provider, exc)


def _discard_native_oauth_link_or_503(code: str) -> None:
    try:
        discard_native_oauth_link_handoff(code)
    except NativeOAuthLinkUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Native OAuth link is temporarily unavailable",
        ) from exc


def _restore_native_oauth_link_or_503(
    code: str, handoff: NativeOAuthLinkHandoff
) -> None:
    try:
        restore_native_oauth_link_handoff(code=code, handoff=handoff)
    except NativeOAuthLinkUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Native OAuth link is temporarily unavailable",
        ) from exc


@router.post(
    "/oauth/native-link/complete",
    response_model=OkResponse,
    responses=_AUTH_PRIVATE_RESPONSES,
    summary="Complete a session-bound native OAuth account link",
)
def native_oauth_link_complete(request: Request, body: NativeOAuthLinkCompleteRequest):
    user, session_id = _require_native_oauth_link_auth(request)
    app_id = (request.headers.get("x-crate-app") or "").strip().lower()
    if not _NATIVE_VERIFIER_RE.fullmatch(body.code_verifier):
        raise HTTPException(
            status_code=400, detail="Invalid native OAuth code verifier"
        )
    if not _NATIVE_STATE_RE.fullmatch(body.state):
        raise HTTPException(status_code=400, detail="Invalid native OAuth link state")
    try:
        status, handoff = claim_native_oauth_link_handoff(
            code=body.code,
            state=body.state,
            verifier=body.code_verifier,
            app_id=app_id,
            user_id=int(user["id"]),
            session_id=session_id,
        )
    except InvalidNativeOAuthLink as exc:
        raise HTTPException(
            status_code=401,
            detail="Native OAuth link is invalid or expired",
        ) from exc
    except NativeOAuthLinkUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="Native OAuth link is temporarily unavailable",
        ) from exc

    if status == "completed":
        return {"ok": True}
    if status == "in_progress":
        raise HTTPException(
            status_code=503,
            detail="Native OAuth link is already being completed",
        )

    try:
        _apply_native_oauth_link(handoff)
        complete_native_oauth_link_handoff(code=body.code, handoff=handoff)
    except HTTPException as exc:
        if exc.status_code == 409 or exc.status_code in {401, 403, 404}:
            _discard_native_oauth_link_or_503(body.code)
        else:
            _restore_native_oauth_link_or_503(body.code, handoff)
        raise
    except NativeOAuthLinkUnavailable as exc:
        _restore_native_oauth_link_or_503(body.code, handoff)
        raise HTTPException(
            status_code=503,
            detail="Native OAuth link is temporarily unavailable",
        ) from exc
    except Exception:
        _restore_native_oauth_link_or_503(body.code, handoff)
        raise
    return {"ok": True}


@router.post("/unlink-google")
def unlink_google(request: Request):
    return oauth_unlink(request, "google")


@router.get("/google")
def google_login(request: Request, return_to: str | None = None):
    payload = oauth_start(request, "google", OAuthStartRequest(return_to=return_to))
    return RedirectResponse(url=payload["login_url"])


@router.get("/google/callback")
def google_callback(request: Request, code: str = "", state: str = ""):
    return oauth_callback(request, "google", code=code, state=state)


@router.get("/apple")
def apple_login(request: Request, return_to: str | None = None):
    payload = oauth_start(request, "apple", OAuthStartRequest(return_to=return_to))
    return RedirectResponse(url=payload["login_url"])


@router.get("/apple/callback")
def apple_callback(request: Request, code: str = "", state: str = ""):
    return oauth_callback(request, "apple", code=code, state=state)


# ── Admin: user management ──────────────────────────────────────


@router.get(
    "/users",
    response_model=list[AdminUserSummaryResponse],
    responses=_AUTH_ADMIN_RESPONSES,
    summary="List users for administration",
)
def admin_list_users(request: Request):
    _require_users_view(request)
    return [_with_capabilities(user) for user in list_users()]


@router.get(
    "/roles",
    responses=_AUTH_ADMIN_RESPONSES,
    summary="List role presets and capabilities",
)
def admin_list_roles(request: Request):
    _require_roles_view(request)
    return {
        "capabilities": list(ALL_CAPABILITIES),
        "roles": [
            {
                "slug": role,
                "name": role.replace("_", " ").title(),
                "capabilities": sorted(get_user_capabilities({"role": role})),
                "system": True,
            }
            for role in ROLE_CAPABILITIES
        ],
    }


@admin_router.get(
    "/providers",
    response_model=AuthProvidersResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="List provider configuration for administrators",
)
def admin_get_auth_providers(request: Request):
    _require_auth_manage(request)
    return _provider_status(request)


@admin_router.get(
    "/config",
    response_model=AdminAuthConfigResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="Get admin-only authentication settings",
)
def admin_get_auth_config(request: Request):
    _require_auth_manage(request)
    return {
        "invite_only": get_setting("auth_invite_only", "false") == "true",
    }


@admin_router.put(
    "/config",
    response_model=AdminAuthConfigResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="Update admin-only authentication settings",
)
def admin_update_auth_config(request: Request, body: AuthConfigUpdateRequest):
    _require_auth_manage(request)
    set_setting("auth_invite_only", "true" if body.invite_only else "false")
    return {
        "invite_only": body.invite_only,
    }


@admin_router.put(
    "/providers/{provider}",
    response_model=AuthProviderResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="Enable or disable an authentication provider",
)
def admin_toggle_auth_provider(
    request: Request, provider: str, body: ProviderToggleRequest
):
    _require_auth_manage(request)
    if provider not in {"password", "google", "apple"}:
        raise HTTPException(status_code=404, detail="Unknown auth provider")
    set_setting(f"auth_{provider}_enabled", "true" if body.enabled else "false")
    return _provider_status(request)[provider]


@admin_router.post(
    "/invites",
    response_model=AuthInviteResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="Create an authentication invite",
)
def admin_create_auth_invite(request: Request, body: AuthInviteRequest):
    user = _require_users_create(request)
    invite = create_auth_invite(
        user.get("id"),
        email=body.email,
        expires_in_hours=body.expires_in_hours,
        max_uses=body.max_uses,
    )
    return invite


@admin_router.get(
    "/invites",
    response_model=list[AuthInviteResponse],
    responses=_AUTH_ADMIN_RESPONSES,
    summary="List authentication invites",
)
def admin_list_auth_invites(request: Request):
    _require_users_view(request)
    return list_auth_invites()


@router.post(
    "/users",
    response_model=AuthUserPublicResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="Create a user as an administrator",
)
def admin_create_user(request: Request, body: CreateUserRequest):
    admin_user = _require_users_create(request)
    roles = validate_roles(body.roles or [body.role])
    if roles != ["user"]:
        _require_roles_assign(request)
    if len(body.password) < 8:
        raise HTTPException(
            status_code=400, detail="Password must be at least 8 characters"
        )
    existing = get_user_by_email(body.email)
    if existing:
        raise HTTPException(status_code=409, detail="Email already registered")
    pw_hash = hash_password(body.password)
    user = create_user(
        email=body.email, name=body.name, password_hash=pw_hash, role=roles[0]
    )
    set_user_roles(user["id"], roles, assigned_by=admin_user.get("id"))
    user = get_user_by_id(user["id"]) or user
    log_audit(
        "create_user",
        "user",
        body.email,
        details={"role": roles[0], "roles": roles, "source": "admin"},
        user_id=admin_user.get("id"),
    )
    return _user_public(user)


@router.get(
    "/users/{user_id}",
    response_model=AdminUserDetailResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="Get a user with sessions and linked accounts",
)
def admin_get_user_detail(request: Request, user_id: int):
    _require_users_view(request)
    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    payload = _user_public(user)
    payload["status"] = _user_status(user)
    payload["status_reason"] = user.get("status_reason")
    payload["suspended_at"] = _iso_datetime(user.get("suspended_at"))
    payload["deleted_at"] = _iso_datetime(user.get("deleted_at"))
    payload["capabilities"] = sorted(get_user_capabilities(user))
    payload["username"] = user.get("username")
    payload["bio"] = user.get("bio")
    payload["has_password"] = bool(user.get("password_hash"))
    payload["created_at"] = _iso_datetime(user.get("created_at"))
    payload["last_login"] = _iso_datetime(user.get("last_login"))
    payload["connected_accounts"] = list_user_external_identities(user_id)
    payload["sessions"] = list_sessions(user_id, include_revoked=True)
    presence = get_user_presence(user_id)
    payload.update(presence)
    payload.update(
        derive_user_activity(
            last_login=payload.get("last_login"),
            last_seen_at=presence.get("last_seen_at"),
            last_played_at=presence.get("last_played_at"),
        )
    )
    return payload


@router.patch(
    "/users/{user_id}/role",
    response_model=AdminUserDetailResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="Update a user's role",
)
def admin_update_user_role(request: Request, user_id: int, body: UpdateUserRoleRequest):
    admin_user = _require_roles_assign(request)
    next_roles = validate_roles(body.roles or [body.role])
    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    previous_roles = validate_roles(user.get("roles") or [user.get("role")])
    if previous_roles == next_roles:
        return admin_get_user_detail(request, user_id)

    _ensure_role_change_is_safe(admin_user, user, next_roles)
    set_user_roles(user_id, next_roles, assigned_by=admin_user.get("id"))
    updated = get_user_by_id(user_id)
    if not updated:
        raise HTTPException(status_code=404, detail="User not found")
    _invalidate_auth_user(user_id)
    log_audit(
        "update_user_role",
        "user",
        updated["email"],
        details={
            "before": {"roles": previous_roles},
            "after": {"roles": next_roles},
            "changed_fields": ["role", "roles"],
            "source": "admin",
        },
        user_id=admin_user.get("id"),
    )
    return admin_get_user_detail(request, user_id)


@router.patch(
    "/users/{user_id}/status",
    response_model=AdminUserDetailResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="Update a user's lifecycle status",
)
def admin_update_user_status(
    request: Request, user_id: int, body: UpdateUserStatusRequest
):
    admin_user = _require_users_status_manage(request)
    next_status = body.status.strip().lower()
    if next_status not in {"active", "suspended", "deleted"}:
        raise HTTPException(status_code=422, detail="Unsupported user status")
    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    previous_status = _user_status(user)
    if previous_status == next_status:
        return admin_get_user_detail(request, user_id)

    _ensure_status_change_is_safe(admin_user, user, next_status)
    updated = update_user_status(
        user_id,
        next_status,
        reason=body.reason,
        actor_user_id=admin_user.get("id"),
    )
    if not updated:
        raise HTTPException(status_code=404, detail="User not found")
    revoked = 0
    if body.revoke_sessions and next_status != "active":
        revoked = _revoke_user_sessions(user_id, None)
    _invalidate_auth_user(user_id)
    log_audit(
        "update_user_status",
        "user",
        updated["email"],
        details={
            "before": {"status": previous_status},
            "after": {"status": next_status},
            "changed_fields": ["status"],
            "reason": body.reason,
            "revoked_sessions": revoked,
            "source": "admin",
        },
        user_id=admin_user.get("id"),
    )
    return admin_get_user_detail(request, user_id)


@router.post(
    "/users/{user_id}/set-password",
    response_model=RevokeSessionsResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="Set or reset a user's local password",
)
def admin_set_user_password(
    request: Request, user_id: int, body: AdminSetPasswordRequest
):
    admin_user = _require_users_password_manage(request)
    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if len(body.new_password) < 8:
        raise HTTPException(
            status_code=400, detail="Password must be at least 8 characters"
        )

    update_user(user_id, password_hash=hash_password(body.new_password))
    _invalidate_auth_user(user_id)

    revoked = 0
    if body.revoke_all_sessions:
        current_session_id = (
            admin_user.get("session_id") if admin_user.get("id") == user_id else None
        )
        revoked = _revoke_user_sessions(user_id, current_session_id)
    log_audit(
        "set_user_password",
        "user",
        user["email"],
        details={
            "changed_fields": ["password_hash"],
            "revoked_sessions": revoked,
            "source": "admin",
        },
        user_id=admin_user.get("id"),
    )
    return {"ok": True, "revoked": revoked}


@router.get(
    "/users/{user_id}/sessions",
    response_model=list[AuthSessionResponse],
    responses=_AUTH_ADMIN_RESPONSES,
    summary="List sessions for a user",
)
def admin_get_user_sessions(request: Request, user_id: int):
    _require_users_view(request)
    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return list_sessions(user_id, include_revoked=True)


@router.delete(
    "/users/{user_id}/sessions/{session_id}",
    response_model=OkResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="Revoke a specific user session",
)
def admin_revoke_user_session(request: Request, user_id: int, session_id: str):
    admin_user = _require_users_sessions_manage(request)
    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    sessions = {
        session["id"] for session in list_sessions(user_id, include_revoked=True)
    }
    if session_id not in sessions:
        raise HTTPException(status_code=404, detail="Session not found")
    revoke_session(session_id)
    _invalidate_auth_session(session_id)
    log_audit(
        "revoke_user_session",
        "user",
        user["email"],
        details={"session_id": session_id, "source": "admin"},
        user_id=admin_user.get("id"),
    )
    return {"ok": True}


@router.post(
    "/users/{user_id}/sessions/revoke-all",
    response_model=RevokeSessionsResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="Revoke all sessions for a user",
)
def admin_revoke_all_user_sessions(request: Request, user_id: int):
    admin_user = _require_users_sessions_manage(request)
    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    revoked = _revoke_user_sessions(user_id, None)
    log_audit(
        "revoke_all_user_sessions",
        "user",
        user["email"],
        details={"revoked_sessions": revoked, "source": "admin"},
        user_id=admin_user.get("id"),
    )
    return {"ok": True, "revoked": revoked}


@router.post(
    "/users/{user_id}/purge",
    response_model=OkResponse,
    responses=merge_responses(
        _AUTH_ADMIN_RESPONSES,
        {409: error_response("The account is not marked as deleted.")},
    ),
    summary="Erase a deleted user now instead of after the retention window",
)
def admin_purge_user(request: Request, user_id: int):
    admin_user = _require_users_delete(request)
    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if _user_status(user) != "deleted":
        raise HTTPException(status_code=409, detail="Delete the user before purging")
    create_task_dedup(
        "erase_deleted_users",
        {"user_id": user_id},
        dedup_key=f"erase_deleted_users:{user_id}",
    )
    log_audit(
        "purge_user",
        "user",
        user["email"],
        details={"source": "admin"},
        user_id=admin_user.get("id"),
    )
    return {"ok": True}


@router.delete(
    "/users/{user_id}",
    response_model=OkResponse,
    responses=_AUTH_ADMIN_RESPONSES,
    summary="Delete a user",
)
def admin_delete_user(request: Request, user_id: int):
    admin_user = _require_users_delete(request)
    user = get_user_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _ensure_status_change_is_safe(admin_user, user, "deleted")
    updated = _delete_user_account(
        admin_user, user, source="admin", reason="Deleted by administrator"
    )
    if not updated:
        raise HTTPException(status_code=404, detail="User not found")
    return {"ok": True}
