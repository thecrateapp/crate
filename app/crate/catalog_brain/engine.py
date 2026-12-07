"""Turn catalog answers into batches of catalog facet changes.

`plan_changes` is pure: from what is stored for an artist and what the catalog
says now, it plans the `add`, `update` and `remove` changes of its catalog rows.
`run_sweep` asks the catalog for a list of artists in blocks, records each
artist's lookup state and writes one batch with every planned change, applied
on the spot (`auto`) or left for review (`review`).

Only catalog rows are ever planned: values a person approved
(`library_artist_facets`) are read to make room and avoid duplicates, never
written. Whether a row is shown (`active`) is decided by `apply_batch` from the
policy, not here. Run it from a maintenance task, never an HTTP handler.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from crate.catalog_brain.client import (
    MAX_BATCH_ITEMS,
    ArtistResult,
    BatchResult,
    BrainClient,
    BrainError,
)
from crate.catalog_brain.mapping import artist_facets
from crate.catalog_brain.policy import MODES, allowed, load_policy
from crate.db.queries.catalog_facets import (
    canonical_values,
    catalog_rows,
    curated_values,
    rejected_values,
)
from crate.db.repositories.catalog_facets import (
    apply_batch,
    create_batch,
    record_changes,
    set_state,
    supersede_previewed,
)

# At most this many facets per artist, approved values included.
MAX_FACETS_PER_ARTIST = 12
# The service refuses a whole batch (422) when one item exceeds these.
MAX_ID_LENGTH = 200
MAX_NAME_LENGTH = 2000
BATCH_KINDS: tuple[str, ...] = ("sweep", "refresh", "enrichment")
# Which values fill the room an artist has left: by dimension, then confidence.
DIMENSION_PREFERENCE: tuple[str, ...] = ("origin", "scene", "label", "era")
CONFIDENCE_PREFERENCE: tuple[str, ...] = ("high", "medium", "low")

# What a change's `after` carries and what makes a stored row differ.
_VALUE_KEYS = ("name", "confidence", "sources", "role", "label_mbid")
# What a change's `before` keeps of the stored row, so an undo can restore it.
_BEFORE_KEYS = (*_VALUE_KEYS, "active", "batch_id", "catalog_version", "updated_at")
_ACTIONS = ("add", "update", "remove")
_TRANSIENT_CODES = frozenset({"timeout", "connection"})


def _value(facet: Mapping[str, Any]) -> dict[str, Any]:
    value = {key: facet.get(key) for key in _VALUE_KEYS}
    value["sources"] = list(facet.get("sources") or [])
    return value


def _preference(facet: Mapping[str, Any]) -> tuple[int, int, str, str]:
    return (
        DIMENSION_PREFERENCE.index(facet["dimension"]),
        CONFIDENCE_PREFERENCE.index(facet["confidence"]),
        facet["name"],
        facet["slug"],
    )


def _change(
    artist_id: int,
    key: tuple[str, str],
    action: str,
    *,
    before: Mapping[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "artist_id": artist_id,
        "dimension": key[0],
        "slug": key[1],
        "action": action,
        "before": {k: before.get(k) for k in _BEFORE_KEYS} if before else None,
        "after": after,
    }


def plan_changes(
    artist_id: int,
    current: Sequence[dict[str, Any]],
    result: ArtistResult,
    *,
    curated: set[tuple[str, str]],
    rejected: set[tuple[str, str]],
    room: int,
    aliases: Mapping[tuple[str, str], tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """The changes that bring an artist's catalog rows to what the catalog says.

    `current` holds the artist's stored catalog rows (active or not); `curated`
    and `rejected` the `(dimension, slug)` pairs a person approved or rejected;
    `room` how many catalog values the artist may hold. `aliases` maps a
    spelling Crate merged into another (`(dimension, slug)`) to the canonical
    `(slug, name)`: the catalog's values are written under the canonical
    spelling, and `curated` and `rejected` are compared by it, so a value a
    person rejected under either spelling stays out. Nothing changes when the
    catalog did not find the artist, found it under another name, or answered
    without facet data (unknown facets are not "no facets"). Otherwise
    the values that are neither curated nor rejected are kept by preference
    (dimension, then confidence, then name) up to `room`, and every stored row
    outside them is removed. One change per `(dimension, slug)`, in that order.
    """
    if not result.found or result.name_match is False or not result.has_facet_data:
        return []
    aliases = aliases or {}

    def canonical(key: tuple[str, str]) -> tuple[str, str]:
        found = aliases.get(key)
        return key if found is None else (key[0], found[0])

    excluded = {canonical(key) for key in curated | rejected}
    candidates: dict[tuple[str, str], dict[str, Any]] = {}
    for facet in artist_facets(result.facet_values):
        alias = aliases.get((facet["dimension"], facet["slug"]))
        if alias is not None:
            facet = {**facet, "slug": alias[0], "name": alias[1]}
        key = (facet["dimension"], facet["slug"])
        if key in excluded:
            continue
        seen = candidates.get(key)
        if seen is None or CONFIDENCE_PREFERENCE.index(
            facet["confidence"]
        ) < CONFIDENCE_PREFERENCE.index(seen["confidence"]):
            candidates[key] = facet
    preferred = sorted(candidates.values(), key=_preference)[: max(room, 0)]
    kept = {(facet["dimension"], facet["slug"]): _value(facet) for facet in preferred}
    stored = {(str(row["dimension"]), str(row["slug"])): row for row in current}

    changes: list[dict[str, Any]] = []
    for key in sorted(kept.keys() | stored.keys()):
        after = kept.get(key)
        row = stored.get(key)
        if row is None:
            changes.append(_change(artist_id, key, "add", after=after))
        elif after is None:
            changes.append(_change(artist_id, key, "remove", before=row))
        elif after != _value(row):
            changes.append(_change(artist_id, key, "update", before=row, after=after))
    return changes


def _is_transient(error: BrainError) -> bool:
    if error.code in _TRANSIENT_CODES:
        return True
    return (
        error.code == "http_status"
        and error.status is not None
        and (error.status == 429 or error.status >= 500)
    )


def _lookup(client: BrainClient, block: Sequence[dict[str, Any]]) -> BatchResult:
    """The catalog's answer for a block, one result per artist in its order."""
    answer = client.artists_batch(
        [(str(artist["mbid"]), str(artist["name"])) for artist in block]
    )
    if not answer.catalog_version or len(answer.results) != len(block):
        raise BrainError("bad_response", "The catalog sent an unexpected answer")
    return answer


def _blocks(artists: Sequence[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """`artists` in blocks of `MAX_BATCH_ITEMS`, in order, never one MBID twice
    in a block: the client keeps one answer per MBID, so artists sharing one
    would all get the answer (and name match) of the last. A repeat goes to the
    first later block that has room and lacks it."""
    blocks: list[list[dict[str, Any]]] = []
    mbids: list[set[str]] = []
    first_open = 0
    for artist in artists:
        mbid = str(artist["mbid"])
        index = first_open
        while index < len(blocks) and (
            len(blocks[index]) >= MAX_BATCH_ITEMS or mbid in mbids[index]
        ):
            index += 1
        if index == len(blocks):
            blocks.append([])
            mbids.append(set())
        blocks[index].append(artist)
        mbids[index].add(mbid)
        while first_open < len(blocks) and len(blocks[first_open]) >= MAX_BATCH_ITEMS:
            first_open += 1
    return blocks


# The error code of an artist found in an answer without facet data.
NO_FACET_DATA = "no_facet_data"


def _lookup_state(result: ArtistResult) -> str:
    if not result.found:
        return "not_found"
    if result.name_match is False:
        return "mismatch"
    return "found" if result.has_facet_data else "error"


def run_sweep(
    artists: Sequence[dict[str, Any]],
    client: BrainClient,
    *,
    kind: str,
    mode: str,
    should_stop: Callable[[], bool] | None = None,
    supersede: bool = True,
) -> dict[str, Any]:
    """Ask the catalog about `artists` (`id`, `name`, `mbid`) and batch the changes.

    An artist listed twice is taken once (the first time). Artists without an
    MBID, or whose MBID or name the service would refuse, are never asked about
    and get no state row. The rest go in blocks of `MAX_BATCH_ITEMS` (never one
    MBID twice in a block), and each artist's lookup state is recorded. A block
    that fails leaves its artists `pending` (a transient failure) or `error`, and
    changes nothing for them. An artist found under its name in an answer
    without facet data is `error` (`no_facet_data`) and changes nothing either:
    a catalog published without its facet tables must not empty the library. `should_stop` is checked before each block; once it
    says so, no further block is asked for. One batch of `kind` holds every
    change planned until then; it is applied in `auto` mode and stays
    `previewed` in `review` mode. No batch is created when nothing changes.
    Either way the artists planned here (found under their name, with facet
    data) leave the older previewed batches (`supersede_previewed`): their new
    plan replaces the old one, and an older preview left empty is closed.
    `supersede=False` skips that, for a sweep against a catalog older than the
    last one swept: its preview is quarantined and must not close the newer
    catalog's.

    The batch carries the version of the last block answered. Should the catalog
    change version during the sweep, `catalog_versions` lists every version seen
    so the caller can tell.

    Returns `batch_id` and `batch_status` (None without a batch),
    `catalog_version`, `catalog_versions`, `stopped`, `changes` (count per
    action) and these artist counts: `processed` (sent to the catalog),
    `skipped` (never sent: no MBID or over the service's limits), `no_mbid` (the
    part of `skipped` without an MBID), and `found`, `mismatch`, `not_found`,
    `pending`, `error` (the lookup states of the processed ones).
    """
    if kind not in BATCH_KINDS:
        raise ValueError(f"Invalid catalog batch kind: {kind!r}")
    if mode not in MODES:
        raise ValueError(f"Invalid catalog batch mode: {mode!r}")

    counts: dict[str, int] = dict.fromkeys(
        (
            "processed",
            "skipped",
            "no_mbid",
            "found",
            "mismatch",
            "not_found",
            "pending",
            "error",
            "no_facet_data",
        ),
        0,
    )
    unique: dict[int, dict[str, Any]] = {}
    for artist in artists:
        unique.setdefault(int(artist["id"]), artist)
    eligible: list[dict[str, Any]] = []
    for artist in unique.values():
        mbid = artist.get("mbid")
        name = artist.get("name")
        if not mbid:
            counts["skipped"] += 1
            counts["no_mbid"] += 1
        elif (
            not isinstance(name, str)
            or not name.strip()
            or len(str(mbid)) > MAX_ID_LENGTH
            or len(name) > MAX_NAME_LENGTH
        ):
            counts["skipped"] += 1
        else:
            eligible.append(artist)

    changes: list[dict[str, Any]] = []
    # The artists whose answer was planned, with or without changes.
    planned: list[int] = []
    versions: list[str] = []
    stopped = False
    for block in _blocks(eligible):
        if should_stop is not None and should_stop():
            stopped = True
            break
        counts["processed"] += len(block)
        try:
            answer = _lookup(client, block)
        except BrainError as error:
            state = "pending" if _is_transient(error) else "error"
            for artist in block:
                set_state(
                    int(artist["id"]),
                    state,
                    catalog_version=None,
                    name_match=None,
                    error_code=error.code,
                )
            counts[state] += len(block)
            continue

        version = answer.catalog_version
        if version not in versions:
            versions.append(version)
        ids = [int(artist["id"]) for artist in block]
        stored = catalog_rows(ids)
        curated = curated_values(ids)
        rejected = rejected_values(ids)
        aliases = canonical_values(
            sorted(
                {
                    (facet["dimension"], facet["slug"])
                    for result in answer.results
                    for facet in artist_facets(result.facet_values)
                }
                | {pair for pairs in curated.values() for pair in pairs}
                | {pair for pairs in rejected.values() for pair in pairs}
            )
        )
        # The client returns the results in the order of the block.
        for artist, result in zip(block, answer.results, strict=True):
            artist_id = int(artist["id"])
            state = _lookup_state(result)
            no_data = state == "error"
            set_state(
                artist_id,
                state,
                catalog_version=version,
                name_match=result.name_match,
                error_code=NO_FACET_DATA if no_data else None,
            )
            counts[state] += 1
            counts["no_facet_data"] += no_data
            if state == "found":
                planned.append(artist_id)
            approved = curated.get(artist_id, set())
            changes.extend(
                plan_changes(
                    artist_id,
                    stored.get(artist_id, []),
                    result,
                    curated=approved,
                    rejected=rejected.get(artist_id, set()),
                    room=max(0, MAX_FACETS_PER_ARTIST - len(approved)),
                    aliases=aliases,
                )
            )

    catalog_version = versions[-1] if versions else None
    batch_id: int | None = None
    batch_status: str | None = None
    if changes and catalog_version:
        batch_id = create_batch(kind, mode, catalog_version)
        record_changes(batch_id, changes, supersede=planned if supersede else None)
        batch_status = "previewed"
        if mode == "auto":
            apply_batch(batch_id, active_by_dimension=allowed(load_policy()))
            batch_status = "applied"
    elif planned and supersede:
        supersede_previewed(planned)

    by_action = dict.fromkeys(_ACTIONS, 0)
    for change in changes:
        by_action[change["action"]] += 1
    return {
        "batch_id": batch_id,
        "batch_status": batch_status,
        "catalog_version": catalog_version,
        "catalog_versions": versions,
        "stopped": stopped,
        **counts,
        "changes": by_action,
    }


__all__ = [
    "BATCH_KINDS",
    "MAX_FACETS_PER_ARTIST",
    "NO_FACET_DATA",
    "plan_changes",
    "run_sweep",
]
