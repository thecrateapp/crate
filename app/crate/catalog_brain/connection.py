"""The crate-brain connection an admin may save or test from Admin -> Crate Brain.

The URL is operator-provided, so it is validated before Crate stores it or
asks it anything (SSRF). The exposure is bounded on purpose:

- only `settings.manage` admins can save or test a URL;
- only http(s) is accepted, and Crate only ever sends `GET <url>/v1/health`
  from a request, without redirects, proxies from the environment or the
  token (unless it is the configured URL), and never echoes the answer;
- link-local (169.254.0.0/16, fe80::/10, cloud metadata), multicast,
  unspecified and 0.0.0.0/8 IP literals and the well-known metadata host names
  are refused. Literals are read the way the resolver reads them (the
  inet_aton forms such as `2852039166` or `0xa9fea9fe`), and an IPv4 address
  carried in IPv6 (mapped, NAT64, 6to4, compatible) is checked as IPv4;
- a URL httpx cannot build a client from is refused, so workers never get one;
- the checks run on the host as urlsplit reads it and on the host httpx will
  really connect to (its IDNA form turns "169。254。169。254" into
  169.254.169.254), always on the normalised value that is stored.

Host names are not resolved here, so a name that resolves to a refused
address is not caught; loopback, private and docker names are allowed: they
are the normal place for the catalog.

Validation messages never repeat the value.
"""

from __future__ import annotations

import ipaddress
import math
import socket
from typing import cast
from urllib.parse import urlsplit, urlunsplit

import httpx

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


_THIS_NETWORK = ipaddress.ip_network("0.0.0.0/8")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")


def _host_address(
    hostname: str,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The IP address a host literal names, by parsing alone (no lookup).

    Besides dotted quads and IPv6, the resolver also takes the inet_aton forms
    (`2852039166`, `0xa9fea9fe`, `169.254.43518`, octal parts), so those are
    parsed the same way."""
    try:
        return ipaddress.ip_address(hostname)
    except ValueError:
        pass
    try:
        return ipaddress.IPv4Address(socket.inet_aton(hostname))
    except (OSError, ValueError):
        return None


def _embedded_ipv4(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """The IPv4 address an IPv6 one carries (mapped, NAT64, 6to4, compatible)."""
    if not isinstance(address, ipaddress.IPv6Address):
        return address
    if address.ipv4_mapped:
        return address.ipv4_mapped
    if address.sixtofour:
        return address.sixtofour
    if address in _NAT64 or (address in _IPV4_COMPATIBLE and int(address) > 1):
        return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return address


def _refuse_address(hostname: str) -> None:
    address = _host_address(hostname)
    if address is None:
        return
    address = _embedded_ipv4(address)
    if (
        address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address in _THIS_NETWORK
    ):
        raise InvalidConnection(
            "This address is not allowed: link-local, multicast and unspecified "
            "addresses (such as cloud metadata) are refused"
        )


def _refuse_host(host: str) -> None:
    """Refuse a metadata host name or a refused address literal."""
    name = host.rstrip(".").lower()
    if not name:
        return
    if name in _METADATA_HOSTS:
        raise InvalidConnection("Cloud metadata host names are refused")
    _refuse_address(name)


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
    _refuse_host(hostname)
    stored = urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", "")
    )
    try:
        # The stored form is what the workers build their client from: a URL
        # httpx refuses (bad IDNA, octal parts, invisible characters) would
        # break them.
        client_url = httpx.URL(stored)
    except (httpx.InvalidURL, ValueError):
        raise InvalidConnection("The URL's host name is not valid") from None
    # httpx connects to its own normalisation of the host (IDNA maps "。",
    # "．" and "｡" to "."), so that host is checked too, not only urlsplit's.
    for host in (
        urlsplit(stored).hostname or "",
        client_url.host,
        client_url.raw_host.decode("ascii", "replace"),
    ):
        _refuse_host(host)
    return stored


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
        set_setting(
            TIMEOUT_SETTING,
            "" if timeout is None else repr(float(cast(float, timeout))),
        )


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
