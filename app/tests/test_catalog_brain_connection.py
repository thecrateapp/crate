"""Validation of the crate-brain connection an admin may save or test.

No database and no network.
"""

from __future__ import annotations

import pytest

from crate.catalog_brain.connection import (
    InvalidConnection,
    masked_url,
    validate_timeout,
    validate_url,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://crate-brain:8077", "http://crate-brain:8077"),
        ("  http://crate-brain:8077/  ", "http://crate-brain:8077"),
        ("HTTPS://Brain.Example.ORG/catalog/", "https://brain.example.org/catalog"),
        ("http://127.0.0.1:8077", "http://127.0.0.1:8077"),
        ("http://localhost", "http://localhost"),
        ("http://192.168.1.20:8077", "http://192.168.1.20:8077"),
        ("http://10.0.0.5", "http://10.0.0.5"),
        ("http://[::1]:8077/", "http://[::1]:8077"),
        ("http://172.16.4.2:8077", "http://172.16.4.2:8077"),
        ("http://crate_brain:8077", "http://crate_brain:8077"),
        ("http://brain.internal.lan:8077", "http://brain.internal.lan:8077"),
        ("http://127.1:8077", "http://127.1:8077"),
    ],
)
def test_valid_urls_are_normalised(raw: str, expected: str) -> None:
    assert validate_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        # 169.254.169.254 in the forms inet_aton (and so the resolver) parses.
        "http://2852039166",
        "http://0xa9fea9fe",
        "http://0XA9FEA9FE:8077",
        "http://169.254.43518",
        "http://169.16689662",
        "http://0251.0376.0251.0376",
        "http://0xa9.0xfe.0xa9.0xfe",
        # 0.0.0.0/8 ("this network") and the unspecified address.
        "http://0",
        "http://0.0.0.1:8077",
        "http://0x0",
        "http://[::]:8077",
        # IPv4 embedded in IPv6: NAT64, 6to4 and IPv4-compatible.
        "http://[64:ff9b::a9fe:a9fe]",
        "http://[64:ff9b::169.254.169.254]:8077",
        "http://[2002:a9fe:a9fe::]",
        "http://[2002:a9fe:a9fe::1]:8077",
        "http://[::169.254.169.254]",
        # Dots httpx (IDNA) turns into "." for the host it really connects to.
        "http://169。254。169。254",
        "http://169．254．169．254:8077",
        "http://169｡254｡169｡254",
        "http://metadata。google。internal",
        "http://metadata．google．internal.",
        "http://instance-data。ec2。internal:80",
    ],
)
def test_alternate_spellings_of_refused_addresses_are_refused(raw: str) -> None:
    with pytest.raises(InvalidConnection) as caught:
        validate_url(raw)

    assert raw not in str(caught.value)


@pytest.mark.parametrize(
    "raw",
    [
        # httpx refuses these, so the workers could not build a client.
        "http://１６９.２５４.１６９.２５４",
        "http://ex­ample:8077",
        "http://crate​-brain:8077",
    ],
)
def test_urls_httpx_cannot_use_are_refused(raw: str) -> None:
    with pytest.raises(InvalidConnection) as caught:
        validate_url(raw)

    assert raw not in str(caught.value)


def test_the_stored_form_is_what_httpx_validates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from crate.catalog_brain import connection

    seen: list[str] = []
    real = connection.httpx.URL

    def spy(value: str, *args: object, **kwargs: object):
        seen.append(value)
        return real(value, *args, **kwargs)

    monkeypatch.setattr(connection.httpx, "URL", spy)

    stored = validate_url("  HTTP://Crate-Brain:8077/Catalog/  ")

    assert stored == "http://crate-brain:8077/Catalog"
    assert stored in seen


def test_every_accepted_url_builds_a_client() -> None:
    from crate.catalog_brain.client import BrainClient

    for raw in ("http://crate-brain:8077", "http://127.1", "https://[::1]:8077/x"):
        BrainClient(validate_url(raw)).close()


@pytest.mark.parametrize(
    "raw",
    [
        "crate-brain:8077",
        "ftp://crate-brain",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "http://",
        "http:///v1",
        "http://user:secret@crate-brain:8077",
        "http://user@crate-brain:8077",
        "http://crate-brain:8077/?debug=1",
        "http://crate-brain:8077/?",
        "http://crate-brain:8077/#top",
        "http://crate-brain:99999",
        "http://crate-brain:port",
        "http://crate brain",
        "http://crate-brain\n.evil",
        "http://crate-brain\\@evil",
        "http://" + "a" * 2100,
        # Link-local and cloud metadata addresses.
        "http://169.254.169.254/latest/meta-data",
        "http://169.254.1.1:8077",
        "http://[fe80::1]:8077",
        "http://[::ffff:169.254.169.254]",
        "http://metadata.google.internal",
        "http://metadata.google.internal.",
        "http://0.0.0.0:8077",
        "http://224.0.0.1",
    ],
)
def test_invalid_urls_are_refused_without_echoing_them(raw: str) -> None:
    with pytest.raises(InvalidConnection) as caught:
        validate_url(raw)

    message = str(caught.value)
    assert message
    assert "secret" not in message
    assert raw.strip() not in message


@pytest.mark.parametrize("value", [1, 1.5, 15, 60])
def test_valid_timeouts(value: float) -> None:
    assert validate_timeout(value) == float(value)


@pytest.mark.parametrize("value", [0, 0.5, 60.5, -1, float("inf"), float("nan")])
def test_invalid_timeouts(value: float) -> None:
    with pytest.raises(InvalidConnection):
        validate_timeout(value)


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        ("http://crate-brain:8077", "http://crate-brain:8077"),
        (
            "http://user:secret@crate-brain:8077/x?token=abc#f",
            "http://crate-brain:8077/x",
        ),
        ("https://[::1]:8077", "https://[::1]:8077"),
        (None, None),
        ("", None),
        ("http://x:abc", None),
    ],
)
def test_masked_url_never_shows_credentials(
    stored: str | None, shown: str | None
) -> None:
    assert masked_url(stored) == shown
