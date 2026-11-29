# Federation FED7 · Integrity by bucket digests · Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a receiver checks its replica of a peer against the owner by comparing per-bucket digests and repairs only the buckets that differ, without a full bootstrap (implementation plan §FED7, design §4 "Replication" step 3).

**Architecture:**
- **Buckets:** the owner and the receiver hash the same key-stable buckets: entity type plus a hex prefix of the entity UUID. Each bucket's digest covers a fingerprint of the fields the receiver stores identically on every write path.
- **Owner:** the maintenance worker builds a digest set per permission scope when one is requested, at a watermark read in one repeatable-read snapshot. A signed route serves the set, and a second route serves the live contents of a few buckets for repair.
- **Receiver:** after a caught-up delta sync, the receiver compares its local digests with the owner's set, at most once every 24 h. It repairs the differing buckets under the FED-D11 fence and never moves the cursor. On massive divergence it queues a full bootstrap instead.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy `text()` on psycopg2, Dramatiq maintenance queue, Alembic migration 173 with a `schema_sections` module, PostgreSQL 15, pytest with `pg_db`.

**Spec:**
- `docs/plans/2026-11-10-federation-hybrid-design.md` (FED-D7, D9–D12, D18, §4 "Replication", §8 budgets);
- `docs/plans/2026-11-10-federation-hybrid-implementation-plan.md` §FED7;
- the FED3 and FED4 behaviour documented in `docs/technical/federation-snapshot-bootstrap.md` and `docs/technical/federation-protocol.md`.

## Design decisions (rulings made while planning; Diego can overturn)

- **H1 · Fingerprint, not revision.** `remote_revision` is useless for digests: deltas store `sha256:<payload hash>` or a source revision, while manifest and snapshot store the owner's `updated_at`.
  - The digest therefore covers this fingerprint per live row: `entity_type`, `remote_entity_uid`, `title`, `artist`, `album`, `year`, `track_number`, `disc_number`. All write paths store these fields the same way.
  - `duration_seconds` is excluded: the delta path lets PostgreSQL round a float into the INTEGER column, while `normalize_manifest_items` truncates it.
  - Drift in quality, analysis, genres or artwork is not detected. Those fields stay the change feed's responsibility.
- **H2 · Integrity never revokes.** A 401 or 403 from the integrity routes means "unsupported" and never revokes the lease. FED4 reserves revocation for delta and manifest.
- **H3 · Repair never moves the cursor.** Repair writes are fenced. A chunk is refused when the receiver's `last_applied_cursor` is above the watermark of the owner's bucket response. The deltas that follow correct anything in between, because they replay in commit order.
- **H4 · Digest sets are built on demand.** A request stamps `requested_at` and queues a deduplicated build. The route serves only sets built in the last hour. There is no scheduled build.
- **H5 · Massive divergence goes to bootstrap.** More than 256 differing buckets queues a `federation_sync_catalog` task with `force_full` for that peer, which tries the snapshot first.

## Global Constraints

- **No building in requests:** a request never builds a digest set. Only the maintenance worker does (AGENTS.md: "Never rebuild snapshots in a request").
- **Fencing:** every receiver write calls `fence_catalog_sync_write` first, in the same transaction (FED-D11), and checkpoints only move forward. The integrity check never writes `cursor`, `last_applied_cursor` or `snapshot_cursor`.
- **Migration:** number `173`, `down_revision = "172"`. The schema lives in `crate/db/schema_sections/federation_catalog_integrity_v173.py` and is wired only from its own migration, never from `schema_bootstrap`.
- **Database access:** all SQL lives under `crate/db/` (`crate.db.jobs.*`, `crate.db.queries.*`, `crate.db.repositories.*`). `from crate.db import …` is forbidden outside the package.
- **Capability:** the new capability is `catalog.integrity`, authorised by the existing `catalog.sync` grant. It is added to `CAPABILITIES` and `CAPABILITY_ENDPOINTS` in `crate/federation/contracts.py`, and changes are additive (FED-D18).
- **Contract string:** `crate.federation.integrity/1`.
- **Constants** live in `crate/federation/integrity.py` and are used verbatim:

  | Constant | Value |
  | --- | --- |
  | `INTEGRITY_CONTRACT` | `"crate.federation.integrity/1"` |
  | `BUCKET_TARGET_ITEMS` | `128` |
  | `MAX_PREFIX_LEN` | `4` |
  | `LINE_DIGEST_BYTES` | `16` |
  | `BUCKET_DIGEST_HEX` | `32` |
  | `DIGEST_SET_MAX_AGE` | `timedelta(hours=1)` |
  | `INTEGRITY_CHECK_INTERVAL` | `timedelta(hours=24)` |
  | `INTEGRITY_RETRY_SOON` | `timedelta(minutes=10)` |
  | `INTEGRITY_RETRY_FAILED` | `timedelta(hours=1)` |
  | `INTEGRITY_MAX_REPAIR_BUCKETS` | `256` |
  | `INTEGRITY_BUCKETS_PER_REQUEST` | `16` |

- **Privacy and visibility:** no UI changes and no changes to Listen or Admin. Query text is never logged.
- **Code and docs** are in English. Every public function gets at least one pytest case. Ruff and pyright must stay clean (the known local noise is the redis `ping` ×3 and `Thread.stop` errors).

## Review Focus

1. **The same owner state written by a delta and by a snapshot or manifest import must fingerprint identically.** Otherwise every delta re-opens a bucket forever. Task 4 pins this test; if a field disagrees, follow its Step 1 note.
2. **A change committed between the digest watermark and the receiver's cursor** makes a bucket differ. Repairing it must leave the row equal to the owner's current state and must never regress a row newer than the bucket response (Task 4).
3. **A scope change between the digest-set fetch and a bucket fetch** gets 410 `integrity_scope_changed`. Nothing is written, and the check retries in 10 minutes (Task 4).
4. **A replica that lost most of its rows** queues one `force_full` sync and fetches no buckets (Task 4).
5. **An owner on an older release** has no route and answers a plain 404, or a 405. The sync result is unchanged, and the check is next due in 24 h (Task 5).

---

### Task 1: Digest primitives

**Files:**
- Create: `app/crate/federation/integrity.py`
- Test: `app/tests/test_federation_integrity_digests.py`

**Interfaces:**
- Produces:
  - the constants from Global Constraints;
  - `fingerprint_line(*, entity_type: str, uid: str, title: Any, artist: Any, album: Any, year: Any, track_number: Any, disc_number: Any) -> bytes`. The fields are joined with `"\x1f"` and encoded as UTF-8. `None` becomes `""`, `title` is `str(title or "")`, and track and disc numbers are `str(int(x))`;
  - `choose_prefix_len(count: int) -> int`: the smallest `L` in `1..4` with `count <= BUCKET_TARGET_ITEMS * 16**L`, else `4`;
  - `bucket_id(entity_type: str, uid: str, prefix_len: int) -> str`, for example `"track:3fa"`;
  - `parse_bucket_id(value: str) -> tuple[str, str]`, which raises `ValueError` unless the value matches `^(artist|album|track):[0-9a-f]{1,4}$`;
  - `bucket_uid_bounds(prefix: str) -> tuple[str, str | None]`, which returns the inclusive lower and exclusive upper canonical UUID strings (`None` after the last prefix);
  - `class DigestCollector`:
    - `add(entity_type: str, uid: str, **fields)` raises `ValueError` when `(entity_type, uid)` is not strictly increasing;
    - `counts() -> dict[str, int]`;
    - `finish(prefix_lens: dict[str, int] | None = None) -> tuple[dict[str, int], dict[str, str]]` returns the prefix lengths used (chosen from the counts when `None`) and the non-empty buckets mapped to their digests.

  A bucket digest is `sha256(concat(line digests in uid order)).hexdigest()[:32]`, where each line digest is `sha256(fingerprint_line(...)).digest()[:16]`. Store per type only the uid prefixes and the 16-byte line digests, not the lines.

- [ ] **Step 1: Write the failing tests**
  - `test_fingerprint_normalises_none_and_numbers`:
    - `fingerprint_line(entity_type="track", uid="a", title=None, artist=None, album="X", year=None, track_number=3, disc_number=None) == "track\x1fa\x1f\x1f\x1fX\x1f\x1f3\x1f".encode()`;
    - `track_number=3.0` gives the same bytes.
  - `test_choose_prefix_len`: `0 → 1`, `2048 → 1`, `2049 → 2`, `140000 → 3`, `11000 → 2`, `1050 → 1`, `10**8 → 4`.
  - `test_bucket_uid_bounds`:
    - `"3fa"` gives `("3fa00000-0000-0000-0000-000000000000", "3fb00000-0000-0000-0000-000000000000")`;
    - `"fff"` gives an upper bound of `None`;
    - `"0"` gives `("00000000-0000-0000-0000-000000000000", "10000000-0000-0000-0000-000000000000")`.
  - `test_parse_bucket_id_rejects`: `"genre:00"`, `"track:"`, `"track:3FA"`, `"track:12345"`.
  - `test_collector_is_order_and_bucket_stable`:
    - two collectors fed the same rows give equal output;
    - changing one row's title changes exactly one bucket digest;
    - removing a row changes exactly one bucket (or drops it, if it was the only row);
    - `finish({"track": 1})` re-buckets at `L=1`.
  - `test_collector_rejects_out_of_order`: adding uid `"b…"` and then `"a…"` raises `ValueError`.
- [ ] **Step 2:** Run `cd app && ../.venv/bin/python -m pytest tests/test_federation_integrity_digests.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3:** Implement `crate/federation/integrity.py`.
- [ ] **Step 4:** Run the same command. Expected: all PASS.
- [ ] **Step 5:** Commit `feat(federation): add bucket digest primitives for catalog integrity`.

### Task 2: Owner digest sets (migration 173, worker build)

**Files:**
- Create:
  - `app/crate/db/schema_sections/federation_catalog_integrity_v173.py`
  - `app/crate/db/migrations/versions/173_federation_catalog_integrity.py`
  - `app/crate/db/jobs/federation_catalog_digests.py`
  - `app/crate/federation/integrity_builder.py`
- Modify:
  - `app/crate/federation/snapshot_builder.py`: extract the keyset loop into a shared generator;
  - `app/crate/worker_handlers/federation.py`, `app/crate/task_registry.py`, `app/crate/actors.py`, `app/crate/worker.py`: register the task the way `federation_build_catalog_snapshots` is registered;
  - `app/tests/test_crate_schema_definition.py`, if it enumerates the migrations.
- Test: `app/tests/test_federation_integrity_builder.py`, `app/tests/test_federation_integrity_migration.py`

**Interfaces:**
- Consumes: Task 1's `DigestCollector`. It also consumes `snapshot_read_session`, `catalog_high_water_mark`, `list_federation_manifest_rows`, `shape_manifest_item`, `catalog_policy_params`, `catalog_scope_digest` and `_live_scopes`.
- Produces:
  - **Schema (v173).**
    - Table `federation_catalog_digest_sets`, with these columns:

      | Column | Type |
      | --- | --- |
      | `scope_digest` | `TEXT PRIMARY KEY` |
      | `watermark` | `BIGINT` |
      | `built_at` | `TIMESTAMPTZ` |
      | `requested_at` | `TIMESTAMPTZ` |
      | `total_items` | `INTEGER NOT NULL DEFAULT 0` |
      | `prefix_json` | `JSONB NOT NULL DEFAULT '{}'` |
      | `buckets_json` | `JSONB NOT NULL DEFAULT '{}'` |

    - On `federation_catalog_cursors`: `integrity_next_at TIMESTAMPTZ` and `integrity_json JSONB NOT NULL DEFAULT '{}'::jsonb`.
    - The functions are `create_federation_catalog_integrity_v173_schema(op)` and `drop_federation_catalog_integrity_v173_schema(op)`. The downgrade drops the table and both columns.
  - **Repository functions (`crate.db.jobs.federation_catalog_digests`).**
    - `get_digest_set(scope_digest: str, *, session=None) -> dict | None`
    - `request_digest_set(scope_digest: str) -> None`, which upserts `requested_at = NOW()`
    - `record_digest_set(row: dict) -> None`, which sets `watermark`, `built_at`, `total_items`, `prefix_json` and `buckets_json`
    - `scopes_needing_digest_build() -> list[str]`: rows with `requested_at IS NOT NULL AND (built_at IS NULL OR built_at < requested_at)`
    - `delete_digest_sets_except(scope_digests: list[str]) -> int`
    - `digest_refresh_lock() -> ContextManager[bool]`: an advisory lock, built like `catalog_snapshot_refresh_lock` with its own key
  - **Shared iterator.** `iter_scope_manifest_items(policy: dict, include_genres: bool, *, session) -> Iterator[dict]` lives in `crate/federation/snapshot_builder.py`. It is the extracted keyset loop and yields shaped items, skipping `None`. `build_catalog_snapshot` uses it and keeps its behaviour, and `test_federation_snapshot_*` stays green.
  - **Builder (`crate/federation/integrity_builder.py`).**
    - `build_catalog_digest_set(policy: dict, include_genres: bool) -> dict` opens one `snapshot_read_session`. It reads the watermark, then feeds every item to a `DigestCollector` using the item's `title`, `artist`, `album`, `year`, `track_number` and `disc_number`, then records and returns the row.
    - `refresh_catalog_digest_sets(*, should_stop=lambda: False) -> dict` returns `{"built": [...], "removed": n}` or `{"skipped": "locked"}`. Under the lock it builds the live scopes in `scopes_needing_digest_build()` and deletes the sets of scopes that are no longer live.
  - **Task.** The type is `federation_build_catalog_digests`, on the maintenance pool with the same `TaskPoolConfig` shape as the snapshot task. It has no scheduler entry (H4).

- [ ] **Step 1: Write the failing tests** (pg_db):
  - `test_migration_173_roundtrip`: upgrade creates the table and the columns, and downgrade removes them.
  - `test_digest_set_matches_collector_over_manifest_items`: seed 3 artists, 5 albums and 40 tracks. The built `buckets_json` equals a collector fed by `iter_scope_manifest_items` under the same policy, and `total_items == 48`.
  - `test_digest_set_reads_one_snapshot`: a track inserted from another connection while the build iterates is not in the set (use the hook pattern of `tests/test_federation_snapshot_refresh.py`), and `watermark` is the high-water mark from before the insert.
  - `test_scope_isolation`: a policy with `deny_entity_uids=[uid]` gives a different digest only in that uid's bucket.
  - `test_refresh_builds_only_requested_live_scopes`:
    - no request → nothing is built;
    - `request_digest_set(d)` with a live scope → built;
    - a second refresh without a new request → not rebuilt;
    - a set for a scope that is no longer live → deleted.
  - `test_refresh_skips_when_locked`: returns `{"skipped": "locked"}` and writes nothing.
- [ ] **Step 2:** Run the new tests. Expected: FAIL.
- [ ] **Step 3:** Implement the schema section, the migration, the jobs module, the iterator extraction, the builder and the task registration.
- [ ] **Step 4:** Run the new tests plus `tests/test_federation_snapshot_refresh.py tests/test_federation_snapshot_bootstrap.py tests/test_crate_schema_definition.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(federation): build per-scope catalog digest sets on demand`.

### Task 3: Owner routes and capability

**Files:**
- Modify:
  - `app/crate/api/federation.py`: two routes, next to `/catalog/snapshot`;
  - `app/crate/db/queries/federation_manifest.py`: bucket-bounded rows;
  - `app/crate/federation/integrity_builder.py`: `iter_bucket_manifest_items`;
  - `app/crate/federation/contracts.py`;
  - any committed OpenAPI artefact that `tests/test_federation_openapi_contract.py` compares against.
- Test: `app/tests/test_federation_integrity_api.py`

**Interfaces:**
- Consumes: Task 1 (`parse_bucket_id`, `bucket_uid_bounds`, `DigestCollector`, `INTEGRITY_CONTRACT`, `INTEGRITY_BUCKETS_PER_REQUEST`, `DIGEST_SET_MAX_AGE`) and Task 2 (`get_digest_set`, `request_digest_set`, `iter_scope_manifest_items`). It also uses the auth helpers that `catalog_snapshot` uses: `_require_signed_node_request`, `peer_sync_policy`, `_require_capability(peer, "catalog.sync")` and `create_task_dedup`.
- Produces:
  - **Bucket query.** `list_federation_manifest_bucket_rows(*, entity_type: str, lower_uid: str, upper_uid: str | None, after_entity_uid: str, limit: int, policy_params: dict, session=None) -> list[dict]` reuses `_entity_page_sql` with an extra `uid >= lower AND (upper IS NULL OR uid < upper)` clause.
  - **Bucket items.** `iter_bucket_manifest_items(policy: dict, include_genres: bool, *, entity_type: str, prefix: str, session) -> Iterator[dict]` pages through that query in 1,000-row keyset pages and shapes each row. It lives in `crate/federation/integrity_builder.py`.
  - **`GET /api/federation/v1/catalog/integrity`:**
    - 200 `{"contract", "scope_digest", "watermark", "built_at", "total_items", "prefix_lens", "buckets"}` when the set for the peer's scope digest has `built_at >= now - DIGEST_SET_MAX_AGE`;
    - otherwise `request_digest_set(digest)`, `create_task_dedup("federation_build_catalog_digests", {}, dedup_key="federation_build_catalog_digests")`, and 404 `{"code": "integrity_pending"}`;
    - a missing grant gets the audited 403, exactly as `/catalog/snapshot` does.
  - **`GET /api/federation/v1/catalog/integrity/buckets?scope_digest=…&ids=track:3fa,album:0c`:**
    - 400 `{"code": "invalid_bucket_ids"}` for more than 16 ids, duplicates or a malformed id;
    - 410 `{"code": "integrity_scope_changed"}` when `scope_digest` is not the peer's current digest;
    - 200 `{"contract", "scope_digest", "watermark", "buckets": {id: {"digest": hex | None, "items": [manifest items]}}}`. All buckets are read in one `snapshot_read_session`, with the watermark from that same session. The digest is computed with a `DigestCollector` and `finish({entity_type: len(prefix)})`, and is `None` for an empty bucket.
  - **Capability.** `"catalog.integrity"` goes in `CAPABILITIES`, and its `CAPABILITY_ENDPOINTS` entry lists both GET paths.

- [ ] **Step 1: Write the failing tests** (pg_db and the signed-request fixtures from `tests/test_federation_snapshot_api.py`):
  - `test_integrity_pending_queues_build`: with no set, the route returns 404 `integrity_pending`, a `federation_build_catalog_digests` task is queued once, and `requested_at` is set.
  - `test_integrity_serves_fresh_set_and_refuses_stale`: a set built now gets 200 with the exact keys. Ageing `built_at` by 61 minutes gets 404 `integrity_pending` again.
  - `test_integrity_denied_without_sync_grant`: 403, with the same audit row as the snapshot denial.
  - `test_bucket_route_returns_items_and_digest`:
    - the items of `track:<prefix>` equal the manifest items with that uid prefix;
    - `digest` equals the set's digest for that bucket;
    - an empty bucket gives `{"digest": None, "items": []}`.
  - `test_bucket_route_validates_ids`: 17 ids, `genre:00`, a duplicate.
  - `test_bucket_route_scope_changed`: a stale `scope_digest` gets 410 `integrity_scope_changed`.
  - **OpenAPI and capability:** extend `tests/test_federation_openapi_contract.py` and the capability tests, if they enumerate capabilities, so `catalog.integrity` maps to both routes.
- [ ] **Step 2:** Run the new tests. Expected: FAIL.
- [ ] **Step 3:** Implement. The routes run their database work in `asyncio.to_thread`, as `catalog_snapshot` does.
- [ ] **Step 4:** Run the new tests plus `tests/test_federation_openapi_contract.py tests/test_federation_security_contract.py tests/test_federation_snapshot_api.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(federation): serve catalog digest sets and bucket repair contents`.

### Task 4: Receiver check and bucket repair

**Files:**
- Create:
  - `app/crate/db/repositories/federation_integrity.py`
  - `app/crate/federation/integrity_check.py`
- Test: `app/tests/test_federation_integrity_repair.py`, `app/tests/test_federation_integrity_check.py`

**Interfaces:**
- Consumes:
  - Task 1 (`DigestCollector`, `parse_bucket_id`, the constants) and Task 3's response shapes;
  - `fence_catalog_sync_write`;
  - `apply_federation_manifest_page(node_uid=…, items=…, revision=f"integrity:{watermark}", sync_session_uid=str(uuid4()), sync_generation=…, checkpoint=None, session=…)`;
  - the tombstone and dirty-source pattern of `tombstone_catalog_items_missing_from_session`;
  - `federated_get`;
  - `create_task_dedup`.
- Produces:
  - **Repository functions (`crate.db.repositories.federation_integrity`).**
    - `local_bucket_digests(node_uid: str, prefix_lens: dict[str, int], *, only: list[str] | None = None, session=None) -> dict[str, str]` reads live rows (`deleted_at IS NULL`) in `ORDER BY entity_type, remote_entity_uid COLLATE "C"` keyset pages of 5,000, restricted to the ids' prefixes when `only` is given.
    - `class IntegrityRepairStale(RuntimeError)`.
    - `apply_integrity_bucket_repair(*, node_uid: str, buckets: dict[str, dict], owner_watermark: int, sync_generation: int) -> dict` returns `{"upserted": int, "tombstoned": int, "unrepaired": list[str]}`. It runs in one transaction:
      1. `fence_catalog_sync_write`;
      2. raise `IntegrityRepairStale` when the locked `last_applied_cursor` is above `owner_watermark`;
      3. upsert every item through `apply_federation_manifest_page` with `session=`, in chunks of 500;
      4. tombstone the live local rows of those buckets that are absent from the response: `tombstone_json = {"reason": "integrity"}`, a dirty-source delete, and a purge of `global_content_cache`;
      5. recompute `local_bucket_digests(only=ids)` in the same session and list the ids whose digest differs from the owner's.
    - `record_integrity_result(node_uid: str, *, result: dict, next_at: datetime, sync_generation: int) -> None` is fenced, writes `integrity_json` and `integrity_next_at`, and touches no other column.
  - **Check (`crate.federation.integrity_check`).** `run_integrity_check(*, peer: dict, local_node: dict, sync_generation: int, should_stop: Callable[[], bool] = lambda: False, now: datetime | None = None) -> dict` returns a result whose `status` is one of `completed`, `pending`, `unsupported`, `behind`, `scope_changed`, `stale`, `full_repair_queued` or `failed`. The result also carries `watermark`, `compared`, `mismatched`, `repaired`, `unrepaired`, `upserted`, `tombstoned` and `checked_at`, and is recorded with `next_at`:
    - `completed`, `unsupported` and `full_repair_queued` → `now + 24 h`;
    - `pending`, `behind`, `scope_changed` and `stale` → `now + 10 min`;
    - `failed` → `now + 1 h`.

    **Status mapping (H2):**
    - 404 with code `integrity_pending` → `pending`;
    - 404 without that code, 401, 403 or 405 → `unsupported`;
    - 5xx or a connection error → `failed`;
    - `last_applied_cursor < watermark` → `behind`;
    - mismatched buckets above `INTEGRITY_MAX_REPAIR_BUCKETS` → `create_task_dedup("federation_sync_catalog", {"node_uid": uid, "force_full": True, "reason": "integrity"}, dedup_key=f"federation_sync_catalog:integrity:{uid}")` and `full_repair_queued`, with no bucket fetch.

    Otherwise the check fetches the differing buckets in sorted chunks of 16, checks `should_stop` between chunks, and applies each chunk. A 410 → `scope_changed`, and `IntegrityRepairStale` → `stale`, both stopping with the earlier chunks kept.

- [ ] **Step 1: Write the failing tests.**
  - **`test_fingerprint_same_via_delta_and_snapshot`** (Review Focus 1). For one owner album and one track (title with accents, NULL artist on purpose, a year, a track and disc number), write the row for peer A through `apply_federation_delta_page` (with the payload of `load_local_catalog_payload`) and for peer B through `apply_federation_manifest_page` (with `shape_manifest_item` items). `local_bucket_digests` must be equal for A and B.
    - If a field disagrees, do not change the protocol payloads. Drop that field from `fingerprint_line`, say so in the report, and update H1 in this plan.
  - **`test_repair_inserts_missing_tombstones_ghost_fixes_title`:**
    - start from a replica equal to the owner;
    - delete one row, add a ghost live row and change one title;
    - `apply_integrity_bucket_repair` with the owner's bucket response gives `upserted >= 1`, `tombstoned == 1` and `unrepaired == []`;
    - afterwards the local digests equal the owner's;
    - the cursor columns are unchanged;
    - a dirty source exists for each changed row.
  - **`test_repair_refuses_when_cursor_passed_owner_watermark`:** `last_applied_cursor = watermark + 1` raises `IntegrityRepairStale` and writes nothing.
  - **`test_repair_is_fenced`:** a bumped `sync_generation` raises `CatalogSyncFenced` and writes nothing.
  - **`test_change_after_digest_watermark_repairs_harmlessly`** (Review Focus 2):
    - build the set at W;
    - an owner change is applied as a delta, so C > W;
    - the check reports that bucket as mismatched;
    - the bucket response is read at W' ≥ C, and after repair the row equals the owner's current state.
  - **`test_check_statuses`.** HTTP is stubbed by monkeypatching `federated_get` and asserting status and `next_at`:
    - pending: 404 `integrity_pending`;
    - unsupported: 404 plain, 401, 403 and 405 — the lease and `revoked_at` stay untouched;
    - failed: 503;
    - behind;
    - scope changed (Review Focus 3): 410 on the bucket fetch, with nothing written for that chunk.
  - **`test_massive_divergence_queues_full_sync`** (Review Focus 4): 300 differing buckets → one deduplicated `federation_sync_catalog` task with `force_full`, and zero bucket requests.
- [ ] **Step 2:** Run both new files. Expected: FAIL.
- [ ] **Step 3:** Implement the repository module and the check module.
- [ ] **Step 4:** Run both new files plus `tests/test_federation_catalog_leases.py tests/test_federation_snapshot_bootstrap.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(federation): check replicas against owner digests and repair differing buckets`.

### Task 5: Wire into the sync, measure, document

**Files:**
- Modify:
  - `app/crate/worker_handlers/federation.py`: `_sync_peer_catalog_delta` and the delta branch of `_sync_peer_catalog_session`;
  - `app/tests/test_federation_snapshot_capacity.py`: digest timings in the report;
  - `docs/technical/federation-protocol.md`: a new "Integrity by bucket digests (FED7)" section;
  - `docs/technical/federation-upgrade-and-rollback.md`: migration 173;
  - `docs/technical/federation-operations-runbook.md`: reading `integrity_json`.
- Test: `app/tests/test_federation_integrity_sync.py`

**Interfaces:**
- Consumes: Task 4's `run_integrity_check`.
- Produces:
  - **Caught-up flag.** The result of `_sync_peer_catalog_delta` gains `"caught_up": bool`, which is true when the last page had no `has_more`.
  - **Integrity in the delta branch.** After `_renew_catalog_lease` succeeds, when `caught_up` is true and `integrity_next_at` is NULL or due, the session runs `run_integrity_check` and adds `"integrity": {"status", "mismatched", "repaired"}` to the result.
  - **Error handling.** `CatalogSyncFenced` propagates. Any other exception is logged with `exc_info`, recorded as `failed` (retried in 1 h), and never changes the sync's status.

- [ ] **Step 1: Write the failing tests:**
  - `test_sync_runs_integrity_when_due_and_caught_up`
  - `test_sync_skips_integrity_when_not_due_or_not_caught_up`: covers `max_pages` with `has_more`
  - `test_integrity_failure_does_not_fail_sync`
  - `test_old_owner_without_route_keeps_sync_result` (Review Focus 5): the result is equal to the pre-FED7 result except for `integrity.status == "unsupported"`, and `integrity_next_at` is 24 h ahead.
- [ ] **Step 2:** Run the new file. Expected: FAIL.
- [ ] **Step 3:** Implement the wiring.
- [ ] **Step 4: Measure.** In the opt-in capacity run (`CRATE_FEDERATION_SNAPSHOT_CAPACITY=1`), add these to the JSON report:
  - `digest_build_s`: the owner's `build_catalog_digest_set`;
  - `local_digest_s`: the receiver's `local_bucket_digests`;
  - `digest_set_bytes`: the length of the serialised `/catalog/integrity` body.

  Run the capacity test once and paste the numbers into the protocol doc section.
- [ ] **Step 5: Docs.**
  - **Protocol section:**
    - both routes, with their status table;
    - the fingerprint fields and what they exclude (H1);
    - the bucket scheme and its constants;
    - the receiver schedule and statuses, and the H2, H3 and H5 rules;
    - the measured numbers.
  - **Upgrade doc:** migration 173 (table plus two cursor columns). A downgrade loses only the digest sets and the last result. Mixed versions are safe: a new receiver sees `unsupported` from an old owner, and an old receiver never calls the routes.
  - **Runbook:** each `integrity_json` status, with what to do about it.
- [ ] **Step 6:** Run `tests/test_federation_integrity_*.py` plus the existing catalog sync tests touched by the wiring. Expected: PASS.
- [ ] **Step 7:** Commit `feat(federation): run the integrity check after caught-up delta syncs` and `docs(federation): document FED7 integrity digests`.

### Task 6: Full validation (controller)

- [ ] Run pyright, ruff check and format, and `go test ./...` in `app/readplane` (unchanged, but cheap). Regenerate `app/web/src/data/scale.json` with `node app/web/scripts/scale-numbers.mjs` and commit it if it changed.
- [ ] **Diego runs the backend suite in his own terminal**, because the background run has been reaped twice:
  `cd ~/Code/Ninja/crate-agents/federation/app && ../.venv/bin/python -m pytest tests -q -p no:cacheprovider --ignore=tests/test_show_extraction.py --ignore=tests/test_show_extraction_jobs.py --ignore=tests/test_show_import_api.py`
  `test_album_release_metadata_repair.py` fails between 00:00 and 01:00 CET (a known time zone flake).
- [ ] If the suite is green, run `git switch integ/federation && git merge --no-ff feat/fed7-integrity -m "Merge FED7: integrity by bucket digests"`. Do not push: the release A PR needs Diego's go.
