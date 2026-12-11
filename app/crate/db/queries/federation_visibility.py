"""Which federation peers are hidden from canonical listings (FED4b).

A peer whose metadata lease is revoked or expired is hidden: entities known
only through it drop out of discovery listings. Nothing is deleted, so a
renewed lease brings them straight back.
"""

from __future__ import annotations

import re
import time

from sqlalchemy import text
from sqlalchemy.orm import Session

from crate.db.tx import read_scope
from crate.federation.leases import lease_valid_sql

HIDDEN_PEERS_TTL_S = 5

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_QUALIFIED = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")
_ENTITY_TYPES = frozenset({"artist", "album", "track"})

_monotonic = time.monotonic

# (expires_at, peers); replaced as a whole tuple, so readers never see a torn value.
_cache: tuple[float, frozenset[str]] | None = None
# Bumped by every clear; a load that began under an older generation read
# the pre-transition state, so its result is returned but never memoised.
_generation = 0


def clear_hidden_peer_cache() -> None:
    """Forget the memoised set (tests, and lease transitions in this process)."""
    global _cache, _generation
    _generation += 1
    _cache = None


# A peer is hidden when its lease is invalid and it still has a live source:
# with none, the keep predicate gives the same answer whether or not the peer
# is listed, so it stays out and listings keep their unfiltered SQL. The
# existence check is an empty-range probe of idx_global_sources_live_node.
# The read plane keeps a copy (internal/catalog/global_visibility.go).
HIDDEN_PEERS_SQL = (
    "SELECT node_uid::text FROM federation_catalog_cursors c "
    f"WHERE NOT {lease_valid_sql('c')} "
    "AND EXISTS (SELECT 1 FROM global_catalog_sources live "
    "WHERE live.node_uid = c.node_uid AND live.source_kind = 'federated' "
    "AND live.source_deleted_at IS NULL AND NOT live.source_stale)"
)


def load_hidden_peer_uids(*, session: Session | None = None) -> frozenset[str]:
    """The hidden peers as of now, bypassing (and not filling) the memo."""

    def _impl(current: Session) -> frozenset[str]:
        return frozenset(current.execute(text(HIDDEN_PEERS_SQL)).scalars())

    if session is not None:
        return _impl(session)
    with read_scope() as current:
        return _impl(current)


def hidden_peer_uids(*, session: Session | None = None) -> frozenset[str]:
    """Peers with a revoked or expired lease and at least one live source.

    Memoised for ``HIDDEN_PEERS_TTL_S``. Peers without a cursor row are never
    hidden. Lease transitions clear the memo; so does a reconcile batch that
    gives a lease-invalid peer its first live source or takes its last
    (worker_handlers.global_catalog).
    """
    global _cache
    cached = _cache
    if cached is not None and _monotonic() < cached[0]:
        return cached[1]

    generation = _generation
    peers = load_hidden_peer_uids(session=session)
    if generation == _generation:
        _cache = (_monotonic() + HIDDEN_PEERS_TTL_S, peers)
    return peers


def remote_visibility_sql(
    *,
    entity_alias: str,
    uid_column: str,
    hidden: frozenset[str],
    entity_type: str | None = None,
    entity_type_column: str | None = None,
) -> str:
    """SQL predicate keeping entities that are local or have a visible peer source.

    Pass exactly one of ``entity_type`` (a literal) or ``entity_type_column``
    (``column`` or ``alias.column``, for rows of mixed types). Returns ``TRUE``
    when no peer is hidden, so listings run their original SQL; otherwise the
    caller binds ``visibility_params(hidden)``.
    """
    if (entity_type is None) == (entity_type_column is None):
        raise ValueError("pass exactly one of entity_type or entity_type_column")
    if not isinstance(entity_alias, str) or not _IDENTIFIER.fullmatch(entity_alias):
        raise ValueError(
            f"entity_alias must be a plain SQL identifier: {entity_alias!r}"
        )
    if not isinstance(uid_column, str) or not _IDENTIFIER.fullmatch(uid_column):
        raise ValueError(f"uid_column must be a plain SQL identifier: {uid_column!r}")
    if entity_type is not None:
        if entity_type not in _ENTITY_TYPES:
            raise ValueError(f"unknown entity_type: {entity_type!r}")
        type_expr = f"'{entity_type}'"
    else:
        if not isinstance(entity_type_column, str) or not _QUALIFIED.fullmatch(
            entity_type_column
        ):
            raise ValueError(
                f"entity_type_column must be a column reference: {entity_type_column!r}"
            )
        type_expr = entity_type_column
    if not hidden:
        return "TRUE"
    return (
        f"({entity_alias}.has_local OR EXISTS (SELECT 1 FROM global_catalog_sources vis "
        f"WHERE vis.entity_type = {type_expr} "
        f"AND vis.global_entity_uid = {entity_alias}.{uid_column} "
        "AND vis.source_kind = 'federated' AND vis.source_deleted_at IS NULL "
        "AND NOT vis.source_stale "
        "AND vis.node_uid <> ALL(CAST(:hidden_peer_uids AS uuid[]))))"
    )


_UID_COLUMNS = {
    "artist": "global_artist_uid",
    "album": "global_album_uid",
    "track": "global_track_uid",
}


def entity_visibility_sql(alias: str, entity_type: str, hidden: frozenset[str]) -> str:
    """Keep-predicate for one canonical row of ``entity_type`` aliased ``alias``.

    ``global_catalog_{artists,albums,tracks}`` shorthand for
    ``remote_visibility_sql``; ``TRUE`` when no peer is hidden.
    """
    if entity_type not in _UID_COLUMNS:
        raise ValueError(f"unknown entity_type: {entity_type!r}")
    return remote_visibility_sql(
        entity_alias=alias,
        uid_column=_UID_COLUMNS[entity_type],
        entity_type=entity_type,
        hidden=hidden,
    )


def hidden_source_skip_sql(*, source_alias: str, hidden: frozenset[str]) -> str:
    """``AND`` clause dropping one source row of a hidden peer (per-source filter).

    NULL-safe, so local sources (no ``node_uid``) always pass. Empty when no
    peer is hidden; otherwise the caller binds ``visibility_params(hidden)``.
    """
    if not isinstance(source_alias, str) or not _IDENTIFIER.fullmatch(source_alias):
        raise ValueError(
            f"source_alias must be a plain SQL identifier: {source_alias!r}"
        )
    if not hidden:
        return ""
    return (
        f"AND ({source_alias}.node_uid IS NULL "
        f"OR {source_alias}.node_uid <> ALL(CAST(:hidden_peer_uids AS uuid[])))"
    )


def visibility_params(hidden: frozenset[str]) -> dict:
    """Bind parameters for ``remote_visibility_sql``."""
    return {"hidden_peer_uids": sorted(hidden)} if hidden else {}


__all__ = [
    "HIDDEN_PEERS_SQL",
    "HIDDEN_PEERS_TTL_S",
    "clear_hidden_peer_cache",
    "entity_visibility_sql",
    "hidden_peer_uids",
    "load_hidden_peer_uids",
    "hidden_source_skip_sql",
    "remote_visibility_sql",
    "visibility_params",
]
