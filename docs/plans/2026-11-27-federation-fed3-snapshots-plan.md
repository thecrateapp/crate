# FED3 · Snapshot bootstrap and the source index · Implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a peer that opts into a full replica gets the owner's authorised catalogue searchable in ≤600 s on the reference profile, through checksummed snapshot blocks instead of thousands of manifest pages.

**Architecture:**
- **Owner:**
  - A maintenance task reads the shareable catalogue in one `REPEATABLE READ READ ONLY` transaction and records the watermark S (the feed's `last_published_sequence`) from the same snapshot.
  - It writes gzip NDJSON blocks plus a row in `federation_catalog_snapshots`. Blocks go under `cache_root()/federation-snapshots/<generation_uid>/`, one generation per permission scope.
  - The API only reads that row and serves those files.
- **Receiver:**
  - The sync task fetches the manifest and downloads each block, verifying its SHA-256.
  - For each block, one transaction does all of this: `COPY` into a temp staging table, a set-based upsert into `federation_catalog_items` (the source index), and the checkpoint row in `federation_snapshot_imports`. It runs under the FED0 `sync_generation` fence.
  - Publishing tombstones what the generation no longer holds, stores the delta cursor at S and marks the projection dirty in bulk. The existing delta path then catches up from S.
- **Search:**
  - Peers with a published, fresh replica answer from the source index inside the existing SSE stream.
  - Those peers leave the live fan-out.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy `text()` on psycopg2 (`copy_expert` for `COPY`), Dramatiq, PostgreSQL 15, stdlib `gzip`/`hashlib`/`hmac`. No new dependency.

**Spec:** `docs/plans/2026-11-10-federation-hybrid-design.md` (FED-D1, D6, D8, D9, D11, D12, D18, §7, §8) and the FED3 section of `docs/plans/2026-11-10-federation-hybrid-implementation-plan.md`.

## Decisions this plan makes (not in the design; confirm before execution)

1. **The source index is `federation_catalog_items`.**
   - It is already keyed by the FED-D6 source identity (`node_uid, entity_type, remote_entity_uid`) and carries the `search_vector` GIN index.
   - The manifest bootstrap and the delta consumer already write it, so no second copy of the replica is created.
   - Canonical projection (`global_catalog_*`) stays asynchronous and outside the 600 s path (FED-D1).
2. **The previous generation stays readable by construction.**
   - Blocks only upsert, and every row they write is newer than the one it replaces.
   - Rows absent from the new generation are tombstoned only at publish, after every check passes.
   - A failed or abandoned import deletes nothing.
3. **There is one snapshot reader, without `pg_export_snapshot()`.** About 152K rows read in one transaction take seconds. Parallel readers are added only if Task 9 measures generation above 60 s.
4. **Download tokens are stateless.**
   - Each token is an HMAC (the cursor secret from `federation/catalog.py`) over `peer_uid, scope_digest, generation_uid, expires_at`, with a TTL of 1 h.
   - Block requests must still be signed by the peer.
   - A token whose scope no longer matches the peer's current scope gets 410 `snapshot_scope_changed`.
5. **The FED-D8 opt-in is `policy_json.replication`, either `"full"` or `"on_demand"`.**
   - When it is absent, the mode is `"full"`, so existing and new pairings keep today's replica.
   - It is changed through `PATCH /api/admin/federation/nodes/{node_uid}/replication`. There is no Admin UI, because design §9 rules out visual changes.
   - `on_demand` peers are not synced and not served from the source index. Their rows are kept, so switching back resumes from deltas.
6. **Replica answers reuse the stream contract.**
   - Source-index hits are `remote` results tagged `"via": "replica"` (an additive field, FED-D5). Their peers appear in the coverage as answered.
   - Listen needs no change, and old clients see ordinary remote results.
   - A peer whose replica is stale (`stale_replica_node_uids`) still gets the live fan-out.
7. **Rebuild policy:**
   - A scope gets a new generation when it has none, when its S is below `catalog_retention_floor()` (deltas can no longer catch up), or when it is older than 24 h and the high-water mark has moved.
   - The newest 2 generations per scope are kept. Scopes no longer used by any peer are removed with their files.
8. **Capability `catalog.snapshot`** is advertised for negotiation (FED-D18) and authorised with the existing `catalog.sync` grant, plus `catalog.metadata.genres` for genres, exactly like the manifest. When the snapshot manifest answers 404 without `snapshot_pending`, or 403 or 405, the receiver falls back to the manifest bootstrap.

## Global Constraints

- **Requests never build a snapshot (FED-D9).** `GET /catalog/snapshot` returns 404 `{"code": "snapshot_pending"}` and calls `create_task_dedup("federation_build_catalog_snapshots", {}, dedup_key="federation:catalog-snapshots")`.
  - Final review (R16): the key is now `schedule:federation_build_catalog_snapshots`, the scheduler's key, so a request never queues a second refresh beside the scheduled one.
- **The API writes no files.** Only the maintenance worker writes `cache_root()/federation-snapshots`, and the API container mounts `/cache` read-only (root `AGENTS.md`).
- **Block format:**
  - at most `SNAPSHOT_BLOCK_ITEMS = 5000` items per block;
  - UTF-8 NDJSON, one manifest item per line, in keyset order (`album`, `artist`, `track`, then `entity_uid`);
  - `gzip` with `mtime=0`;
  - `sha256` is the hex digest of the compressed bytes;
  - the receiver rejects any block over `SNAPSHOT_MAX_BLOCK_BYTES = 64 MiB`.
- **Versioning:** contract `crate.federation.snapshot/1`, `schema_version` 1. Unknown manifest fields are ignored; a newer `schema_version` falls back to the manifest bootstrap.
- **Fencing:** every write to `federation_catalog_items`, `federation_snapshot_imports` or the cursor calls `fence_catalog_sync_write` first, in the same transaction (FED-D11). Checkpoints only move forward.
- **Migration:** new migration `170`, the next after head `169`. It is wired only from its migration, not into `schema_bootstrap`, because `federation_nodes` comes from 050 (db `AGENTS.md`).
- **db layer:**
  - Code reaches it only through `crate.db.queries|repositories|jobs.*`. Writes go in `jobs/`; `queries/` stays read-only.
  - Functions take `*, session=None` and use `_impl`. Every module ends with `__all__`.
  - `async def` routes wrap sync calls in `asyncio.to_thread` (`tests/test_federation_async_boundaries.py`).
- **No N+1:** source-index search is one query over `node_uid = ANY(:uids)` (root `AGENTS.md`).
- **Privacy:** query text is never logged (FED-D16).
- **Branching:**
  - Work on branch `feat/fed3-snapshots`, cut from `integ/federation`.
  - When Task 10 passes, merge it locally into `integ/federation`.
  - No PR until release A (FED2+3+4+7) is complete.
- **Testing:** only scoped tests during development; the full validation runs once, in Task 10.

## Review Focus

1. **The owner's catalogue changes while a snapshot is being generated.**
   - Blocks must equal the catalogue at S: a row committed after S is absent, and its feed sequence is > S, so the delta brings it.
   - Pinned in Task 3 (`test_blocks_equal_catalogue_at_watermark_despite_concurrent_writes`).
2. **The receiver restarts mid-import, or two sync tasks run for one peer.**
   - The import resumes at `next_block`, and a replayed block is a no-op.
   - The stale session is fenced, and nothing moves back.
   - Pinned in Task 6 (`test_resume_after_restart_skips_applied_blocks`, `test_stale_session_cannot_apply_or_publish`).
3. **The peer's grant changes between the manifest and a block download.**
   - The block answers 410 `snapshot_scope_changed`. The receiver marks the import failed and restarts once with a new manifest, never mixing two scopes.
   - Pinned in Task 5 (`test_block_rejects_token_after_scope_change`) and Task 7 (`test_scope_change_restarts_bootstrap_once`).
4. **A corrupt, truncated, oversized or malformed block.**
   - The block is rejected before any write, and `next_block` stays where it was.
   - Pinned in Task 6 (`test_corrupt_block_is_rejected_without_writes`, `test_malformed_line_rejects_block`).
5. **A peer that is revoked, disabled or switched to `on_demand` after its replica was published.**
   - Its rows never appear in search from that moment.
   - Pinned in Task 8 (`test_revoked_disabled_or_on_demand_peer_rows_are_hidden`).

---

### Task 1: Shared manifest item shaping and the sync policy

A behaviour-preserving move, so the snapshot worker emits exactly what `/catalog/manifest` emits.

**Files:**
- Create: `app/crate/federation/catalog_items.py`
- Modify: `app/crate/api/federation.py` (`_catalog_manifest_items_after` and the helpers it uses: `_manifest_genres`, `_manifest_genre_assertions`, `_normalize_manifest_audio`, `_normalize_manifest_quality`, `_manifest_facets`). Move them out, and have the router import them from the new module.
- Modify: `app/crate/federation/catalog_scope.py`
- Test: `app/tests/test_federation_catalog_items.py`

**Interfaces:**
- Produces:
  - `shape_manifest_item(row: Mapping, *, policy: dict, include_genres: bool) -> dict | None`: the per-row body of `_catalog_manifest_items_after`. It returns `None` when `catalog_policy_allows_item` rejects the row.
  - `peer_sync_policy(peer: dict) -> tuple[dict, bool] | None` in `catalog_scope.py`, returning `(policy, include_genres)`.
    - It calls `authorize(peer=…, grants=repo.get_peer_grants(uid), capability="catalog.sync", subject_hash=None, roles=set())`, plus the same for `"catalog.metadata.genres"`.
    - It returns `None` when the `catalog.sync` decision is denied.
    - Otherwise it returns `catalog_policy_for_grant(catalog_share_policy(), decision, include_genres=<genres allowed>, metadata_decision=<genres decision>)`. That is the policy `catalog_manifest` builds for the same peer.

- [ ] **Step 1: Write the failing tests**
  - `test_shape_matches_manifest_endpoint`: for fixture rows, `[shape_manifest_item(r, policy=p, include_genres=True) for r in rows]` with the `None`s dropped equals `_catalog_manifest_items_after(... policy=p)`.
  - `test_peer_sync_policy_matches_manifest_policy`: for a peer with a `catalog.sync` grant restricted to `allowed_entity_types=["album"]`, `catalog_scope_digest(peer_sync_policy(peer)[0])` equals the `policy_digest` in a cursor that `catalog_manifest` returns for that peer.
  - `test_peer_sync_policy_none_without_sync_grant`.
- [ ] **Step 2: Run them; they fail with ImportError.** `cd app && ../.venv/bin/python -m pytest tests/test_federation_catalog_items.py -q`
- [ ] **Step 3: Move the shaping and add `peer_sync_policy`.** `api/federation.py` keeps no copies, and `catalog_manifest` calls `peer_sync_policy`.
- [ ] **Step 4: Run the new tests plus the manifest, scope, OpenAPI and async-boundary suites; all green.** `pytest tests/test_federation_catalog_items.py tests/test_federation_manifest_bootstrap.py tests/test_federation_catalog_scope.py tests/test_federation_openapi_contract.py tests/test_federation_async_boundaries.py -q`
- [ ] **Step 5: Commit** `refactor(federation): share manifest item shaping and the sync policy`

### Task 2: Migration 170 and snapshot storage

**Files:**
- Create: `app/crate/db/schema_sections/federation_snapshots_v170.py`, `app/crate/db/migrations/versions/170_federation_snapshots.py`, `app/crate/db/jobs/federation_catalog_snapshots.py`, `app/crate/db/queries/federation_catalog_snapshots.py`, `app/crate/db/queries/federation_snapshot_import.py`
- Modify: `app/tests/test_crate_schema_definition.py` (`get_revision("170").down_revision == "169"`, `get_heads() == ["170"]`)
- Test: `app/tests/test_federation_snapshots_migration.py`, `app/tests/test_federation_snapshots_storage.py` (`pg_db`)

**Interfaces:**
- Produces, in the schema (`create_federation_snapshots_v170_schema(cur)` / `drop_federation_snapshots_v170_schema(cur)`):
  - **`federation_catalog_snapshots`** (owner):
    - `generation_uid UUID PRIMARY KEY`, `scope_digest TEXT NOT NULL`, `contract TEXT NOT NULL`, `schema_version INTEGER NOT NULL`;
    - `watermark BIGINT NOT NULL`, `total_items INTEGER NOT NULL`, `block_items INTEGER NOT NULL`;
    - `blocks_json JSONB NOT NULL DEFAULT '[]'` (`[{index, items, bytes, sha256}]`), `storage_dir TEXT NOT NULL` (relative to the snapshot root);
    - `status TEXT NOT NULL CHECK (status IN ('ready'))` (final review M4: retired generations are deleted, so `retired` was dropped while 170 is unreleased), `created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()`;
    - index `(scope_digest, status, watermark DESC)`.
  - **`federation_snapshot_imports`** (receiver):
    - `node_uid UUID NOT NULL REFERENCES federation_nodes(node_uid) ON DELETE CASCADE`, `generation_uid UUID NOT NULL`, `PRIMARY KEY (node_uid, generation_uid)`;
    - `scope_digest TEXT NOT NULL`, `watermark BIGINT NOT NULL`, `total_items INTEGER NOT NULL`, `block_count INTEGER NOT NULL`, `manifest_json JSONB NOT NULL`;
    - `next_block INTEGER NOT NULL DEFAULT 0`, `items_applied INTEGER NOT NULL DEFAULT 0`;
    - `sync_session_uid UUID NOT NULL`, `sync_generation BIGINT NOT NULL`;
    - `status TEXT NOT NULL CHECK (status IN ('importing','published','superseded','failed'))`, `error TEXT`;
    - `started_at TIMESTAMPTZ NOT NULL DEFAULT NOW()`, `published_at TIMESTAMPTZ`;
    - unique partial index `ON (node_uid) WHERE status = 'published'`.
- Produces, in `jobs/federation_catalog_snapshots.py`:
  - `snapshot_read_session() -> ContextManager[Session]`: a session whose first statement is `SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY`.
  - `record_catalog_snapshot(row: dict, *, session=None) -> None`
  - `retire_catalog_snapshots(scope_digest: str, *, keep: int = 2, session=None) -> list[dict]`
  - `delete_catalog_snapshots_except(scope_digests: list[str], *, session=None) -> list[dict]`
  - The last two return the affected rows, with `storage_dir`, so the caller can delete files.
- Produces, in `queries/federation_catalog_snapshots.py`: `get_ready_catalog_snapshot(scope_digest: str) -> dict | None` (the newest `ready`), `get_catalog_snapshot(generation_uid: str) -> dict | None`, `list_ready_catalog_snapshots() -> list[dict]`.
- Produces, in `queries/federation_snapshot_import.py`: `get_snapshot_import(node_uid: str, generation_uid: str) -> dict | None`, `get_published_snapshot_import(node_uid: str) -> dict | None`.
- Modifies: add `session: Session | None = None` to `list_federation_manifest_rows` (`db/queries/federation_manifest.py:180`) and to `catalog_high_water_mark` (`db/jobs/federation_catalog_changes.py:301`). Behaviour is unchanged when no session is passed.

- [ ] **Step 1: Write the failing tests:**
  - migration up and down equal the section, the same way as `test_federation_summaries_migration.py`;
  - `test_one_published_import_per_peer` (the second `published` row raises `IntegrityError`);
  - `test_peer_delete_cascades_imports`;
  - `test_retire_keeps_newest_two`;
  - `test_snapshot_read_session_is_repeatable_read` (`SHOW transaction_isolation` → `repeatable read`, and a write raises).
- [ ] **Step 2: Run them; they fail.** `pytest tests/test_federation_snapshots_migration.py tests/test_federation_snapshots_storage.py tests/test_crate_schema_definition.py -q`
- [ ] **Step 3: Implement the section, the migration and the modules.**
- [ ] **Step 4: Run them; all green.**
- [ ] **Step 5: Commit** `feat(federation): store catalog snapshots and snapshot imports (migration 170)`

### Task 3: Snapshot format and the owner's snapshot writer

**Files:**
- Create: `app/crate/federation/snapshot_format.py`, `app/crate/federation/snapshot_builder.py`
- Test: `app/tests/test_federation_snapshot_format.py`, `app/tests/test_federation_snapshot_builder.py` (`pg_db`)

**Interfaces:**
- Consumes: `shape_manifest_item` (Task 1); `snapshot_read_session`, `record_catalog_snapshot`, and `list_federation_manifest_rows`/`catalog_high_water_mark` with `session=` (Task 2).
- Produces, in `snapshot_format.py`:
  - Constants: `SNAPSHOT_CONTRACT = "crate.federation.snapshot/1"`, `SNAPSHOT_SCHEMA_VERSION = 1`, `SNAPSHOT_BLOCK_ITEMS = 5000`, `SNAPSHOT_MAX_BLOCK_BYTES = 64 * 1024 * 1024`, `SNAPSHOT_TOKEN_TTL_S = 3600`
  - `encode_block(items: list[dict]) -> bytes`: `json.dumps(item, separators=(",", ":"), ensure_ascii=False, default=str)` per line, `"\n"`-joined with a trailing newline, then `gzip.compress(..., mtime=0)`
  - `decode_block(data: bytes) -> list[dict]`: raises `SnapshotBlockRejected` on bad gzip, bad JSON, a non-object line, an `entity_type` outside `{"artist","album","track"}` or an empty `remote_entity_uid`
  - `block_digest(data: bytes) -> str`: sha256 hex
  - `encode_snapshot_token(*, peer_uid: str, scope_digest: str, generation_uid: str, expires_at: int) -> str` and `decode_snapshot_token(token: str, *, peer_uid: str, now: int | None = None) -> dict`: raises `SnapshotTokenInvalid` on a bad MAC, another peer or an expired token. It uses the same secret resolution as `encode_catalog_cursor`.
  - `class SnapshotBlockRejected(ValueError)`, `class SnapshotTokenInvalid(ValueError)`, and the receiver-side signals `class SnapshotPending(RuntimeError)`, `class SnapshotScopeChanged(RuntimeError)`, `class SnapshotRetired(RuntimeError)`
- Produces, in `snapshot_builder.py`:
  - `snapshot_root() -> Path`: `cache_root() / "federation-snapshots"`
  - `build_catalog_snapshot(policy: dict, include_genres: bool, *, root: Path | None = None, block_items: int = SNAPSHOT_BLOCK_ITEMS, on_block: Callable[[int], None] | None = None) -> dict`. It returns the recorded row. Steps:
    1. Open `snapshot_read_session()`.
    2. Read `watermark = catalog_high_water_mark(session=s)` first.
    3. Page with `list_federation_manifest_rows(..., session=s)` and `shape_manifest_item`.
    4. Write each block to `<root>/.tmp-<uid>/block-%05d.ndjson.gz`, calling `on_block(index)` after each one.
    5. Rename the directory to `<root>/<uid>`, then `record_catalog_snapshot` with `status="ready"`.
  - An empty scope gives one valid block with zero items.

- [ ] **Step 1: Write the failing tests**
  - `test_block_round_trip_and_digest`: `decode_block(encode_block(items)) == items`, and the digest is stable across two encodes (mtime=0).
  - `test_decode_rejects_corrupt_gzip_bad_json_and_bad_rows` (parametrised).
  - `test_token_rejects_other_peer_tampering_and_expiry`.
  - `test_blocks_equal_catalogue_at_watermark_despite_concurrent_writes`:
    - seed 12 albums and use `block_items=5`;
    - in `on_block(0)`, commit, from a separate `transaction_scope`, a new shareable album plus a title change, then publish them through the feed (`publish_pending_catalog_changes`);
    - assert the decoded blocks equal the manifest at S: the new album is absent and the old title is present;
    - assert the new changes have `sequence > row["watermark"]`.
  - `test_scope_isolation`: two policies (one denying an album uid) give different `scope_digest`s, and the denied uid appears in no block of the narrower scope.
  - `test_empty_scope_yields_one_empty_block`.
- [ ] **Step 2: Run them; they fail with ImportError.** `pytest tests/test_federation_snapshot_format.py tests/test_federation_snapshot_builder.py -q`
- [ ] **Step 3: Implement both modules.**
- [ ] **Step 4: Run them; all green.**
- [ ] **Step 5: Commit** `feat(federation): write checksummed catalog snapshot blocks at a watermark`

### Task 4: The snapshot refresh task

**Files:**
- Modify: `app/crate/federation/snapshot_builder.py`, `app/crate/worker_handlers/federation.py` (handler and `FEDERATION_TASK_HANDLERS`), `app/crate/actors.py` (`TASK_POOL_CONFIG`), `app/crate/worker.py` (handler list), `app/crate/task_registry.py`, `app/crate/scheduler.py` (`DEFAULT_SCHEDULES`, `FEDERATION_SCHEDULED_TASKS`), `app/web/src/data/scale.json` (regenerated)
- Test: `app/tests/test_federation_snapshot_refresh.py` (`pg_db`)

**Interfaces:**
- Consumes: `build_catalog_snapshot`, `snapshot_root` (Task 3); `peer_sync_policy` (Task 1); `retire_catalog_snapshots`, `delete_catalog_snapshots_except`, `get_ready_catalog_snapshot` (Task 2); `catalog_retention_floor`, `catalog_high_water_mark`.
- Produces:
  - `refresh_catalog_snapshots(*, should_stop: Callable[[], bool] = lambda: False, now: datetime | None = None) -> dict`: returns `{"built": [...], "kept": [...], "retired": n, "removed_scopes": n}`.
    - Live scopes come from approved, enabled peers with `peer_replication_mode(peer) == "full"` (Task 7 defines it; until then, treat every peer as full) and a non-`None` `peer_sync_policy`. They are keyed by `catalog_scope_digest`.
    - Build when there is no ready generation, when `watermark < catalog_retention_floor()`, or when the generation is older than 24 h and `catalog_high_water_mark() > watermark`.
    - Then `retire_catalog_snapshots(keep=2)`, delete the retired directories, and delete scopes that are not live, together with their directories.
  - Task `"federation_build_catalog_snapshots"`: `TaskPoolConfig("maintenance", 3, 1800, 1)`, scheduled every 3600 s.

- [ ] **Step 1: Write the failing tests:**
  - `test_builds_missing_scope_once` (a second run builds nothing);
  - `test_rebuilds_when_watermark_below_retention_floor`;
  - `test_rebuilds_after_24h_only_if_head_moved`;
  - `test_retires_beyond_two_and_deletes_their_files`;
  - `test_removes_scopes_no_peer_uses`;
  - `test_task_is_registered_and_scheduled`, which checks `TASK_POOL_CONFIG`, `FEDERATION_TASK_HANDLERS`, `task_registry` and `DEFAULT_SCHEDULES`.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement and register.** Run `node app/web/scripts/scale-numbers.mjs`.
- [ ] **Step 4: Run them, plus `cd app/web && npx vitest run src/content/admin/viz.test.ts`; all green.**
- [ ] **Step 5: Commit** `feat(federation): refresh catalog snapshots per scope on the maintenance queue`

### Task 5: Serving the manifest and the blocks

**Files:**
- Modify: `app/crate/api/federation.py`, `app/crate/federation/contracts.py` (`catalog.snapshot` in the capabilities and in `CAPABILITY_ENDPOINTS`, advertised the way FED2 advertises `catalog.summary`)
- Test: `app/tests/test_federation_snapshot_api.py`. Use `test_app` and the `_World.as_peer` pattern from `tests/test_federation_catalog_summary_api.py:75-80`. Write snapshot files into the autouse temp `DATA_DIR`/`CACHE_DIR`.
- Modify: `app/tests/test_federation_openapi_contract.py` (the new routes)

**Interfaces:**
- Consumes: `peer_sync_policy` (Task 1); `get_ready_catalog_snapshot`, `get_catalog_snapshot` (Task 2); `encode_snapshot_token`, `decode_snapshot_token`, `snapshot_root` (Task 3); `encode_catalog_cursor`.
- Produces:
  - **`GET /api/federation/v1/catalog/snapshot`:** signed request with the `catalog.sync` capability.
    - Response `{"contract", "schema_version", "sender": {"node_uid"}, "scope_digest", "generation_uid", "watermark", "created_at", "total_items", "block_items", "delta_cursor", "blocks": [{"index", "items", "bytes", "sha256", "token"}]}`.
    - `delta_cursor = encode_catalog_cursor(peer_uid=…, mode="delta", position={"sequence": watermark, "policy_digest": scope_digest})`.
    - `ETag` is the `generation_uid`, and `If-None-Match` answers 304.
    - No ready generation → 404 `snapshot_pending` and the deduplicated enqueue (Global Constraints). A denied grant → 403.
  - **`GET /api/federation/v1/catalog/snapshot/blocks/{generation_uid}/{index}?token=`:** signed request plus a token from `decode_snapshot_token`.
    - The token's generation must equal the path's.
    - When the token's scope differs from the peer's current `peer_sync_policy` digest → 410 `snapshot_scope_changed`.
    - A retired or unknown generation, or missing files → 410 `snapshot_retired`.
    - Otherwise a `FileResponse` with `media_type="application/gzip"` and `Content-Length`.

- [ ] **Step 1: Write the failing tests**
  - `test_manifest_lists_blocks_with_tokens_and_delta_cursor`: `decode_catalog_cursor(delta_cursor, peer_uid=…)["position"]["sequence"] == watermark`.
  - `test_manifest_pending_enqueues_and_never_builds`: monkeypatch `build_catalog_snapshot` to raise; the response is 404 `snapshot_pending` and `create_task_dedup` is called once.
  - `test_manifest_304_on_same_generation`.
  - `test_block_served_matches_digest`.
  - `test_block_rejects_token_for_other_peer`: 403.
  - `test_block_rejects_token_after_scope_change`: the grant is narrowed after the manifest → 410 `snapshot_scope_changed`.
  - `test_block_retired_generation_is_gone`: 410.
- [ ] **Step 2: Run them; they fail with 404.**
- [ ] **Step 3: Implement the routes.** All database and file lookups go inside `asyncio.to_thread`.
- [ ] **Step 4: Run them plus the OpenAPI and async-boundary suites; all green.**
- [ ] **Step 5: Commit** `feat(federation): serve catalog snapshot manifests and blocks`

### Task 6: Importing blocks on the receiver

**Files:**
- Create: `app/crate/db/jobs/federation_snapshot_import.py`, `app/crate/federation/snapshot_import.py`
- Modify: `app/crate/db/repositories/federation_manifest_import.py` (rename `_normalized_items` to the public `normalize_manifest_items` and export it; the call site follows), `app/crate/db/repositories/federation_catalog.py` (`tombstone_catalog_items_missing_from_session` and `upsert_cursor` accept `session=` if they do not already)
- Test: `app/tests/test_federation_snapshot_import.py` (`pg_db`, using `approve_federation_node`)

**Interfaces:**
- Consumes: `decode_block`, `block_digest`, `SnapshotBlockRejected` (Task 3); `begin_catalog_sync_session`, `fence_catalog_sync_write`, `CatalogSyncFenced`; `normalize_manifest_items`.
- Produces, in `db/jobs/federation_snapshot_import.py`:
  - **`begin_snapshot_import(node_uid: str, manifest: dict, *, sync_generation: int, session=None) -> dict`:**
    - Inserts a row with `status='importing'` and a fresh `sync_session_uid`.
    - Resuming the same `generation_uid` while it is `importing` keeps `next_block` and `sync_session_uid` and stores the new `sync_generation`.
    - Raises `SnapshotSuperseded` when the published import has a higher watermark.
  - **`apply_snapshot_block(*, node_uid: str, generation_uid: str, block_index: int, items: list[dict], sync_generation: int, session=None) -> int`:** one transaction.
    1. `fence_catalog_sync_write`.
    2. `SELECT … FOR UPDATE` on the import row. When `next_block > block_index`, return 0, because the block was already applied. When `next_block < block_index`, raise `SnapshotOutOfOrder`.
    3. `CREATE TEMP TABLE federation_snapshot_staging (remote_entity_uid text, entity_type text, title text, artist text, album text, year text, duration_seconds integer, track_number integer, disc_number integer, raw_json jsonb) ON COMMIT DROP`.
    4. `copy_expert("COPY federation_snapshot_staging FROM STDIN WITH (FORMAT csv)")` from the `normalize_manifest_items` rows.
    5. Upsert into `federation_catalog_items` with the same column list, `search_vector` and conflict clause as `apply_federation_manifest_page`. `remote_revision` is the `generation_uid`, and `last_seen_sync_session_uid` is the import's `sync_session_uid`.
    6. `next_block = block_index + 1` and `items_applied += n`.
    7. Return n. No dirty-source write happens here.
  - **`publish_snapshot_import(*, node_uid: str, generation_uid: str, sync_generation: int, session=None) -> dict`:** one transaction. It runs `fence_catalog_sync_write`, then checks:
    - `next_block == block_count`;
    - `items_applied == total_items`;
    - no published import has a higher watermark (otherwise it marks the row `superseded` and raises `SnapshotSuperseded`).

    It then runs these writes:
    1. `tombstone_catalog_items_missing_from_session(..., session=)`.
    2. Mark the previous published row `superseded` and this row `published`.
    3. `upsert_cursor(node_uid, cursor=manifest["delta_cursor"], last_applied_cursor=watermark, snapshot_cursor=watermark, sync_session_uid=…, full_verified=True, sync_generation=…, session=)`.
    4. One `INSERT INTO global_catalog_dirty_sources … SELECT … FROM federation_catalog_items WHERE node_uid = :n AND last_seen_sync_session_uid = :s`, with the same `dedupe_key` and conflict clause as `apply_federation_manifest_page`.
    5. `create_task_dedup("global_catalog_reconcile_incremental", …, dedup_key="dirty:global-catalog")`, registered after commit.

    It returns `{"items", "tombstoned", "watermark"}`.
  - **`fail_snapshot_import(node_uid: str, generation_uid: str, error: str, *, sync_generation: int, session=None) -> None`**
  - `class SnapshotSuperseded(RuntimeError)`, `class SnapshotOutOfOrder(RuntimeError)`
- Produces, in `federation/snapshot_import.py`: `download_block(peer: dict, local_node: dict, block: dict, *, generation_uid: str) -> bytes`.
  - It uses `SignedFederationClient.stream` and stops reading past `SNAPSHOT_MAX_BLOCK_BYTES`.
  - It verifies `len == block["bytes"]` and `block_digest == block["sha256"]`, and raises `SnapshotBlockRejected` otherwise.
  - It maps a 410 body code to `SnapshotScopeChanged` or `SnapshotRetired`.

- [ ] **Step 1: Write the failing tests**
  - `test_blocks_import_into_source_index_and_publish`: three blocks are applied and then published. Rows are searchable through `search_vector`, the cursor holds `delta_cursor`, and dirty sources exist for every row.
  - `test_snapshot_rows_equal_manifest_rows`: the same item applied through `apply_federation_manifest_page` and through `apply_snapshot_block` gives identical columns, apart from `remote_revision` and the session.
  - `test_resume_after_restart_skips_applied_blocks`: block 1 is applied twice and gives 0 the second time. `begin_snapshot_import` for the same `generation_uid` under a new `sync_generation` keeps `next_block` and `sync_session_uid`.
  - `test_stale_session_cannot_apply_or_publish`: a second `begin_catalog_sync_session` bumps the generation; the old one raises `CatalogSyncFenced` on apply and on publish, and nothing changes.
  - `test_previous_generation_stays_readable_until_publish`: a row missing from the new generation is still searchable after every block, and tombstoned only after publish.
  - `test_older_generation_never_overwrites_newer`: publishing a lower watermark raises `SnapshotSuperseded`, and the published row is unchanged.
  - `test_corrupt_block_is_rejected_without_writes` and `test_malformed_line_rejects_block`: `download_block` with a wrong digest or size raises (use `respx` or a fake stream, whichever `tests/test_federation_peer_summaries.py` uses), and `next_block` is unchanged.
  - `test_publish_refuses_incomplete_import`.
- [ ] **Step 2: Run them; they fail with ImportError.**
- [ ] **Step 3: Implement the modules.**
- [ ] **Step 4: Run them plus `tests/test_federation_manifest_import.py tests/test_federation_catalog_sync_fencing.py`; all green.**
- [ ] **Step 5: Commit** `feat(federation): import snapshot blocks into the source index under the fence`

### Task 7: Snapshot bootstrap in the sync task, and the replication opt-in

**Files:**
- Create: `app/crate/federation/replication.py`
- Modify: `app/crate/federation/snapshot_import.py`, `app/crate/worker_handlers/federation.py` (`_handle_catalog_sync` peer loop, `_sync_peer_catalog_session` bootstrap branch), `app/crate/api/admin_federation.py`
- Test: `app/tests/test_federation_snapshot_bootstrap.py`, `app/tests/test_federation_replication_mode.py`

**Interfaces:**
- Consumes: everything from Tasks 3, 5 and 6; `_sync_peer_catalog_delta` for the catch-up.
- Produces:
  - `REPLICATION_MODES = ("full", "on_demand")` and `peer_replication_mode(peer: dict) -> str`, which reads `policy_json["replication"]` and defaults to `"full"`.
  - **`fetch_snapshot_manifest(peer: dict, local_node: dict) -> dict | None`:**
    - Returns `None` (unsupported) for a 404 without `snapshot_pending`, a 403, a 405, or a newer `schema_version`.
    - Raises `SnapshotPending` for `snapshot_pending`.
  - **`run_snapshot_bootstrap(peer: dict, local_node: dict, *, sync_generation: int, should_stop: Callable[[], bool]) -> dict`:** returns `{"status": "published" | "unsupported" | "pending", "delta_cursor"?, "watermark"?, "items"?}`.
    - While the snapshot is pending, it polls every `SNAPSHOT_PENDING_POLL_S = 10` for up to `SNAPSHOT_PENDING_MAX_S = 300`.
    - On `SnapshotScopeChanged` or `SnapshotRetired`, it marks the import failed and restarts once with a new manifest.
    - On `should_stop()`, it returns without failing the import, so the next run resumes.
  - **In `_sync_peer_catalog_session`:** wherever the code chooses the manifest bootstrap today (no opaque cursor, `force_full`, or a delta 410), it first calls `run_snapshot_bootstrap`, unless `params.get("force_manifest")` is set.
    - `published`: catch up with `_sync_peer_catalog_delta(cursor=result["delta_cursor"], ...)`.
    - `unsupported`: the existing manifest path, unchanged.
    - `pending`: return `{"status": "snapshot_pending"}`.
  - The peer loop skips `on_demand` peers.
  - **`PATCH /api/admin/federation/nodes/{node_uid}/replication`:**
    - Body `ReplicationPatchBody(mode: Literal["full", "on_demand"])`; `_require_nodes_manage`.
    - Merges into `policy_json` the way `update_peer_limits` does, and records the audit event `peer.replication_updated`.
    - Switching to `full` enqueues `federation_sync_catalog` for that peer with `create_task_dedup`.

- [ ] **Step 1: Write the failing tests** (fake owner via a monkeypatched `federated_get` / `download_block`, real `pg_db`):
  - `test_snapshot_bootstrap_publishes_then_catches_up_with_deltas`: the delta call receives the manifest's `delta_cursor`.
  - `test_unsupported_peer_falls_back_to_manifest`.
  - `test_pending_snapshot_polls_then_imports`.
  - `test_scope_change_restarts_bootstrap_once`: a second scope change returns failure and the cursor is untouched.
  - `test_should_stop_leaves_import_resumable`.
  - `test_force_manifest_skips_snapshot`.
  - `test_on_demand_peer_is_not_synced`.
  - `test_replication_patch_updates_policy_and_audits`.
  - `test_replication_mode_defaults_to_full`.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them plus `tests/test_federation_catalog_worker_bootstrap.py tests/test_federation_catalog_sync_resume.py tests/test_federation_manifest_bootstrap.py`; all green.**
- [ ] **Step 5: Commit** `feat(federation): bootstrap full replicas from snapshots, with per-peer opt-in`

### Task 8: Searching the source index

**Files:**
- Create: `app/crate/db/queries/federation_source_index.py`
- Modify: `app/crate/federation/search_stream.py` (`federated_search_events`)
- Test: `app/tests/test_federation_source_index.py` (`pg_db`), `app/tests/test_federation_search_stream.py` (extend it)

**Interfaces:**
- Consumes: `get_published_snapshot_import`, `peer_replication_mode`, `stale_replica_node_uids`, `_normalise_index_result` (`federation/search_fanout.py:978`), `build_fts_query`.
- Produces:
  - **`replica_ready_node_uids(node_uids: list[str]) -> set[str]`:** peers that are approved, not disabled, have `full_sync_completed_at` set or a `published` snapshot import, and have no `deleted_at` on the peer.
  - **`search_source_index(query: str, *, node_uids: list[str], limit_per_type: int) -> list[dict]`:**
    - One statement: `ts_rank` over `search_vector @@ to_tsquery('simple', :fts)`, `JOIN federation_nodes` with `trust_state = 'approved' AND disabled_at IS NULL`, `deleted_at IS NULL`, `(expires_at IS NULL OR expires_at > NOW())` and `node_uid = ANY(:uids)`.
    - It keeps the top `limit_per_type` per `entity_type`, using `ROW_NUMBER() OVER (PARTITION BY entity_type ORDER BY rank DESC, id)`.
    - It returns the item columns plus `node_uid`.
  - **In `federated_search_events`, after `load_context`:**
    - Compute `replica = replica_ready_node_uids(full_peers) - stale_node_uids(...)`, where `full_peers` are the eligible peers with mode `"full"`.
    - Search them in one call, and map each row through `_normalise_index_result` into `artists`/`albums`/`tracks`, adding `"via": "replica"`.
    - When there are hits, open the coverage with those peers as `"answered"` and yield `remote` through `RemoteResultGroups`.
    - Remove the replica peers from the peers passed to `_routing_decision`.
    - When the decision does not fan out, finish the coverage (if one was opened) and yield `done`. Otherwise continue with the remaining peers, adding to the same `RemoteResultGroups`.
    - The `access_token` users stay `local_only`, as today.

- [ ] **Step 1: Write the failing tests**
  - `test_source_index_search_ranks_per_type_in_one_query`: an artist, an album and a track from two peers, with `limit_per_type=1`. Assert one row per type, and one `execute` (count the statements with an event listener).
  - `test_revoked_disabled_or_on_demand_peer_rows_are_hidden`: after `trust_state='revoked'`, `disabled_at=NOW()`, or `policy_json.replication='on_demand'`, the peer's rows disappear from `search_source_index` or from `replica_ready_node_uids`.
  - `test_expired_rows_are_hidden`.
  - `test_replica_peer_answers_without_fanout`: the stream yields `local`, `remote` (an item with `via == "replica"` and `sources[0].node_uid == peer`) and `done`. A fake `stream_peer_outcomes` asserts the peer is never queried live.
  - `test_stale_replica_peer_still_fans_out`.
  - `test_replica_and_live_results_merge_in_one_group`: an entity from a replica peer and the same entity from a live peer give one item with two sources.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them plus `tests/test_federation_search_fanout.py tests/test_federation_async_boundaries.py`; all green.**
- [ ] **Step 5: Commit** `feat(federation): answer replicated peers from the source index in search`

### Task 9: Measurement (FED3.5) and documentation

**Files:**
- Create: `app/tests/test_federation_snapshot_capacity.py`, `docs/technical/federation-snapshot-bootstrap.md`
- Modify: the federation technical docs that describe bootstrap and sync (find them with `graphify query "federation bootstrap documentation"`), plus the docs manifest entry if `app/docs` lists technical pages explicitly

**Interfaces:**
- Consumes: `tests/load/federation_catalog_profile.py`, the `bootstrap_peer` pattern from `tests/test_federation_bootstrap_capacity.py:168`, and Tasks 3, 6 and 8.

- [ ] **Step 1: Write the tests**
  - **`test_snapshot_bootstrap_end_to_end_small`** (always runs):
    - seed 2,000 items as the owner;
    - build, then import every block as an approved peer in the same `pg_db`, then publish;
    - `search_source_index` finds 20 sampled titles.
  - **`test_snapshot_bootstrap_capacity`** (opt-in with `CRATE_FEDERATION_SNAPSHOT_CAPACITY=1`):
    - uses the profile with 1,050 artists, 11,000 albums and 140,000 tracks;
    - times `generation_s`, `import_s` and `search_available_s` (until 20 sampled queries hit);
    - models `transfer_s = total_bytes * 8 / 100e6 + blocks * 0.030` (laptop profile: 100 Mbit/s, RTT 30 ms);
    - reports `total_s`, `blocks`, `total_bytes` and `items`;
    - writes JSON to `CRATE_FEDERATION_BOOTSTRAP_REPORT` when set;
    - asserts `total_s <= float(os.environ["CRATE_FEDERATION_SNAPSHOT_BUDGET_S"])` only when that variable is set.
- [ ] **Step 2: Run the small test; it must be green.**
- [ ] **Step 3: Run the capacity test on the laptop profile** and keep the report: `CRATE_FEDERATION_SNAPSHOT_CAPACITY=1 CRATE_FEDERATION_BOOTSTRAP_REPORT=/tmp/fed3-capacity.json pytest tests/test_federation_snapshot_capacity.py -q -s`. If `generation_s > 60`, stop and raise decision 3 with Diego before adding parallel readers.
- [ ] **Step 4: Write `docs/technical/federation-snapshot-bootstrap.md`.**
  - Cover the protocol: manifest, blocks, tokens, scope change and retirement, the fence, publish and the fallback.
  - Include a results table per phase with the measured numbers, for gate FG2.
  - Link it from the existing federation docs.
- [ ] **Step 5: Commit** `test(federation): measure the snapshot bootstrap and document the protocol`

**Gate FG2 (Diego):** accepting ≤600 s on the reference profile, from the Task 9 report.

### Task 10: Full validation and the merge into `integ/federation`

- [ ] **Step 1: Run the CI quality steps** from `app/` with the repo virtualenv: `python -m pyright` (from the repo root), `python -m ruff check crate tests` and `python -m ruff format --check crate tests`. All clean, apart from the known local-only pyright noise (redis `ping`, `Thread.stop`) that CI does not show.
- [ ] **Step 2: Run the backend suite once:** `cd app && ../.venv/bin/python -m pytest tests -q -p no:cacheprovider -x --ignore=tests/test_show_extraction.py --ignore=tests/test_show_extraction_jobs.py --ignore=tests/test_show_import_api.py`. The show OCR tests need Tesseract `spa`, which is missing locally; CI runs them.
- [ ] **Step 3: Run `node app/web/scripts/scale-numbers.mjs`, commit it if it changed, then run `cd app/web && npx vitest run src/content/admin/viz.test.ts`.**
- [ ] **Step 4: Merge locally:** `git switch integ/federation && git merge --no-ff feat/fed3-snapshots -m "Merge FED3: snapshot bootstrap and the source index"`. Do not push. The release A PR opens after FED4 and FED7.
