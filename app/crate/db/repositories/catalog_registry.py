"""Persistence for the mirror of the catalog's featured labels and scenes.

A sync writes one catalog version at a time (`replace_version`) in a single
transaction, so a failure leaves every version as it was. The state of the last
sync lives in the `settings` row `catalog_registry.last_sync` (`record_sync`).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from sqlalchemy import text

from crate.db.tx import optional_scope

LAST_SYNC_KEY = "catalog_registry.last_sync"
SYNC_STATUSES = frozenset({"ok", "unconfigured", "unsupported", "error", "cancelled"})
# Versions kept besides the one being written: the previous catalog stays
# readable while a new one is synced, and for a short while after.
KEEP_VERSIONS = 2

_INSERT = text("""
    INSERT INTO catalog_registry_entries
        (kind, entry_key, catalog_version, state, slug, name, mark, record, evidence)
    VALUES (:kind, :entry_key, :catalog_version, :state, :slug, :name, :mark,
            CAST(:record AS jsonb), CAST(:evidence AS jsonb))
""")


def replace_version(
    catalog_version: str,
    entries: Sequence[Mapping[str, object]],
    *,
    keep_versions: int = KEEP_VERSIONS,
    session=None,
) -> dict:
    """Replace every row of `catalog_version` with `entries`, then drop the
    versions older than the `keep_versions` most recent ones. All or nothing."""
    if keep_versions < 1:
        raise ValueError("At least one version is kept")
    with optional_scope(session) as current:
        return _replace_version_impl(current, catalog_version, entries, keep_versions)


def _replace_version_impl(
    current, catalog_version: str, entries, keep_versions: int
) -> dict:
    current.execute(
        text("DELETE FROM catalog_registry_entries WHERE catalog_version = :version"),
        {"version": catalog_version},
    )
    for entry in entries:
        current.execute(
            _INSERT,
            {
                "kind": entry["kind"],
                "entry_key": entry["entry_key"],
                "catalog_version": catalog_version,
                "state": entry["state"],
                "slug": entry.get("slug"),
                "name": entry["name"],
                "mark": entry.get("mark"),
                "record": json.dumps(entry.get("record") or {}),
                "evidence": json.dumps(entry.get("evidence") or {}),
            },
        )
    pruned = current.execute(
        text("""
            DELETE FROM catalog_registry_entries
            WHERE catalog_version NOT IN (
                SELECT catalog_version FROM catalog_registry_entries
                GROUP BY catalog_version
                ORDER BY catalog_version DESC
                LIMIT :keep
            )
        """),
        {"keep": keep_versions},
    ).rowcount
    return {"inserted": len(entries), "pruned": int(pruned or 0)}


def record_sync(
    status: str,
    *,
    catalog_version: str | None,
    registry_hash: str | None,
    error_code: str | None = None,
    counts: Mapping[str, int] | None = None,
    session=None,
) -> None:
    """Store the outcome of a sync. Only `ok` moves the version the tabs read;
    the other outcomes keep the last good `catalog_version` and `registry_hash`."""
    if status not in SYNC_STATUSES:
        raise ValueError(f"Unknown sync status: {status}")
    with optional_scope(session) as current:
        _record_sync_impl(
            current, status, catalog_version, registry_hash, error_code, counts
        )


def _record_sync_impl(
    current, status, catalog_version, registry_hash, error_code, counts
) -> None:
    previous = current.execute(
        text("SELECT value FROM settings WHERE key = :key"), {"key": LAST_SYNC_KEY}
    ).scalar()
    good = _loads(previous)
    if status == "ok":
        shown_version, shown_hash = catalog_version, registry_hash
    else:
        shown_version = good.get("catalog_version")
        shown_hash = good.get("registry_hash")
    state = {
        "status": status,
        "catalog_version": shown_version,
        "registry_hash": shown_hash,
        "error_code": error_code,
        "synced_at": datetime.now(UTC).isoformat(),
        "counts": dict(counts) if counts is not None else good.get("counts"),
        # The version the last failed or skipped attempt looked at, if any.
        "attempted_version": catalog_version,
    }
    current.execute(
        text(
            "INSERT INTO settings (key, value) VALUES (:key, :value) "
            "ON CONFLICT(key) DO UPDATE SET value = EXCLUDED.value"
        ),
        {"key": LAST_SYNC_KEY, "value": json.dumps(state)},
    )


def _loads(raw: object) -> dict:
    try:
        value = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        value = None
    return value if isinstance(value, dict) else {}


__all__ = [
    "KEEP_VERSIONS",
    "LAST_SYNC_KEY",
    "SYNC_STATUSES",
    "record_sync",
    "replace_version",
]
