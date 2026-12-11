---
title: Federation protocol
summary: Signed node identity, typed authorization, catalog synchronization and opaque relay contracts.
section: federation
audience: [developer]
status: canonical
order: 210
verified: 2026-12-11
sources:
  [
    app/crate/api/federation.py,
    app/crate/federation/identity.py,
    app/crate/federation/pairing.py,
    app/crate/federation/authorization.py,
    app/crate/federation/integrity.py,
    app/crate/federation/integrity_builder.py,
    app/crate/federation/integrity_check.py,
    app/crate/db/repositories/federation_integrity.py,
  ]
---

# Federation protocol

The v1 protocol is node-first. It adds approved remote sources to the same
catalog and playback contracts used in singleton mode; it never gives a client
direct peer credentials or authority over another node.

## Descriptor and request signatures

`/.well-known/crate-node` publishes a signed `NodeDescriptorV1` with node ID,
API origin, protocol/capability versions, public keys and descriptor lifetime.
Node-to-node requests use an Ed25519 signature profile over the method, path,
validated host, content metadata, node/key identifiers, timestamp, nonce and
body digest. Receivers validate signature, key lifecycle, freshness, replay and
request body before evaluating authorization.

Treat descriptors, API origins, stream URLs and directory data as hostile input.
Connection policy must be centralized: scheme, hostname DNS resolution,
redirects, resolved address class, Host/SNI and embedded endpoint origin all
need the same check. Do not weaken it for a test harness; the harness uses an
explicit development private-network allowance.

## Pairing and grants

Pairing stores a candidate/pending relationship and signed envelopes. It is not
equivalent to a production trust decision. An administrator must independently
verify remote identity and approve a peer, then create the smallest typed grant
needed for the use case.

The owner evaluates persisted grants by remote principal/subject selector,
capability, constraints and policy revision. Presets such as discovery/catalog
are templates used to seed a grant, not a substitute for this evaluation. Grant
downgrade, peer disablement or revocation must stop future authorization and
trigger ticket/reconciliation handling; consumers preserve provenance rather
than silently converting remote rows into local data.

## Catalog synchronization

Catalog sync transfers signed, bounded manifest pages and checkpoints persisted
pages before advancing. A retry must be replay-safe; tombstones and upserts are
idempotent. A missing/expired cursor requires a documented full reconciliation,
not a table truncation. The global catalog keeps source provenance and resolves
stable global identities separately from local library ownership.

A first or repaired bootstrap prefers the owner's block snapshot over manifest
pages and falls back to the manifest when it is unavailable. See
[Federation snapshot bootstrap](federation-snapshot-bootstrap.md).

Catalog read responses surface an explicit serving mode. Local fallback,
global-ready, refreshing and degraded behavior are an API contract; callers
must not invent a `catalog_warming` failure state.

### Metadata leases and revocation (FED4)

The receiver holds one metadata lease per peer on that peer's catalog cursor
row (`federation_catalog_cursors.lease_expires_at` and `lease_revoked_at`). The
lease says how long the receiver keeps showing the peer's replicated metadata
without hearing from it. The owner holds no lease state.

- **Term and renewal.** A lease lasts 24 h and is renewed when less than 12 h
  remain, so the effective window is 12-24 h. A renewal writes only when it is
  due. Three exchanges renew it: a delta run that did not answer 410 (once per
  run, not per page), a snapshot publish and a manifest bootstrap completion.
  Every renewal is fenced by the run's sync generation.
- **Revocation.** The owner revokes by refusing: `401` or `403` on
  `/catalog/delta` or `/catalog/manifest`, or `401` on `/catalog/snapshot`. A
  snapshot `403`, `404` or `405` keeps its older meaning of "unsupported" and
  falls back to the manifest, which then reports the revocation if there is
  one. `5xx` and network errors never revoke; they use the ordinary failure
  backoff.
- **Visibility.** A revoked lease hides the peer's rows at once, within one
  120 s poll. An expired lease hides them after the term runs out while the
  owner stays unreachable. Nothing is deleted, no tombstone is written and no
  cursor moves. The next successful exchange renews the lease, clears the
  revocation and the rows reappear. A legacy cursor with a `NULL` expiry counts
  as valid.
- **Revocation backoff.** A refused poll does not count as a sync failure
  (`consecutive_failures` and `last_error` stay untouched), but it sets
  `retry_after` to the time since the first refusal, clamped to 30 s..1 h. The
  delay therefore roughly doubles per refusal (30 s, 120 s, 240 s, ... up to
  1 h): about six requests in the first hour and one an hour afterwards. A
  re-grant shows at the first poll after the backoff, or at once through the
  admin "sync now" for that peer, which bypasses it. The sync-all route and the
  replication-mode switch do not bypass it.
- **Audit.** A new revocation records `peer.catalog_access_revoked` (metadata
  `node_uid` and `http_status`, never a response body) and a renewal that
  clears a revocation records `peer.catalog_access_restored`. Both also emit a
  global-catalogue source-changed event. Repeated refusals and ordinary
  renewals are silent.

What a lease hides: replica search, the global catalogue sources and the
resolver skip a peer whose lease is revoked or expired. Live search keeps its
own scope: a revoked-lease peer is still asked live, and the owner decides
through its `catalog.search` grant. Its cached live answers are dropped when it
is revoked. Playback never trusts the lease: every stream revalidates with the
owner and fails closed.

### Hiding lease-invalid peers from canonical listings (FED4b)

The canonical global-catalogue listings filter by lease at read time. An entity
is listed while at least one live source is local or belongs to a peer whose
lease is valid; an entity whose every live source belongs to a revoked or
expired peer is skipped. Rows with a mix of sources stay and keep their valid
sources.

Hidden:

- Global search: FastAPI (documents and legacy paths) and the Go read plane.
- Browse: genres, decades, moods and the artist filters.
- Artist and album pages: their children (albums, tracks).
- Radio.
- Subsonic listings, including similar artists.
- The Home and Explore catalogue feeders.
- The library genre detail and the genre snapshot (the read plane's genre
  list).

Not hidden: references a user owns, namely likes, playlists, crates and the
library. They still list, and opening one whose peer is hidden still fails
closed (detail and playback are refused, as before).

- **Nothing is deleted.** No row, tombstone or cursor changes. A renewal
  restores the listings.
- **Zero cost when no peer is hidden.** The query text is unchanged and the
  predicate is not rendered.
- **Hidden-peer set.** The set of revoked or expired peers is memoised for 5 s
  per process. A transition clears the memo in the worker, in the API processes
  and in the projector, so a transition is not delayed by the memo.
- **Set changes made by reconciliation.** A lease-invalid peer joins the set
  with its first live source and leaves it with its last. The reconcile and
  prune batches that change the set clear the memo and announce
  `global_catalog`, like a transition. There is a window when such a peer
  gains its first live federated sources (a reconcile with
  `honour_lease=False`): until the memo refreshes, its new content can be
  listed. The Go read plane refreshes within 5 s; Python processes refresh
  when the broadcast arrives.
- **Transitions.** Three crossings count: revoked, restored (including a
  renewal after a plain expiry) and expired. Revoked and restored are detected
  by the lease renewal. An expiry has no request to carry it, so a sweep
  announces it once per crossing within the next sync run, before and after the
  peer loop; a marker (`lease_expiry_announced_at`, migration `186`) makes the
  announcement idempotent. Each transition purges the peer's content cache,
  refreshes the genre snapshot and clears the browse, mood, explore and search
  response caches.
- **Audit.** `peer.catalog_access_revoked` and `peer.catalog_access_restored`
  (see FED4) plus `peer.catalog_access_expired`, recorded once per expiry
  crossing. Each also emits a global-catalogue source-changed event.
- **Subsonic.** `ifModifiedSince` advances on transitions, so clients refetch
  after a peer is hidden or restored. It also moves on routine renewals, which
  costs one extra client refetch.
- **Go read plane.** It mirrors the predicate (hidden-peer set, keep predicate,
  NULL-safe source skip). Since FED4b its documents search path works: it used
  an invalid LIKE escape and always failed over to the legacy path, and that
  is fixed. Its result payload shape on this path was not exercised before, so
  smoke-test search in Listen and Admin.

Caveats. Kept rows may still carry hidden-peer data in their source counts,
availability and payload. Genre album track counts subtract the hidden-only
tracks, so they can undercount when the stored counts disagree with the
replicated rows; the feeders' album durations may include hidden-only tracks. A
genre known only to a hidden peer returns 404 in the library genre detail.

### Idempotent delta consumer

`apply_federation_delta_page` is safe to replay. Under the fence lock it skips
every item whose `sequence` is at or below the stored `last_applied_cursor`,
and it does not rewrite a row whose revision and deletion state already equal
the stored row. Only rows that really changed are written and queued as dirty
sources. The second skip relies on an owner rule: the same `payload_revision`
means the same content. A replayed page and a no-change poll therefore leave
item and dirty-source rows untouched; the poll writes only the peer's cursor
row (the generation and the heartbeat). The cursor still only moves forward.

An owner rejects a delta cursor that carries no `policy_digest`, or one that
differs from the current scope, with `410 full_sync_required`, because such a
cursor cannot prove its scope is unchanged. The receiver then runs a full
reconciliation.

### Catalog summaries (`crate.federation.summary/1`)

An owner publishes one Bloom summary per permission scope so a peer can skip
live search fan-out to owners that cannot match. The summary is built by a
worker task (`federation_build_catalog_summaries`); a request never builds it.

`GET /api/federation/v1/catalog/summary` is a signed node request authorised by
the existing `catalog.search` grant and advertised as the `catalog.summary`
capability. It serves the summary of the caller's own search scope; two peers
with different scopes get different filters, and a denied entity contributes no
bits to a restricted peer's filter.

- `200`: `{"contract", "etag", "source_sequence", "built_at", "params",
"bloom", "artist_album_counts"}` with a quoted `ETag` header. `bloom` is the
  base64 filter, `params` holds `m` and `k`, `artist_album_counts` maps hashed
  artist keys to album counts. No names or query text are stored.
- `304`: `If-None-Match` carries the current etag (bare or quoted). The body is
  empty and the `ETag` header is repeated.
- `403`: the peer has no `catalog.search` grant, search is disabled for the
  scope, or an active role or subject grant permits `catalog.search` for some
  of the peer's users. Such a grant can give those users more than the
  node-level scope a summary is built from, so no summary is offered and the
  peer is always asked.
- `404` `{"code": "summary_pending"}`: no summary is built yet. The request
  enqueues a deduplicated build and the peer retries later.

Every `GET /api/federation/v1/catalog/delta` page carries
`"summary": {"contract", "etag", "source_sequence"}` when the peer may search
and a summary exists for its scope; otherwise the key is absent. A peer
compares the etag with its stored copy and fetches the summary only when it
differs.

Tokenizer `fts-simple-v2`: lowercase `[^\W_]+` tokens (letters and digits;
underscores split words, as in PostgreSQL's `simple` parser) of artist, album
and track names. Each token is inserted whole, plus its prefixes of length 3 up
to the token length minus one. Probe rule: drop query tokens shorter than 3
characters, probe the other tokens whole and the last token as a prefix; a
query with no probe left is not routable and must fan out. Receivers reject a
summary whose `params` do not name this tokenizer, `hash: "blake2b-128-km"` and
`min_prefix: 3`, or whose sizes are out of bounds (`1 <= k <= 32`,
`64 <= m <= 67,108,864` bits with a bloom of exactly `ceil(m/8)` bytes, at most
200,000 artist counts keyed by 16 lowercase hex characters, non-negative
integer counts and `source_sequence`).

Guarantee. A word-prefix query over the owner's FTS tokens is never routed away
from a peer while the receiver holds a fresh summary of that peer, and the
filter targets a 1 % false-positive rate. "Fresh" has two parts:

- Content lag: the owner rebuilds summaries every 300 s, and the receiver
  learns of a new etag on its next delta sync (every 120 s) or summary poll
  (every 900 s). Content added on the owner within that window can be missed
  by routing until the new summary arrives; the local results and other peers
  are unaffected.
- Maximum age: a stored summary routes only while it was fetched or confirmed
  within the last 1800 s (twice the poll). A `304`, or a delta page announcing
  the same etag, confirms it. Older rows are ignored and the peer is asked.

The receiver deletes its stored summary of a peer when the peer answers `403`,
any `404` (including `summary_pending`), or a summary it cannot accept (unknown
contract or tokenizer, malformed or out-of-bounds fields). Network errors, `429`
and `5xx` keep the row, which then ages out. An older summary (lower
`source_sequence`) never replaces a newer one.

Known gaps, each one a routing miss, never a wrong result:

- Mid-word queries ("ivision" for "Division") are not covered; the owner's FTS
  does not match them either, but its fuzzy fallback can.
- Locale casing: Python lowercases `İ` to `i` plus a combining dot, which
  splits the word (`İstanbul` gives `i`, `stanbul`); PostgreSQL gives
  `istanbul`. A query for "istanbul" can be routed away from a peer that has
  "İstanbul".

Names PostgreSQL keeps as one file or host lexeme, such as `AC/DC` (`ac/dc`)
or `R.E.M.` (`r.e.m`), are not a routing gap: the receiver splits them into
words and inserts each whole, and the owner's FTS only matches them by a prefix
of the first word, which the filter holds. They can only make a peer be asked
for a later word ("dc") that its FTS does not match, a false positive.

`tests/test_federation_summary_bloom.py::test_tokens_agree_with_postgres_simple_parser`
pins the agreement with PostgreSQL for the other names, and
`test_wire_format_golden_vector` pins the filter bytes.

Size: for the production-sized reference catalogue the filter is 185,204 bytes
(about 181 KiB) raw and 246,940 bytes (about 241 KiB, 247 kB) as base64 in the
JSON body, plus the artist counts. See [Federation capacity](federation-capacity.md).

### Integrity by bucket digests (FED7)

Deltas replay the owner's change feed, so a replica that missed or mis-applied a
change stays wrong until that row changes again. FED7 lets a receiver compare its
live replica with the owner's catalogue through small digests and repair only the
buckets that differ. The contract string is `crate.federation.integrity/1` and the
capability is `catalog.integrity`, authorised by the existing `catalog.sync` grant.
Changes stay additive, so older peers simply do not have the routes.

**Routes.** Both are signed `GET` requests.

| Route                                                                   | Answers                                                                                                                                                                                                                                                                                                                                                                                      |
| ----------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/api/federation/v1/catalog/integrity`                                  | `200` the digest set: `contract`, `scope_digest`, `watermark`, `built_at`, `total_items`, `prefix_lens`, `buckets` (bucket id to digest) and `outbox_pending` (P9 below). `404 integrity_pending` when no set built in the last hour exists yet; the request stamps `requested_at` and queues one deduplicated build. `403` without the `catalog.sync` grant.                                |
| `/api/federation/v1/catalog/integrity/buckets?scope_digest=...&ids=a,b` | `200` per bucket, its `digest` and live `items`, all read at one snapshot with its `watermark`. `400 missing_scope_digest` without `scope_digest`, `400 invalid_bucket_ids` for malformed, duplicated or more than 16 ids. `410 integrity_scope_changed` when the sharing scope no longer matches `scope_digest`. `413 bucket_response_too_large` above 4096 items. `403` without the grant. |

A request never builds a digest set (H4). Only the maintenance worker builds one,
on demand, and the route serves sets built in the last hour (`DIGEST_SET_MAX_AGE`).
There is no scheduled build.

**Fingerprint (H1).** The digest covers one fingerprint per live row: `entity_type`,
`remote_entity_uid`, `title`, `artist`, `album`, `year`, `track_number` and
`disc_number`, joined with `\x1f` and hashed with SHA-256 (the first
`LINE_DIGEST_BYTES = 16` bytes are kept). It deliberately excludes
`remote_revision`, which differs between the delta path (`sha256:<payload hash>`)
and manifest or snapshot imports (the owner's `updated_at`), and
`duration_seconds`, which PostgreSQL rounds on the delta path and the manifest
normaliser truncates. Drift in quality, analysis, genres or artwork is therefore
not detected here; the change feed stays responsible for those fields. Tombstoned
rows are not part of either side.

**Buckets.** Rows are grouped by `entity_type` and the leading hex characters of
their uid. The prefix length per type is the smallest `L` in `1..MAX_PREFIX_LEN`
(4) with `count <= BUCKET_TARGET_ITEMS * 16**L` (128 items per bucket as the
target). A bucket digest is the first `BUCKET_DIGEST_HEX = 32` hex characters of
the SHA-256 over its line digests in strict `(entity_type, uid)` byte order.
`prefix_lens` tells the receiver which lengths to digest with.

**Receiver schedule and statuses.** After a delta sync that has caught up (the last
page had no `has_more`) and whose `integrity_next_at` is due (or empty and inside
the peer's first-check window, P11 below), the receiver runs the check and stores the result in `federation_catalog_cursors.integrity_json`
and the next due time in `integrity_next_at`.

| Status               | Meaning                                                                                                                                                                                                             | Next check |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------- |
| `completed`          | Compared, differing buckets repaired                                                                                                                                                                                | 24 h       |
| `unsupported`        | The owner has no integrity routes (404, 405, 401, 403, or an unknown contract)                                                                                                                                      | 24 h       |
| `full_repair_queued` | More than 256 buckets differ with the cursor at the set's watermark, or the P8 escalation; one `federation_sync_catalog` with `force_full` was queued                                                               | 24 h       |
| `pending`            | The owner has no fresh set yet, the check was stopped, or more than 256 buckets differ while the replica is ahead of the set (`ahead_of_digest_set`, P7) or the owner's publisher lags (`owner_outbox_pending`, P9) | 10 min     |
| `behind`             | The receiver's `last_applied_cursor` is below the set's watermark                                                                                                                                                   | 10 min     |
| `scope_changed`      | The owner answered `410` between the set and a bucket fetch                                                                                                                                                         | 10 min     |
| `stale`              | A repair chunk was refused because the cursor moved past the bucket response's watermark or a session is mid-bootstrap (P10)                                                                                        | 10 min     |
| `failed`             | Network error, malformed answer (including a `prefix_lens` value outside 1..4, `invalid_prefix_lens`) or any other error                                                                                            | 1 h        |

Rules that shape the schedule:

- **H2, integrity never revokes.** A `401` or `403` from the integrity routes means
  `unsupported` and never revokes the lease. FED4 reserves revocation for delta and
  manifest.
- **H3, repair never moves the cursor.** Repair writes are fenced like every
  receiver write and never touch `cursor`, `last_applied_cursor` or
  `snapshot_cursor`. A chunk is refused (`stale`) when `last_applied_cursor` is above
  the watermark of the owner's bucket response. The deltas that follow correct
  anything in between, because they replay in commit order, and a repair never
  regresses a row newer than its bucket response.
- **H5, massive divergence goes to bootstrap.** More than
  `INTEGRITY_MAX_REPAIR_BUCKETS = 256` differing buckets queues one
  `federation_sync_catalog` task with `force_full` for that peer, which tries the
  snapshot first. No bucket is fetched.
- **P7, a replica ahead of the set is not bootstrapped.** When more than 256 buckets
  differ but `last_applied_cursor` is above the set's watermark `W`, the owner's
  changes after `W` count as mismatches even though the replica is correct. The
  check records `pending` and retries in 10 minutes against a fresher set (at most
  one hour old) instead of queueing `force_full`. `force_full` is queued only when
  the cap is exceeded with the cursor at `W`, or by the P8 escalation.
- **P8, persistent over-cap waits escalate.** `integrity_json` keeps
  `overcap_pending`, the number of consecutive over-cap `pending` results seen on
  different set watermarks, and `overcap_watermark`, the last one. The same set
  seen again does not advance the counter; a check that compared nothing (the next
  set still building, `behind`, a transport error) keeps it; any other result drops
  it. The third such result queues `force_full` anyway and records
  `full_repair_queued` with `escalated: true`: a replica that stays over the cap
  across fresh sets is probably broken. A busy owner's healthy replica can therefore
  bootstrap after about three set generations of sustained churn above 256 buckets.
- **P9, a stalled owner publisher is waited out.** Library transactions stage
  change intents in `federation_catalog_change_outbox`; the publisher gives them a
  sequence later. The builder records, in the snapshot it digests, whether that
  outbox held unpublished intents and the set route serves it as the additive
  boolean `outbox_pending` (the contract string is unchanged; older receivers ignore
  it). Those changes are in the digests but beyond `W`, so when the cap is exceeded
  and `outbox_pending` is true the receiver records `pending`
  (`owner_outbox_pending`) instead of queueing `force_full`. It counts toward P8.
- **P10, repair refuses mid-session.** Right after the fence, the repair transaction
  refuses with no writes when the locked `cursor` is not an opaque delta cursor
  (a manifest or snapshot partial checkpoint). The check records it as `stale`.
- **P11, first checks are spread.** A peer never checked (`integrity_next_at` empty)
  is due only inside a 12-hour window that opens each UTC day at a deterministic
  offset in `[0, 24 h)`, hashed from the peer's node uid salted with the checking
  node's uid. Receivers therefore do not all check at once after an upgrade; the
  first check waits at most a day.
- **The check runs only in the caught-up delta branch.** Integrity repair re-stamps
  rows with its own sync-session uid, so it must never run in the middle of a
  manifest or snapshot session: a later `tombstone_catalog_items_missing_from_session`
  could then tombstone live rows. A sync that bootstraps, resumes a partial
  checkpoint or stops on `max_pages` runs no check.
- **A check never fails the sync.** `CatalogSyncFenced` propagates and records
  nothing. Any other error is logged, recorded as `failed` and leaves the sync's
  status and the peer's backoff untouched. The sync result gains
  `integrity: {status, mismatched, repaired}` and the delta result gains
  `caught_up`.

**Measured cost.** The opt-in capacity profile
(`CRATE_FEDERATION_SNAPSHOT_CAPACITY=1`, 1,050 artists, 11,000 albums, 140,000
tracks, 152,050 items, owner and replica in one PostgreSQL) reports:

| Measure                                                      | Value                         |
| ------------------------------------------------------------ | ----------------------------- |
| `digest_build_s`, the owner's `build_catalog_digest_set`     | 3.8 s                         |
| `local_digest_s`, the receiver's `local_bucket_digests`      | 4.3 s                         |
| `digest_set_bytes`, the serialised `/catalog/integrity` body | 205,289 bytes (4,368 buckets) |

For comparison the same run took 5.9 s to generate the snapshot and 18.8 s to
import it. The digests of the owner and the snapshot-imported replica matched
bucket for bucket. The build runs on the maintenance worker at most once an hour
per requested scope, and the check reads the replica once per day per peer.

## Playback relay

The consumer asks the owner for a short-lived, subject-bound remote stream
authorization and exposes a separate opaque local relay ticket. The browser
uses the local path only. Traefik routes eligible stream paths to Go readplane;
the relay forwards only allowed Range/cache validators and selected response
metadata. It never forwards cookies, browser authorization, peer URLs or owner
tickets.

The owner remains authoritative for quota, byte reservation, entity constraints,
policy revision and revocation. Playback preparation is advisory and must not
reserve a stream or transfer media.

### Bounded playback preparation

`POST /api/federation/v1/playback/prepare` is an advisory, signed owner request
for one or two owner-local track entity UIDs. It requires the same stream grants
and entity allowlist as a transcoded stream, plus a user assertion with purpose
`stream.prepare`. It does not create a ticket, playback session, stream URL,
byte reservation or media transfer.

The owner reports only `ready`, `preparing`, `unavailable` or `rate_limited`.
Ready variants consume no reservation. New speculative work has four live reservations per peer and twenty per owner, atomically tracked in Redis by variant cache key. Active playback remains higher priority and serves the original source when the prepared variant is not ready.

## Compatibility and errors

Protocol version and advertised capability negotiate the allowed contract; a
software version string is not a capability. Authentication, replay, unsafe
URL, grant and cursor failures are terminal unless the API explicitly documents
a recovery action. Network failures use bounded backoff and incomplete search
must be reported as partial rather than cached as complete.

See [Federation overview](federation-overview.md) for the model and
[Production acceptance](federation-production-acceptance.md) for the conditions
under which a network-facing deployment may rely on it.
