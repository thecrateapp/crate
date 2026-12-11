---
title: Federation snapshot bootstrap
summary: How a peer replicates a whole catalog from block files instead of paging the manifest, and the measured bootstrap time.
section: federation
audience: [developer, operator]
status: canonical
order: 285
verified: 2026-11-28
sources:
  [
    app/crate/federation/snapshot_builder.py,
    app/crate/federation/snapshot_format.py,
    app/crate/federation/snapshot_import.py,
    app/crate/db/jobs/federation_snapshot_import.py,
    app/crate/db/queries/federation_source_index.py,
    app/tests/test_federation_snapshot_capacity.py,
  ]
---

# Federation snapshot bootstrap

A new or repaired replica used to page through the owner's manifest. For a
production library (about 1,050 artists, 11,000 albums and 140,000 tracks) that
is thousands of signed requests. The snapshot bootstrap replaces them with a
few dozen compressed block files that the owner prepared in advance. The
manifest bootstrap stays as the fallback, unchanged.

The contract is `crate.federation.snapshot/1`, `schema_version` 1, advertised as
the `catalog.snapshot` capability and authorised with the same `catalog.sync`
grant as the manifest (plus `catalog.metadata.genres` for genres). Unknown
manifest fields are ignored. A newer `schema_version` falls back to the manifest
bootstrap.

## Owner side

The maintenance worker task `federation_build_catalog_snapshots` writes one
generation per permission scope under `cache_root()/federation-snapshots`. A
request never builds a snapshot and the API container mounts `/cache` read-only.
A scope is live when an approved, enabled peer holds a `catalog.sync` grant for
it. The peer's replication mode plays no part: it says how this node replicates
that peer, not what this node serves it.

- One reader runs in a single repeatable-read transaction, so the blocks equal
  the catalogue at the watermark `S` (the published change-feed sequence at the
  start). A row committed later has a sequence above `S`, and the delta feed
  brings it.
- A block holds at most 5,000 items as UTF-8 NDJSON, one manifest item per
  line, in keyset order (`album`, `artist`, `track`, then `entity_uid`),
  gzipped with `mtime=0`. `sha256` is the hex digest of the compressed bytes. A
  receiver rejects a block over 64 MiB.
- A scope gets a new generation when it has none, when its `S` is below the
  change-retention floor, or when it is older than 24 h and the high-water mark
  has moved. The newest two generations per scope are kept, and scopes no
  longer used by any peer are removed with their files.
- One refresh runs at a time. The API queues it with the scheduler's dedup key,
  and the run holds a PostgreSQL advisory lock; a run that cannot take it
  returns `{"skipped": "locked"}` without building, retiring or sweeping.
- A ready generation whose directory or any block file is missing is rebuilt.
- A scope whose build fails is reported under `failed` and skipped. The other
  scopes still build, and retirement, scope removal and the orphan sweep still
  run. The failed scope keeps serving its last ready generation.

## Routes

Both routes are signed node requests.

`GET /api/federation/v1/catalog/snapshot` returns the manifest for the caller's
scope: `generation_uid`, `scope_digest`, `watermark`, `total_items`,
`block_items`, `delta_cursor` (a delta cursor at `S`) and the `blocks` list
(`index`, `items`, `bytes`, `sha256`, `token`). It sets `ETag` to the generation
and answers 304 to a matching `If-None-Match`.

`GET /api/federation/v1/catalog/snapshot/{generation_uid}/blocks/{index}?token=`
streams one block file.

| Status | Code                     | Meaning                                                                                                                 |
| ------ | ------------------------ | ----------------------------------------------------------------------------------------------------------------------- |
| 404    | `snapshot_pending`       | No generation is ready, or the ready one is behind the change-retention floor. The request queues a deduplicated build. |
| 403    | `invalid_snapshot_token` | Token expired, forged, for another peer or another generation.                                                          |
| 410    | `snapshot_scope_changed` | The peer's grant changed since the manifest.                                                                            |
| 410    | `snapshot_retired`       | The generation was pruned or rebuilt.                                                                                   |

### Tokens

Download tokens are stateless: an HMAC (the catalog cursor secret) over
`peer_uid`, `scope_digest`, `generation_uid` and `expires_at`, with a TTL of one
hour. A token alone is not enough: the block request must also carry the peer's
signature. A token whose scope digest no longer matches the peer's current scope
gets 410 `snapshot_scope_changed`.

## Receiver side

`federation_sync_catalog` tries the snapshot first on every bootstrap (no delta
cursor, `force_full`, or an expired delta cursor). While the owner answers
`snapshot_pending` it polls every 10 s for up to 300 s per peer, then falls back
to the manifest bootstrap in the same run. One run shares a 300 s pending budget
(`SNAPSHOT_PENDING_RUN_BUDGET_S`) across all its peers: once it is spent, a peer
whose owner answers `snapshot_pending` falls back to the manifest at once.

1. **Begin.** `begin_snapshot_import` records the generation in
   `federation_snapshot_imports` (`importing`, `next_block`).
2. **Blocks.** Each block is downloaded, its size and digest checked, decoded
   (any malformed line rejects the whole block), loaded into a staging table
   and upserted into `federation_catalog_items`. A block is one transaction that
   also advances `next_block`. A corrupt block is downloaded twice before the
   import is failed.
3. **Publish.** `publish_snapshot_import` verifies every block was applied,
   tombstones the rows of that peer the generation did not contain, sets the
   cursor to `S` and marks the import `published`, in one transaction. Publish
   is an authorised exchange, so it starts the peer's 24 h metadata lease (see
   [Federation protocol](federation-protocol.md#metadata-leases-and-revocation-fed4)).
   A `401` from the snapshot route revokes the lease instead of falling back.
4. **Catch up.** The sync continues from `delta_cursor` with the ordinary delta
   feed, so everything after `S` arrives as deltas.

### The fence and resume

Every write to `federation_catalog_items`, `federation_snapshot_imports` and the
cursor calls `fence_catalog_sync_write` first, in the same transaction, so a
stale sync task (for example after a restart that started a second one) cannot
apply a block or publish. Checkpoints only move forward.

A restarted import resumes at `next_block`; a replayed block is a no-op. Rows
are only upserted until publish, and every row a block writes is newer than the
one it replaces, so the previous generation stays readable and searchable while
a new one imports. A failed or abandoned import deletes nothing; only publish
tombstones.

### Publish and the cursor (R9)

Publish and every block refuse to run behind the cursor: once the peer's
`last_applied_cursor` has passed the generation's `S` (through deltas or a
manifest bootstrap), the import raises `SnapshotSuperseded`. A block write
behind the cursor could resurrect a row the deltas already deleted, and publish
would move the cursor backwards.

### Scope change and retirement

On 410 `snapshot_scope_changed` or `snapshot_retired` during a block download,
the import is marked failed, the receiver fetches a new manifest and restarts
once. A second `snapshot_scope_changed` in the same run ends the run as `failed`
with the cursor untouched. A second `snapshot_retired` falls back to the
manifest bootstrap in the same run. The two scopes are never mixed.

## Fallbacks to the manifest bootstrap

The sync uses the manifest bootstrap, in the same run, when:

- the owner has no snapshot support: 404 without `snapshot_pending`, 403 or 405,
  or a newer `schema_version` (`unsupported`);
- the owner still answers `snapshot_pending` after the 300 s poll window or once
  the run's shared pending budget is spent;
- the snapshot manifest answers 5xx or the connection fails, because an owner
  with a broken snapshot endpoint can still serve the manifest;
- the import was `superseded` (the cursor already passed `S`);
- the generation was retired again after one restart with a new manifest;
- a block was rejected after its retry, the layout of a generation changed
  between manifests, or the import came out incomplete (the import is marked
  failed first, so it is not retried forever);
- the catch-up from `delta_cursor` right after publish answers 410, because the
  owner pruned changes past `S`. This runs the manifest bootstrap once and never
  another snapshot;
- `force_full` is requested and the generation is already `published`
  (`already_published`): a repair must re-verify every row, which the published
  generation would not. The `federation_sync_catalog` parameter `force_manifest`
  skips the snapshot attempt altogether.

## Replication opt-in

`policy_json.replication` is `"full"` (the default when absent, so existing
pairings keep their replica) or `"on_demand"`. An administrator changes it with
`PATCH /api/admin/federation/nodes/{node_uid}/replication` and a body of
`{"mode": "full" | "on_demand"}`. The response carries `mode`, `previous_mode`
and the `task_id` of the sync queued when the mode becomes `full` for an
approved, enabled peer. The change is audited as `peer.replication_updated`.

An `on_demand` peer is not synced and not served from the source index. Its
rows also leave the global catalogue: the remote-source queries skip it, so the
next reconciliation tombstones its projected sources instead of showing frozen
rows in browse, home and global search. Its `federation_catalog_items` rows are
kept, so switching back to `full` resumes from deltas when the stored cursor is
still valid, and the next reconciliation projects them again. There is no Admin
UI for it.

## Search from the replica

`search_source_index` runs one query over `node_uid = ANY(:uids)` against the
full-text index of `federation_catalog_items`. `replica_ready_node_uids` selects
the peers that can answer: servable (approved, not disabled), not `on_demand`,
and with a completed sync or a published snapshot import. Rows that are deleted
or past their lease are never returned, so a revoked, disabled or `on_demand`
peer disappears from search at once.

Hits are `remote` results tagged `"via": "replica"` (an additive field), and the
answering peers appear in the coverage as answered, so Listen needs no change. A
peer whose replica is stale still gets the live fan-out. The query text is never
logged.

The canonical projection (`global_catalog_*`) stays asynchronous and is outside
the bootstrap time below: the replica is searchable as soon as publish commits.

## Measured results

`app/tests/test_federation_snapshot_capacity.py` runs the owner and the importing
peer in one disposable PostgreSQL. It seeds the owner's library, builds a
snapshot, imports every block as an approved peer, publishes, and then runs 20
sampled track-title searches against the source index; all 20 must hit. The
always-on `test_snapshot_bootstrap_end_to_end_small` does this with 2,000 items.
The opt-in capacity run:

```bash
cd app && CRATE_FEDERATION_SNAPSHOT_CAPACITY=1 \
  CRATE_FEDERATION_BOOTSTRAP_REPORT=/tmp/fed3-capacity.json \
  ../.venv/bin/python -m pytest tests/test_federation_snapshot_capacity.py -q -s
```

`CRATE_FEDERATION_SNAPSHOT_BUDGET_S` makes the run assert `total_s` against a
budget. Transfer is modelled, not measured, for the reference profile of
100 Mbit/s with a 30 ms round trip per block:
`total_bytes * 8 / 100e6 + blocks * 0.030`.

Profile: 1,050 artists, 11,000 albums and 140,000 tracks (152,050 items) from
`tests/load/federation_catalog_profile.py`, in 31 blocks of 6,807,858 bytes
(about 6.5 MiB) compressed. Measured on 2026-11-28 on the development laptop:
an Intel Core Ultra 9 185H (16 cores, 22 threads), 30 GiB of RAM and an NVMe
SSD, against PostgreSQL 15 in a Testcontainers container on that SSD. Owner and
peer share that one database.

| Phase               | Seconds | Note                                                |
| ------------------- | ------- | --------------------------------------------------- |
| Generation (owner)  | 5.7     | One reader, one repeatable-read transaction         |
| Transfer (modelled) | 1.5     | 100 Mbit/s plus 30 ms per block                     |
| Import (receiver)   | 18.7    | Download-free: read, verify, stage, upsert, publish |
| Search availability | 2.0     | 20 of 20 sampled queries hit                        |
| **Total**           | 27.8    | Gate FG2 asks for 600 s or less                     |

The import is now the dominant phase. Generation is paid by the owner ahead of
time: the worker builds it before any peer asks, and a peer downloads a ready
generation. A peer joining after a generation exists waits for transfer,
import and search only (about 22 s on this profile). The first peer to join a
scope that has no generation also waits for the build. That wait counts against
the 300 s pending window per peer and the run's shared 300 s budget; past them
the receiver uses the manifest bootstrap.

An earlier measurement put generation at 145 s. Almost all of it was the core
taxonomy descriptor, rebuilt and verified once per row; it is now built once per
process. At 5.7 s, generation is well under the 60 s threshold the plan set for
adding parallel snapshot readers, so the build keeps one reader.

## Related

- [Federation protocol](federation-protocol.md) for the manifest bootstrap and delta feed.
- [Federation capacity](federation-capacity.md) for the shared capacity profile.
- [Federation operations](federation-operations-runbook.md) for diagnosing sync.
