"""The crate-brain connection an admin may save or test from Admin -> Crate Brain.

The URL is operator-provided, so it is validated before Crate stores it or
asks it anything (SSRF). The exposure is bounded on purpose:

- only `settings.manage` admins can save or test a URL;
- only http(s) is accepted, and Crate only ever sends `GET <url>/v1/health`
  from a request, without redirects, proxies from the environment or the
  token (unless it is the configured URL), and never echoes the answer;
- link-local (169.254.0.0/16, fe80::/10, cloud metadata), multicast and
  unspecified IP literals and the well-known metadata host names are refused.
  Host names are not resolved here, and loopback, private and docker names
  are allowed: they are the normal place for the catalog.

Validation messages never repeat the value.
"""

from __future__ import annotations

import ipaddress
import math
from urllib.parse import urlsplit, urlunsplit

from crate.catalog_brain.client import TIMEOUT_SETTING, URL_SETTING
from crate.db.cache_settings import set_setting

MAX_URL_LENGTH = 2048
MIN_TIMEOUT_SECONDS = 1.0
MAX_TIMEOUT_SECONDS = 60.0
_METADATA_HOSTS = frozenset(
    {
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
        "instance-data.ec2.internal",
    }
)


class InvalidConnection(ValueError):
    """A URL or timeout Crate will not store or test; the message is safe to show."""


def _refuse_address(hostname: str) -> None:
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.is_link_local or address.is_multicast or address.is_unspecified:
        raise InvalidConnection(
            "This address is not allowed: link-local, multicast and unspecified "
            "addresses (such as cloud metadata) are refused"
        )


def validate_url(raw: str) -> str:
    """The normalised URL (lower-case scheme and host, no trailing slash), or
    `InvalidConnection`. An empty value is the caller's business (it clears)."""
    value = raw.strip()
    if len(value) > MAX_URL_LENGTH:
        raise InvalidConnection(f"The URL is longer than {MAX_URL_LENGTH} characters")
    if any(ord(char) <= 32 or ord(char) == 127 for char in value) or "\\" in value:
        raise InvalidConnection("The URL contains spaces or control characters")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise InvalidConnection("The URL or its port is not valid") from None
    hostname = (parts.hostname or "").rstrip(".")
    if parts.scheme.lower() not in {"http", "https"} or not hostname:
        raise InvalidConnection("Use an http or https URL with a host name")
    if "@" in parts.netloc:
        raise InvalidConnection("The URL must not contain a user name or password")
    if "?" in value or "#" in value:
        raise InvalidConnection("The URL must not contain a query or a fragment")
    if port is not None and not 1 <= port <= 65535:
        raise InvalidConnection("The URL's port is not valid")
    if hostname.lower() in _METADATA_HOSTS:
        raise InvalidConnection("Cloud metadata host names are refused")
    _refuse_address(hostname)
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", "")
    )


def validate_timeout(value: float) -> float:
    seconds = float(value)
    if not math.isfinite(seconds) or not (
        MIN_TIMEOUT_SECONDS <= seconds <= MAX_TIMEOUT_SECONDS
    ):
        raise InvalidConnection(
            f"The timeout must be between {MIN_TIMEOUT_SECONDS:g} and "
            f"{MAX_TIMEOUT_SECONDS:g} seconds"
        )
    return seconds


def masked_url(url: str | None) -> str | None:
    """A stored URL fit to show: no user name, password, query or fragment.
    None when there is none or it cannot be parsed."""
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
        hostname = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if not parts.scheme or not hostname:
        return None
    host = f"[{hostname}]" if ":" in hostname else hostname
    netloc = f"{host}:{port}" if port is not None else host
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def same_url(first: str | None, second: str | None) -> bool:
    """Whether two URLs name the same catalog once normalised."""
    if not first or not second:
        return False
    try:
        return validate_url(first) == validate_url(second)
    except InvalidConnection:
        return False


_UNCHANGED = object()


def save_connection(
    *,
    url: str | None | object = _UNCHANGED,
    timeout: float | None | object = _UNCHANGED,
) -> None:
    """Store the settings fallbacks; None clears one (an empty value is unset).

    Callers validate first and refuse a value the environment overrides."""
    if url is not _UNCHANGED:
        set_setting(URL_SETTING, str(url or ""))
    if timeout is not _UNCHANGED:
        set_setting(TIMEOUT_SETTING, "" if timeout is None else repr(float(timeout)))


__all__ = [
    "MAX_TIMEOUT_SECONDS",
    "MIN_TIMEOUT_SECONDS",
    "InvalidConnection",
    "masked_url",
    "same_url",
    "save_connection",
    "validate_timeout",
    "validate_url",
]
