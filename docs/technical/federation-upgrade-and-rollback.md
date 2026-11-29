---
title: Federation upgrade and rollback
summary: Expand-compatible rollout and recovery rules for federated state and protocol changes.
section: federation
audience: [developer, operator]
status: canonical
order: 300
verified: 2026-11-28
sources:
  [
    scripts/deploy.sh,
    scripts/deploy-remote.sh,
    app/crate/db/migrations,
    app/crate/federation/snapshot_builder.py,
    app/crate/federation/snapshot_import.py,
    app/crate/federation/replication.py,
  ]
---

# Federation upgrade and rollback

Federation changes are compatibility changes across database state, descriptors,
grants, catalog rows, readplane behavior and peer expectations. Deploy them
expand-compatible: add data/fields/read paths first, prove compatibility, then
enforce or remove an older path in a later release.

## Before rollout

1. Record image tag, migration revision, descriptor/key state and peer/grant
   inventory.
2. Back up PostgreSQL, `.env` and the federation identity recovery set.
3. Run singleton and two-node acceptance for the changed capability.
4. Verify capability/version negotiation treats unknown optional fields as
   compatible and unknown major versions as denial.
5. Decide containment: disable a peer/grant, force local catalog fallback or
   suspend import/prepare work without breaking local playback.

## Rollout and rollback

Use the image-first project deploy path where applicable. It validates image
manifests and compose before remote startup, but automatic rollback is disabled
after the updated stack starts because migrations may have advanced. Do not
blindly restore an older image over newer federation schema/state.

If verification fails after migrations, contain the affected peer/capability,
collect bounded evidence and select either a forward fix or a tested
database/configuration restore. Reconcile catalog checkpoints and active
reservations after recovery; do not delete global tables to make a dashboard
look empty/healthy.

Migration `159` adds the catalog intent outbox and a small feed-state singleton;
it retains the legacy catalog-change unique key and numeric public cursors. A
database bridge stages direct inserts from old writers in the same outbox while
an updated publisher remains active. Migration locks establish that bridge only
after earlier legacy feed transactions have committed.

**An image-only rollback across `159` is unsupported.** Older publishers cannot
drain the new outbox. Either retain an updated publisher, or stop catalog writers,
run the explicit `159 → 158` database downgrade, then restart older images. The
downgrade must complete before the updated publisher is removed; never leave
legacy writers running against an outbox with no publisher.

An explicit `159` schema downgrade atomically flushes committed pending intents
into the legacy feed before removing its bridge and dropping its outbox. It deliberately retains
`federation_catalog_feed_state` as recovery metadata: reconstructing the pruning
boundary from compacted sequence gaps would incorrectly expire valid cursors on
re-upgrade. Reapplying `159` preserves that boundary and includes any intervening
legacy writes in the published watermark. A failed flush rolls back the whole
downgrade, retaining the intents and schema for retry.

Migration `160` fences catalog sync sessions on the receiver (FED-D11). Each
sync run increments `federation_catalog_cursors.sync_generation` under the row
lock when it starts, and every page, tombstone, delta and checkpoint write
re-checks it, so a stale run stops with a `fenced` result instead of
tombstoning a newer run's rows or moving its checkpoint back. Within one run
the checkpoint only moves forward. Disabling a peer, or moving it out of
`approved`, bumps the generation in the same transaction through a trigger on
`federation_nodes`, whichever image performs it.

Database guards cover writers older than `160`. They keep working until the
first fenced run for a peer starts. From then on they cannot move that peer's
checkpoint or write its catalog rows while it is approved; an old image can
still disable it. The generation never decreases. Run the explicit `160 → 159`
downgrade before restarting pre-`160` receivers against this database; it
removes the guards and the column.

### Snapshot bootstrap and the source index (migration `173`, FED3)

Migration `173` is additive. It creates `federation_catalog_snapshots` (the
owner's generations) and `federation_snapshot_imports` (the receiver's import
progress) and changes no existing table. The opaque delta cursor format is
unchanged, and `/catalog/delta` resolves the same scope digest as before.

**An image-only rollback across `173` is safe.** Older images ignore both
tables and the `/cache/federation-snapshots` directory. The explicit
`173 → 172` downgrade drops both tables, so it loses the owner's generations
and the receiver's import history. It keeps every replica row in
`federation_catalog_items` and every cursor in `federation_catalog_cursors`, so
peers continue from deltas. After either rollback the block files under
`/cache/federation-snapshots` are orphans and can be deleted. If the node is
upgraded again instead, the first refresh sweeps every directory no snapshot
row names and builds new generations.

**An image rollback changes what the replication mode does.** Older images
ignore `policy_json.replication`. They sync `on_demand` peers again, and they
project those peers' rows into the global catalogue again. The mode value stays
stored, so it takes effect again when the node returns to a FED3 image.

**Mixed versions work in both directions.**

- A FED3 receiver syncing from an older owner gets a 404 without the
  `snapshot_pending` code from `/catalog/snapshot`. It falls back to the
  manifest bootstrap in the same run.
- An older receiver syncing from a FED3 owner is unaffected. It never calls the
  snapshot routes, and the manifest and delta routes keep their contract.

**Search changes at deploy, with no opt-in.** Every existing peer that already
has `full_sync_completed_at` (a manifest sync under FED2) counts as a ready
replica straight away. It leaves the live search fan-out and is answered from
the local source index. Those answers use this node's node-level scope, not the
asking user's grants (R12), and they carry no live availability check. A peer
whose replica is stale still gets the live fan-out.

**Containment is per peer.** The only switch is
`PATCH /api/admin/federation/nodes/{node_uid}/replication` with
`{"mode": "on_demand"}`. It also stops that peer's catalog sync. It removes the
peer's rows from replica search at once, and from the global catalogue (browse,
home and global search) at the next reconciliation. The rows stay in
`federation_catalog_items`, so `{"mode": "full"}` resumes from deltas and the
next reconciliation projects them again. No node-wide setting turns replica
answers off. To keep a peer syncing but skip its snapshot, run
`federation_sync_catalog` with `force_manifest`.

### Metadata leases (migration `174`, FED4)

Migration `174` adds `lease_expires_at` and `lease_revoked_at` to
`federation_catalog_cursors`. It backfills `lease_expires_at = NOW() + 24 h` for
every cursor with a completed full sync, so existing replicas stay visible after
the upgrade; a `NULL` expiry is read as valid.

**An image-only rollback across `174` is safe.** Older images ignore the columns,
so they ignore leases: revoked or expired peers become visible again and nothing
hides them. The explicit `174 -> 173` downgrade drops both columns, which loses
every revocation. Upgrading again grants a fresh 24 h lease to synced peers, so a
revoked peer is visible again until the next poll refuses it and revokes it once
more.

### Lease expiry marker (migration `175`, FED4b)

Migration `175` adds `lease_expiry_announced_at` to
`federation_catalog_cursors`. It records the `lease_expires_at` value whose
expiry was already announced, so each expiry crossing is audited
(`peer.catalog_access_expired`) and its caches refreshed once.

The `175 -> 174` downgrade drops the column. After the next upgrade every
expired lease is announced once again: one extra audit row and cache refresh per
expired peer, nothing else.

**An image-only rollback across `175` is safe.** Older images ignore the column
and do not filter listings by lease, so revoked or expired peers appear in the
canonical listings again until the upgrade is redone. Playback still fails
closed.

### Catalog integrity digests (migration `176`, FED7)

Migration `176` adds the `federation_catalog_digest_sets` table (the owner's built
digest sets and their build requests) and two columns on
`federation_catalog_cursors`: `integrity_next_at` and `integrity_json` (the
receiver's next due time and last check result). It backfills nothing; every
replica is checked the first time a delta sync catches up after the upgrade.

The `176 -> 175` downgrade drops the table and both columns. It loses only the
digest sets and the last check result, all of which are rebuilt on demand; no
catalogue row is touched.

**Mixed versions are safe.** A new receiver asking an old owner gets a plain `404`
or `405` and records `unsupported` (checked again in 24 h), with the sync result
otherwise unchanged. An old receiver never calls the routes. An image-only
rollback across `176` is safe: older images ignore the table and the columns.

## Canary evidence

A canary needs both functional and operational proof: descriptor/grant behavior,
catalog serving modes, remote relay Range/revocation, import cleanup, readplane
health, projector lag, queue pressure and rollback drill. Keep the rollout
record with the release; it is the only defensible source for the next upgrade.
