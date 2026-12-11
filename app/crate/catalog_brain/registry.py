"""What crate-brain's registry routes accept, checked before a request is built.

A slug goes into a URL path, so it is validated here and never trusted: a value
such as `../health` must not reach the transport.
"""

from __future__ import annotations

import re

SLUG_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
CONFIDENCES = ("low", "medium", "high")
LABEL_ROLES = ("original", "reissue", "undated")
# The longest slug the catalog serves, a generous bound for a path segment.
MAX_SLUG_LENGTH = 120


def check_slug(slug: str) -> str:
    """The slug itself, or `ValueError` for anything that is not a slug."""
    if (
        not isinstance(slug, str)
        or len(slug) > MAX_SLUG_LENGTH
        or SLUG_PATTERN.fullmatch(slug) is None
    ):
        raise ValueError("Not a valid slug")
    return slug


def check_confidence(value: str) -> str:
    if value not in CONFIDENCES:
        raise ValueError("Not a valid confidence")
    return value


def check_role(value: str) -> str:
    if value not in LABEL_ROLES:
        raise ValueError("Not a valid role")
    return value


__all__ = [
    "CONFIDENCES",
    "LABEL_ROLES",
    "MAX_SLUG_LENGTH",
    "SLUG_PATTERN",
    "check_confidence",
    "check_role",
    "check_slug",
]
