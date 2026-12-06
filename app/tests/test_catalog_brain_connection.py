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
    ],
)
def test_valid_urls_are_normalised(raw: str, expected: str) -> None:
    assert validate_url(raw) == expected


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
