---
title: Federation operations
summary: Contain peer incidents, diagnose synchronization and prove a federation release locally.
section: federation
audience: [operator]
status: canonical
order: 240
verified: 2026-11-29
sources:
  [app/crate/api/admin_federation.py, app/crate/federation/health.py, Makefile]
---

# Federation operations

Never put private keys, readplane service tokens, signed assertions, remote
stream tickets or complete peer URLs in a ticket or metric label.

## Baseline

Before a peer mutation, check the Admin federation health/status surfaces,
local descriptor/key state, global-catalog serving mode, readplane readiness,
projector lag, durable Redis and worker capacity. Take a PostgreSQL backup when
the operation can require repair.

Reproduce behavior in the isolated harness:

```bash
make federation-dev-up
make federation-dev-smoke
make federation-dev-e2e
```

Use targeted targets for global catalog, playback preparation, imports,
singleton and zero-downtime behavior. Stop with `make federation-dev-down`;
reset only when fixture volumes may be destroyed.

## Containment first

For suspicious pairing, unexpected access, grant breach or relay misuse: disable
the peer or revoke/downgrade the typed grant before attempting repair. Confirm
that policy revision changed and new requests are denied. Preserve remote rows
as unavailable/provenanced data where required; do not truncate global catalog
tables as an incident response.

For signing-key loss or compromise, stop signing-dependent federation work,
restore the identity recovery set or use explicit administrator-mediated
re-pairing. Do not let bootstrap silently create a replacement identity over
existing state.

## Diagnose by capability

| Symptom                      | Evidence                                                                                                                                                                                                          | Safe recovery                                                                                                                                                            |
| ---------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Pending/denied pairing       | descriptor identity, version/capabilities, approval and URL-policy result                                                                                                                                         | reject unexpected offers; correct configuration; create a new controlled pairing                                                                                         |
| Catalog stale/expired cursor | checkpoint, page digest, peer health, serving mode, projector state                                                                                                                                               | reset only that source checkpoint and perform documented reconciliation                                                                                                  |
| Relay error                  | opaque ticket state, grant revision, Range request, owner denial, readplane logs                                                                                                                                  | contain peer/grant first; do not expose a peer URL to a client                                                                                                           |
| Snapshot bootstrap stuck     | `federation_snapshot_imports` status and `next_block`, `snapshot_pending` polling (falls back to the manifest after 300 s per peer or the run's shared 300 s budget), the build task's `failed` scopes, 410 codes | resume (same generation restarts at `next_block`); `force_manifest` skips the snapshot; `PATCH /api/admin/federation/nodes/{uid}/replication` sets `full` or `on_demand` |
| Import stuck                 | worker task, reservation/lease, manifest digest, staging cleanup                                                                                                                                                  | reconcile expired lease; resume only the unchanged request                                                                                                               |

See [Federation snapshot bootstrap](federation-snapshot-bootstrap.md) for the
snapshot fallbacks, the replication opt-in and the 410 recovery rules.

## Pairing transport and permission failures

Use the pairing request's `pairing_uid` when approving it. The peer's `node_uid`
identifies the instance, not the pairing request. Check direction, state and expiry
before retrying: outbound offers require approval at the other instance.
The effective deadline is also bounded by the signed descriptors' validity, so
it can be shorter than the protocol's maximum offer lifetime.

An interrupted inbound approval can retain a signed acceptance while waiting for
the remote acknowledgement. Retry the same request while it is valid; do not
replace its signed envelope, extend its expiry or mark the peer approved without
verifying the remote acknowledgement. An expired request requires a new offer.
Retries must preserve permission changes made by either owner after consent;
they are not a way to reapply the offer's original preset.

If the callback receives HTML with `cf-mitigated: challenge`, Cloudflare has
issued a browser challenge before the request reaches Crate. Inspect the
corresponding Security Analytics event to identify the blocking product. A
signed server-to-server request cannot complete a JavaScript challenge.
Cloudflare's free [Bot Fight Mode](https://developers.cloudflare.com/bots/get-started/bot-fight-mode/)
does not support a path or hostname exception;
do not assume a WAF Skip rule exempts federation. Any zone-wide change requires
the owner's approval. Keep TLS, URL-policy and protocol-signature checks enabled.

After pairing, verify each owner's grant independently. Mutual `Listen` requires
both instances to grant it; changing our local preset cannot grant ourselves
access to their library. A preset change does not require a new pairing.
`Listen` permits catalogue access and transcoded playback with the `balanced`
and `data_saver` delivery profiles; original audio remains excluded.

A JSON `invalid_constraints` denial is an application permission failure, not an
empty catalogue. Validate the complete stored grant with `GrantConstraints`.
Older builds reject `data_saver` even though the standard Listen preset includes
it. Deploy the validation fix on both owners. If an operator temporarily narrowed
a grant to `delivery=["balanced"]`, reapply Listen after upgrading to restore
data saver. Never clear all delivery restrictions to work around validation.
A peer with no library should return an empty catalogue successfully.

## Admin status query timeout

If `/api/admin/global-catalog/status` fails with `QueryCanceled` at the database
statement timeout, inspect its genre-projection query. Active and unmapped
assertion counts must restrict the relation with `WHERE invalidated_at IS NULL`,
so PostgreSQL can use the existing partial index. An aggregate `FILTER` alone
still visits the invalidated history. Preserve exact counts and inspect the
bounded query plan; increasing the HTTP timeout does not fix that scan.

## Catalog warming or reconciliation failure

Canonical reads must not return `catalog_warming`. During a first
reconciliation, local reads remain available from `library_*`; later refreshes
and failures serve the last complete global catalog.

1. Inspect the serving mode, reconciliation state, last completed run and last
   error in Admin.
2. Request `/api/catalog/search?q=high&limit=5` and inspect
   `X-Crate-Catalog-Mode`. `local-fallback`, `global-refreshing` and
   `global-degraded` must still return `200`.
3. If local fallback is slow, run `make dev-catalog-search-capacity-test` only
   against its isolated `crate_test` database.
4. Repair the bounded source failure and queue one supported reconciliation;
   do not truncate catalog or user-library tables as an incident shortcut.

## Catalog integrity check (FED7)

Each receiver stores its last integrity check in
`federation_catalog_cursors.integrity_json` and the next due time in
`integrity_next_at`. Read both for one peer:

```sql
SELECT integrity_json->>'status' AS status, integrity_json, integrity_next_at
FROM federation_catalog_cursors WHERE node_uid = '<peer uid>';
```

The same summary (`status`, `mismatched`, `repaired`) is in the sync result under
`integrity`. The check runs only after a delta sync that has caught up.

| `status`             | What it means                                                                                                                                                                                                                                                   | What to do                                                                                                                                                                                                                                                    |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `completed`          | In sync, or the differing buckets were repaired (`repaired`, `upserted`, `tombstoned`).                                                                                                                                                                         | Nothing. A non-empty `unrepaired` list names buckets that could not be fetched; if it persists across days, queue a `federation_sync_catalog` with `force_full`.                                                                                              |
| `unsupported`        | The owner runs an older release or does not grant `catalog.sync` for integrity.                                                                                                                                                                                 | Nothing; it is checked again in 24 h. It never revokes the lease.                                                                                                                                                                                             |
| `full_repair_queued` | More than 256 buckets differed with the replica's cursor at the set's watermark, or a third over-cap `pending` in a row on a fresh set (`escalated: true`, P8). One `force_full` sync was queued.                                                               | Watch that sync finish. The next check is 24 h after this one; the bootstrap does not reset `integrity_next_at`.                                                                                                                                              |
| `pending`            | No fresh owner digest set yet, the check was stopped, or more than 256 buckets differed while waiting is safer than a bootstrap: `ahead_of_digest_set` (the replica is past the set's watermark) or `owner_outbox_pending` (the owner's change publisher lags). | Nothing; it retries in 10 minutes against a fresher set. `overcap_pending` counts the over-cap waits on different sets; the third escalates to `full_repair_queued` (P8), so a persistent count means a possibly broken replica or a stalled owner publisher. |
| `behind`             | The replica has not yet applied the changes the owner's set already includes.                                                                                                                                                                                   | Nothing; deltas are catching up. Repeated `behind` means the delta sync is lagging, so diagnose that first.                                                                                                                                                   |
| `scope_changed`      | The owner's sharing scope changed while the check ran.                                                                                                                                                                                                          | Nothing; it retries in 10 minutes against the new scope.                                                                                                                                                                                                      |
| `stale`              | Deltas applied while a repair was in flight, or a manifest or snapshot session was mid-bootstrap, so the repair was refused.                                                                                                                                    | Nothing; it retries in 10 minutes and deltas correct the rows meanwhile.                                                                                                                                                                                      |
| `failed`             | Network error, malformed answer (`invalid_prefix_lens` when the owner's prefix lengths are outside 1..4) or another error; `error` holds only the exception class, HTTP status or that code.                                                                    | It retries in 1 h. If it persists, check the owner's reachability and the `catalog.sync` grant, then the worker log line `Catalog integrity check of peer ... failed`.                                                                                        |

A `full_repair_queued` or `failed` status never changes the catalog sync's own
status. To force a check now, set `integrity_next_at` to a past time for the peer;
the next caught-up delta sync runs it. `NULL` means never checked: that peer is
due only inside its daily first-check window, which opens at an offset hashed from
its node uid and this node's uid, so the first check after an upgrade can wait up
to a day (P11).

## Playback preparation incident

Check `federation.playback.prepare.requested`, result counters,
`ready_before_play`, `fallback_original`, active preparation work and
interactive queue wait. They are aggregate-only metrics: never add a user,
entity, cache key, path, URL, ticket or assertion as a label.

Inspect the TTL-backed reservation keys
`federation:playback-prepare:peer:{peer_node_uid}` and
`federation:playback-prepare:global`; do not populate or prolong them by hand.
For preparation saturation or resource pressure, set the affected owner's
preparation ceilings to zero. New preparation fails harmlessly while normal stream tickets remain available. Restore the conservative limits only after the
fallback-original ratio and interactive queue wait recover for one alert window.

## Release evidence

A federation release needs a recorded result for the relevant tests, security
review, backup/restore readiness, capacity/SLO gate and rollback plan. The
authoritative checklist is [Production acceptance](federation-production-acceptance.md).
