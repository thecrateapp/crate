"""Detect a missing branch of a library pooled from several volumes.

A library root can be a union (for example mergerfs) of several physical volumes.
When one of them drops, its folders vanish from the tree while the rest stays,
and every "this path is gone, drop its index row" rule would delete the rows of
everything stored there. ``CRATE_LIBRARY_VOLUMES`` names the volumes; each one
holds a marker file ``<library root>/.crate-volume-<name>`` that exists only on
that volume. The union shows every marker, so a missing marker means its volume
is missing, and the automatic deletion paths skip their deletions until it is back.

Unset or empty, the guard is off. An invalid name, an unreadable library root or a
marker that errors on ``stat`` (a hung or failing mount surfacing ``EIO``) counts
as missing: the guard fails closed.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

log = logging.getLogger(__name__)

LIBRARY_VOLUMES_ENV = "CRATE_LIBRARY_VOLUMES"
VOLUME_MARKER_PREFIX = ".crate-volume-"
VOLUME_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")

_reported_invalid_names: set[str] = set()


class LibraryVolumesUnavailable(RuntimeError):
    """One or more configured library volumes are missing."""

    def __init__(self, missing: list[str]):
        self.missing = list(missing)
        super().__init__(
            "Library volumes unavailable: " + ", ".join(self.missing)
            if self.missing
            else "Library volumes unavailable"
        )


def configured_library_volumes() -> list[str]:
    """The volume names in ``CRATE_LIBRARY_VOLUMES``, in order, without duplicates."""
    raw = os.environ.get(LIBRARY_VOLUMES_ENV, "")
    names: list[str] = []
    for entry in raw.split(","):
        name = entry.strip()
        if name and name not in names:
            names.append(name)
    return names


def volume_marker_path(library_root: str | Path, name: str) -> Path:
    return Path(library_root) / f"{VOLUME_MARKER_PREFIX}{name}"


def _default_library_root() -> Path:
    from crate.config import load_config

    return Path(load_config()["library_path"])


def _marker_present(library_root: Path, name: str) -> bool:
    marker = volume_marker_path(library_root, name)
    try:
        os.stat(marker)
    except FileNotFoundError:
        return False
    except OSError as error:
        log.warning(
            "Library volume marker %s is unreadable (%s); treating volume %s as missing",
            marker,
            error,
            name,
        )
        return False
    return True


def missing_library_volumes(library_root: str | Path | None = None) -> list[str]:
    """Configured volumes whose marker is absent or unreadable; ``[]`` when off."""
    names = configured_library_volumes()
    if not names:
        return []

    invalid = [name for name in names if not VOLUME_NAME_PATTERN.match(name)]
    for name in invalid:
        if name not in _reported_invalid_names:
            _reported_invalid_names.add(name)
            log.error(
                "%s holds an invalid volume name %r (expected %s); treating it as "
                "missing, so no index rows are deleted for absent paths until it is fixed",
                LIBRARY_VOLUMES_ENV,
                name,
                VOLUME_NAME_PATTERN.pattern,
            )

    if library_root is None:
        try:
            library_root = _default_library_root()
        except Exception:
            log.warning(
                "Cannot read the library path to check %s; treating every volume as missing",
                LIBRARY_VOLUMES_ENV,
                exc_info=True,
            )
            return names
    root = Path(library_root)

    return [
        name for name in names if name in invalid or not _marker_present(root, name)
    ]


def require_library_volumes(library_root: str | Path | None = None) -> None:
    """Raise ``LibraryVolumesUnavailable`` when a configured volume is missing."""
    missing = missing_library_volumes(library_root)
    if missing:
        raise LibraryVolumesUnavailable(missing)


class LibraryVolumeGuard:
    """Per-run check before deleting index rows because their paths are absent.

    Call ``missing()`` right before each deletion batch and skip the batch when it
    returns names, adding the kept rows to ``skipped``. It warns once per run and
    missing set; ``reset()`` starts a new run.
    """

    def __init__(self, library_root: str | Path):
        self.library_root = Path(library_root)
        self.reset()

    def reset(self) -> None:
        self.skipped = 0
        self.missing_volumes: list[str] = []
        self._reported: tuple[str, ...] | None = None

    def missing(self) -> list[str]:
        missing = missing_library_volumes(self.library_root)
        if not missing:
            # Back again: a later outage of a long-lived instance warns anew.
            self._reported = None
        else:
            self.missing_volumes = missing
            if tuple(missing) != self._reported:
                self._reported = tuple(missing)
                log.warning(
                    "Skipping deletion of index rows for absent library paths because "
                    "library volumes are missing: %s",
                    ", ".join(missing),
                )
        return missing


__all__ = [
    "LIBRARY_VOLUMES_ENV",
    "VOLUME_MARKER_PREFIX",
    "VOLUME_NAME_PATTERN",
    "LibraryVolumeGuard",
    "LibraryVolumesUnavailable",
    "configured_library_volumes",
    "missing_library_volumes",
    "require_library_volumes",
    "volume_marker_path",
]
