# FED4 · Deltas, leases and revocation · Implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:**
- Steady-state sync does work proportional to the change, and a no-change poll creates no item writes, dirty rows or normalisation.
- A replicated peer's metadata stays visible only under a 24 h lease, renewed at half-life.
- A revocation hides the peer's rows at the next poll when the owner is reachable, and at lease expiry when it is not. Rows are kept, never deleted.

**Architecture:**
- The receiver keeps one lease per peer on `federation_catalog_cursors`; there are no per-row leases. Every read path that surfaces replica or global-catalogue rows checks it.
- The delta consumer skips items it already applied (by feed sequence) and items whose revision and deletion state did not change. Dirty sources are queued only for rows that really changed.
- A 401 or 403 from the owner's catalogue endpoints revokes the lease at once.
- The owner side changes in one place only: a delta cursor without a `policy_digest` is treated as a scope change.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy `text()` on psycopg2, Dramatiq, PostgreSQL 15. No new dependency.

**Spec:**
- `docs/plans/2026-11-10-federation-hybrid-design.md`: FED-D6, D7, D10, D11, §7 (revocation and peer offline) and §8 (steady state, small delta, concurrency, permissions).
- The FED4 section of `docs/plans/2026-11-10-federation-hybrid-implementation-plan.md`.

## What already exists (do not rebuild)

**Owner feed:**
- Outbox plus a single publisher, which assigns the sequence after commit.
- The feed compacts per batch. A → B → A and delete → restore → delete publish as separate rows.
- Covered by `tests/test_federation_catalog_publication.py` (out-of-order commits included).

**Delta route:** `catalog_delta`, at `app/crate/api/federation.py:~1751`:
- It returns 410 `full_sync_required` on a scope-digest change, on pruned history, and on `CatalogHistoryExpired`.
- Each item carries its `sequence`.

**Receiver page apply:** `apply_federation_delta_page`, at `app/crate/db/jobs/global_catalog_reconciliation.py:51`:
- It fences first, upserts the items, enqueues dirty sources and moves the cursor forward, all in one transaction.

**Bootstrap triggers:** the right ones already. No cursor, `force_full`, a delta 410, the catch-up 410s; no other trigger.

**Playback:** `resolve_remote_playback` (`app/crate/api/federation_remote.py:622`) asks the owner for a ticket on every play. Any exception gives a 502.

**Live search leases:** live-search results carry an envelope lease (`SEARCH_LEASE_TTL`, `app/crate/federation/results_envelope.py:24`), and expired items are hidden.

## Decisions this plan makes (confirm before execution)

1. **What a no-change poll means.**
   - The design's acceptance criterion (§8) is "a no-change sync calls no manifest and creates no dirty rows or normalisation work". The implementation plan's stronger wording, "writes nothing", is read as that criterion.
   - A no-change poll touches no `federation_catalog_items` row (including `indexed_at`), no `global_catalog_dirty_sources` row, and no manifest, snapshot or normalisation path.
   - It still writes the one per-peer cursor row: the FED0 `sync_generation` bump is needed for fencing, and `last_delta_at` is the freshness heartbeat that `is_catalog_stale` and `stale_replica_node_uids` read.
   - That is O(1) per peer per poll, every 120 s.
2. **The lease is per peer, held by the receiver.**
   - The columns are `federation_catalog_cursors.lease_expires_at TIMESTAMPTZ` and `lease_revoked_at TIMESTAMPTZ`.
   - Every successful, authorised catalogue exchange sets `lease_expires_at = NOW() + 24 h` when the lease is missing or has less than 12 h left (half-life), and clears `lease_revoked_at`. The exchanges are a delta page, a snapshot publish and a manifest bootstrap completion.
   - Per-row `federation_catalog_items.expires_at` stays as it is; nothing writes it. The owner sends no lease field, so old owners need nothing new.
3. **Revocation reaches the receiver as a 401 or 403 from `/catalog/delta`** (or from the snapshot or manifest bootstrap).
   - There is no separate push channel.
   - With a 120 s poll, "applies immediately when online" means within one poll.
   - Narrowed scopes keep travelling as 410 plus a bootstrap that tombstones, as today.
   - The receiver sets `lease_revoked_at = NOW()` and drops that peer's search fan-out cache entries.
   - Rows are kept; the next successful poll renews the lease and they reappear. This is fail closed (FED-D7).
4. **What is hidden when a lease is missing, expired or revoked:**
   - `search_source_index` and `replica_ready_node_uids` (`app/crate/db/queries/federation_source_index.py`);
   - the global catalogue's federated sources: `iter_remote_sources` and `get_remote_source` in `app/crate/db/queries/global_catalog_sources.py`, plus `_peer_is_usable` in `app/crate/federation/global_source_resolver.py:114`.
   - `_peer_is_usable` also learns the `on_demand` check. That closes the gap parked in FED3, where hiding a peer only took effect at the 12 h full reconcile.
   - A peer with no completed sync has no rows, so a NULL lease is only possible on legacy rows. Migration 171 backfills `NOW() + 24 h` for every cursor with `full_sync_completed_at`, and reads treat NULL as valid.
5. **Ordering inside a page:**
   - Items whose `sequence` is at or below the stored `last_applied_cursor`, read under the fence lock, are skipped.
   - Items whose `remote_revision` and deletion state equal the stored row are skipped, and their `indexed_at` and dirty sources are left untouched.
   - No per-row sequence column. The transactional checkpoint plus the fence already serialise pages; this guard makes a replayed page a no-op.
6. **Owner FED4.2 fix:** a delta cursor whose position has no `policy_digest` gets 410 `full_sync_required`. Today such a cursor skips the scope-change check.

## Global Constraints

- **Leases (FED-D7):** `METADATA_LEASE_TTL = timedelta(hours=24)` and `LEASE_RENEW_REMAINING = timedelta(hours=12)`. Both live in a new `app/crate/federation/leases.py`. `results_envelope.SEARCH_LEASE_TTL` becomes an alias of `METADATA_LEASE_TTL`.
- **Expiry hides; it never deletes.** No lease path deletes or tombstones `federation_catalog_items` or global sources (FED-D7, §7 "nothing is deleted").
- **Playback** always revalidates with the owner and fails closed (FED-D7). No local lease or cache authorises a play.
- **Fencing (FED-D11):** every write to `federation_catalog_items` or the cursor row runs `fence_catalog_sync_write` first, in the same transaction. Lease writes made during a sync use that session's `sync_generation`. Checkpoints only move forward.
- **Migration:** `171`, next after head `170`. Wired only from its migration, not into `schema_bootstrap` (db `AGENTS.md`).
- **db layer:** code reaches it through `crate.db.queries|repositories|jobs.*`. Writes go in `jobs/` or `repositories/`, as the existing cursor code does. Functions take `*, session=None`, and every module ends with `__all__`. `async def` callers use `asyncio.to_thread`.
- **No N+1:** lease predicates are SQL joins on `federation_catalog_cursors`, never per-peer Python calls.
- **Privacy:** query text and tokens are never logged (FED-D16).
- **Branching:**
  - Branch `feat/fed4-deltas`, cut from `integ/federation` (10ff18847).
  - When Task 7 passes, merge it locally into `integ/federation`.
  - No push; the release A PR opens after FED7.
- **Testing:** scoped tests during development; one full validation in Task 7.

## Review Focus

1. **An owner revokes us while we are polling.** The next poll's 401 or 403 hides the peer's rows from search and from the global catalogue within one poll. The rows still exist, and a later successful poll restores them. Pinned in Task 4 (`test_revocation_hides_rows_at_next_poll_and_keeps_them`, `test_regrant_restores_visibility_without_bootstrap`).
2. **An owner goes offline for more than 24 h.** At expiry the rows disappear from every read path. Nothing is deleted, and playback still asks the owner (502). Pinned in Task 4 (`test_offline_peer_hidden_at_lease_expiry`) and Task 6 (`test_playback_fails_closed_when_owner_unreachable`).
3. **A replayed or duplicated delta page.** It produces zero item writes and zero dirty sources, and the cursor never moves back. Pinned in Task 3 (`test_replayed_page_is_a_no_op`).
4. **Upgrade with existing replicas.** After migration 171 existing replicas stay visible, and the first successful poll renews their lease. Pinned in Task 2 (`test_migration_backfills_leases_for_synced_peers`).
5. **A transient 5xx or network error on a delta poll.** It must not revoke the lease. Only 401 and 403 revoke; other failures keep the existing failure and backoff path, and the rows stay visible until expiry. Pinned in Task 4 (`test_server_error_does_not_revoke_the_lease`).

---

### Task 1: Owner treats a digest-less delta cursor as a scope change (FED4.2)

**Files:**
- Modify: `app/crate/api/federation.py` (`catalog_delta`, the `old_scope` check at about lines 1785-1793)
- Test: `app/tests/test_federation_catalog_delta.py`, `app/tests/test_federation_catalog_worker_bootstrap.py`

**Interfaces:**
- Produces: `catalog_delta` answers 410 `{"code": "full_sync_required"}` when the decoded cursor's position lacks `policy_digest`.

- [ ] **Step 1: Write the failing tests.**
  - `test_delta_cursor_without_policy_digest_requires_full_sync`: encode a delta cursor with `position={"sequence": 5}`; the route answers 410 `full_sync_required`.
  - `test_valid_no_change_cursor_never_bootstraps` (worker): a peer with an opaque cursor and an owner whose delta returns `items: []` with the same cursor. Run `_handle_catalog_sync` twice and assert the fake owner saw only `/catalog/delta` calls, never snapshot or manifest. Use the fake-owner pattern from `tests/test_federation_snapshot_bootstrap.py`.
- [ ] **Step 2: Run them.** The first fails; the second should pass, since it pins existing behaviour.
  - Command: `cd app && ../.venv/bin/python -m pytest tests/test_federation_catalog_delta.py tests/test_federation_catalog_worker_bootstrap.py -q`
- [ ] **Step 3: Implement.** Treat a missing `policy_digest` exactly like a digest mismatch.
- [ ] **Step 4: Run them, plus `tests/test_federation_snapshot_contract.py`; all green.**
- [ ] **Step 5: Commit** `fix(federation): treat a delta cursor without a scope digest as a scope change`

### Task 2: Lease constants, migration 171 and the lease writes

**Files:**
- Create: `app/crate/federation/leases.py`, `app/crate/db/schema_sections/federation_catalog_leases_v171.py`, `app/crate/db/migrations/versions/171_federation_catalog_leases.py`
- Modify:
  - `app/crate/federation/results_envelope.py` (`SEARCH_LEASE_TTL = METADATA_LEASE_TTL`);
  - `app/crate/db/repositories/federation_catalog.py` (lease functions next to `upsert_cursor`);
  - `app/tests/test_crate_schema_definition.py` (`get_revision("171").down_revision == "170"`, `get_heads() == ["171"]`).
- Test: `app/tests/test_federation_leases_migration.py`, `app/tests/test_federation_catalog_leases.py` (`pg_db`)

**Interfaces:**
- Produces:
  - **`leases.py`:**
    - `METADATA_LEASE_TTL`, `LEASE_RENEW_REMAINING`;
    - `lease_needs_renewal(expires_at: datetime | None, *, now: datetime) -> bool`, which is true when the lease is None or `expires_at - now < LEASE_RENEW_REMAINING`.
  - **Schema:** `federation_catalog_cursors.lease_expires_at TIMESTAMPTZ NULL` and `lease_revoked_at TIMESTAMPTZ NULL`.
    - Backfill `lease_expires_at = NOW() + INTERVAL '24 hours'` where `full_sync_completed_at IS NOT NULL`.
    - Down drops both columns.
  - **In `repositories/federation_catalog.py`:**
    - `renew_catalog_lease(node_uid: str, *, sync_generation: int, now: datetime | None = None, session=None) -> bool`. It fences first. It writes only when `lease_needs_renewal` or `lease_revoked_at IS NOT NULL`; it then sets `lease_expires_at = now + METADATA_LEASE_TTL` and `lease_revoked_at = NULL`. It returns whether it wrote.
    - `revoke_catalog_lease(node_uid: str, *, sync_generation: int, session=None) -> None`: fenced, sets `lease_revoked_at = NOW()`.
    - SQL fragment constant `LEASE_VALID_SQL = "(c.lease_revoked_at IS NULL AND (c.lease_expires_at IS NULL OR c.lease_expires_at > NOW()))"`. It is exported for the read paths in Task 5, which alias the cursor table as `c`.

- [ ] **Step 1: Write the failing tests:**
  - **Migration:**
    - up and down match the section, in the style of `tests/test_federation_snapshots_migration.py`;
    - `test_migration_backfills_leases_for_synced_peers`: a cursor with `full_sync_completed_at` gets a lease about 24 h ahead; one without stays NULL.
  - **`test_lease_needs_renewal_at_half_life`:**
    - None → True;
    - 13 h left → False;
    - 11 h left → True.
  - **`test_renew_writes_only_when_due`:**
    - The first call writes (True). A second call at the same `now` returns False, and the row's `lease_expires_at` and `updated_at` are unchanged.
    - At `now + 13 h` it writes again.
  - **`test_revoke_then_renew_clears_revocation`.**
  - **`test_lease_writes_are_fenced`:** a stale `sync_generation` raises `CatalogSyncFenced` and changes nothing.
- [ ] **Step 2: Run them; they fail.** `pytest tests/test_federation_leases_migration.py tests/test_federation_catalog_leases.py tests/test_crate_schema_definition.py -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, plus `tests/test_federation_results_envelope.py tests/test_federation_catalog_sync_fencing.py`; all green.**
- [ ] **Step 5: Commit** `feat(federation): per-peer metadata leases on the catalog cursor (migration 171)`

### Task 3: An idempotent delta consumer (FED4.1)

**Files:**
- Modify: `app/crate/db/jobs/global_catalog_reconciliation.py` (`apply_federation_delta_page`)
- Test: `app/tests/test_federation_delta_consumer.py` (new, `pg_db`, with a peer approved through `approve_federation_node` and a session from `begin_catalog_sync_session`)

**Interfaces:**
- Consumes: `fence_catalog_sync_write`, whose return value is the locked cursor row carrying `last_applied_cursor`.
- Produces: `apply_federation_delta_page(...)`. The signature is unchanged. The return dict gains `"skipped"`, the number of items skipped as already applied or unchanged.
  - Inside the fenced transaction:
    1. Drop items whose `sequence <= locked["last_applied_cursor"]`.
    2. Upsert the rest with `ON CONFLICT ... DO UPDATE ... WHERE (federation_catalog_items.remote_revision, federation_catalog_items.deleted_at IS NULL) IS DISTINCT FROM (EXCLUDED.remote_revision, EXCLUDED.deleted_at IS NULL)`, with `RETURNING` to learn which rows were written.
    3. Enqueue dirty sources only for those rows.
    4. Advance the cursor as today.

- [ ] **Step 1: Write the failing tests:**
  - `test_a_b_a_applies_each_state_once`: pages carrying revision A (seq 1), then B (seq 2), then A (seq 3).
    - After each page the row holds that revision.
    - Each page queues exactly one dirty source.
    - Re-applying page 3 queues nothing.
  - `test_delete_restore_delete_tracks_state_and_dirty_operation`: `deleted_at` is set, then NULL, then set; the dirty operation is `delete`, then `upsert`, then `delete`.
  - `test_replayed_page_is_a_no_op`:
    - apply pages 1 and 2, then page 1 again;
    - zero item writes (the row's `indexed_at` is unchanged) and zero new dirty sources;
    - `last_applied_cursor` still equals page 2's sequence;
    - the result has `skipped == len(page1)`.
  - `test_unchanged_revision_is_skipped`: a later sequence with the same revision and deletion state leaves `indexed_at` and the dirty sources untouched.
  - `test_no_change_poll_creates_no_item_or_dirty_writes`:
    - `_sync_peer_catalog_delta` against a fake owner returning `items: []` twice;
    - `federation_catalog_items` and `global_catalog_dirty_sources` are byte-identical before and after (compare `to_jsonb` snapshots);
    - no manifest or snapshot call;
    - the cursor's `cursor` value is unchanged.
- [ ] **Step 2: Run them; the first four fail.** `pytest tests/test_federation_delta_consumer.py -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, plus `tests/test_federation_catalog_sync_resume.py tests/test_federation_recovery_contract.py tests/test_federation_catalog_sync_fencing.py tests/test_federation_catalog_worker_bootstrap.py tests/test_federation_snapshot_bootstrap.py`; all green.**
  - Rewrite `test_duplicate_delta_page_is_idempotent`, which only checks the SQL text on a mock, to defer to the new `pg_db` test, or delete it if it is redundant.
- [ ] **Step 5: Commit** `feat(federation): skip already-applied and unchanged delta items`

### Task 4: Lease renewal and revocation in the sync task (FED4.3)

**Files:**
- Modify:
  - `app/crate/worker_handlers/federation.py`: `_sync_peer_catalog_delta`, the snapshot-publish and manifest-completion branches of `_sync_peer_catalog_session`, and the error handling of the delta request;
  - `app/crate/federation/search_fanout.py`: a function that drops one peer's cache entries.
- Test: `app/tests/test_federation_catalog_lease_sync.py` (`pg_db`, fake owner)

**Interfaces:**
- Consumes: `renew_catalog_lease`, `revoke_catalog_lease` (Task 2); `lease_needs_renewal`.
- Produces:
  - After every successful delta page sequence, snapshot publish or manifest bootstrap completion, the session calls `renew_catalog_lease(node_uid, sync_generation=…)`.
  - A 401 or 403 from `/catalog/delta`, `/catalog/snapshot` or `/catalog/manifest` calls `revoke_catalog_lease`, then `forget_peer_search_cache(node_uid: str) -> int`, which is new in `search_fanout.py`. The sync result is `{"status": "revoked", "http_status": n}`, without the response body.
  - Other HTTP errors and network errors keep today's failure and backoff path, and leave the lease alone.

- [ ] **Step 1: Write the failing tests:**
  - `test_successful_poll_renews_only_at_half_life`: two polls 2 minutes apart write the lease once. A poll 13 h later (inject `now` or freeze time) renews it.
  - `test_revocation_hides_rows_at_next_poll_and_keeps_them`:
    - publish a replica, then the owner answers 403;
    - after one poll the cursor has `lease_revoked_at` set;
    - `search_source_index` returns nothing for the peer, and `federation_catalog_items` still has every row with `deleted_at IS NULL`;
    - `forget_peer_search_cache` was called.
  - `test_regrant_restores_visibility_without_bootstrap`: after the 403 the owner answers 200 with no items. The rows are visible again, and the fake owner saw no snapshot or manifest call.
  - `test_offline_peer_hidden_at_lease_expiry`: set `lease_expires_at` in the past, with the owner unreachable (a network error). The rows are hidden by the read paths and still present; the lease is not revoked.
  - `test_server_error_does_not_revoke_the_lease`: a 503 on delta leaves `lease_revoked_at` NULL and the rows visible.
  - `test_snapshot_publish_and_manifest_bootstrap_start_a_lease`.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, plus `tests/test_federation_snapshot_bootstrap.py tests/test_federation_catalog_worker_bootstrap.py tests/test_federation_search_fanout.py`; all green.**
- [ ] **Step 5: Commit** `feat(federation): renew metadata leases at half-life and revoke them on 401/403`

### Task 5: Every read path honours the lease

**Files:**
- Modify:
  - `app/crate/db/queries/federation_source_index.py` (`_SERVABLE_PEER` or its equivalent);
  - `app/crate/db/queries/global_catalog_sources.py` (`iter_remote_sources`, `get_remote_source`);
  - `app/crate/federation/global_source_resolver.py` (`_peer_is_usable`: the lease and `on_demand`);
  - `app/crate/db/jobs/global_catalog_reconciliation.py`: check that `prune_remote_catalog_sources_batch` never prunes because of a lease, since expiry hides and never deletes.
- Test: `app/tests/test_federation_source_index.py`, `app/tests/test_global_catalog_sources_lease.py` (new, `pg_db`), plus the resolver tests (find them by grepping for `_peer_is_usable` or `resolve_global_source`).

**Interfaces:**
- Consumes: `LEASE_VALID_SQL` (Task 2). The SQL joins `federation_catalog_cursors c` on the peer's `node_uid` and applies it. A peer with no cursor row has no replica rows; keep the existing behaviour for live-only sources.
- Produces: the same functions, now filtering out peers whose lease is revoked or expired. `_peer_is_usable` gets the lease fields from the query that builds its `row`, so it adds no new query.

- [ ] **Step 1: Write the failing tests:**
  - `test_source_index_hides_revoked_and_expired_leases`, parametrised over revoked and expired.
  - `test_global_sources_hide_revoked_and_expired_leases`, for `iter_remote_sources` and `get_remote_source`.
  - `test_resolver_skips_peer_without_valid_lease_or_on_demand`.
  - `test_expired_lease_never_prunes_sources`: run the prune batch; the sources still exist.
  - Each "hidden" test also asserts that the rows still exist.
- [ ] **Step 2: Run them; they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, plus `tests/test_federation_search_stream.py tests/test_global_catalog_*.py tests/test_federation_async_boundaries.py`; all green.**
- [ ] **Step 5: Commit** `feat(federation): hide replica and global-catalogue rows without a valid lease`

### Task 6: Playback fails closed (FED-D7)

**Files:**
- Test: `app/tests/test_federation_remote_playback.py` (extend it)
- Modify: `app/crate/api/federation_remote.py`, only if a test below exposes a hole.

**Interfaces:**
- Consumes: `resolve_remote_playback`, `create_stream_ticket`.

- [ ] **Step 1: Write the tests:**
  - `test_playback_fails_closed_when_owner_unreachable`: the ticket request raises a connection error. The response is 502, and no stream URL or ticket appears in the body.
  - `test_playback_fails_closed_when_owner_denies`: the owner answers 403. The status passes through (or is 403), and no stream is offered.
  - `test_playback_revalidates_even_with_a_valid_lease`: two plays make two ticket requests; nothing is cached.
  - `test_playback_never_uses_the_local_lease`: with the lease revoked locally but the owner granting, playback still asks the owner. With the lease valid locally but the owner denying, playback is refused.
- [ ] **Step 2: Run them.** Any that fail point to a hole; fix it minimally in `federation_remote.py`.
- [ ] **Step 3: Run them, plus `tests/test_federation_stream_tickets.py tests/test_federation_stream_proxy_e2e.py`; all green.**
- [ ] **Step 4: Commit** `test(federation): pin playback failing closed`

### Task 7: Docs, full validation and the merge into `integ/federation`

**Files:**
- Modify:
  - `docs/technical/federation-protocol.md`: leases, half-life, revocation via 401/403, expiry hides and never deletes, the no-change poll;
  - `docs/technical/federation-snapshot-bootstrap.md`: publish starts a lease;
  - `docs/technical/federation-upgrade-and-rollback.md`: migration 171, the backfill, and that rolling the image back ignores leases.

- [ ] **Step 1: Write the docs**, in the existing style.
- [ ] **Step 2: CI quality steps.**
  - `python -m pyright` from the repo root. Only the known local noise is allowed: redis `ping` and `Thread.stop`.
  - From `app/`: `python -m ruff check crate tests` and `python -m ruff format --check crate tests`.
- [ ] **Step 3: Backend suite once:** `cd app && ../.venv/bin/python -m pytest tests -q -p no:cacheprovider --ignore=tests/test_show_extraction.py --ignore=tests/test_show_extraction_jobs.py --ignore=tests/test_show_import_api.py`
  - New routes, if any, are registered in `app/crate/observability/http_metric_routes.py`.
- [ ] **Step 4: `node app/web/scripts/scale-numbers.mjs`**, then commit it if it changed.
- [ ] **Step 5: Merge locally:** `git switch integ/federation && git merge --no-ff feat/fed4-deltas -m "Merge FED4: deltas, leases and revocation"`. No push.
