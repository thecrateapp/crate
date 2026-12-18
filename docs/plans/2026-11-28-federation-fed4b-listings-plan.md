# FED4b · Hide lease-invalid peers from canonical listings · Implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** when a replicated peer's metadata lease is revoked or expired (FED4), the canonical global catalogue stops listing entities whose only live sources belong to that peer — in global search (FastAPI and the Go read plane), browse, Subsonic and the genre snapshot — without deleting or tombstoning anything, and restores them when the lease is renewed.

**Architecture:** one per-process helper returns the set of hidden peers (one query on `federation_catalog_cursors`, memoised for 5 s). One SQL fragment builder turns it into a keep-predicate for a canonical entity: kept when it has a local source, or a live federated source whose peer is not hidden. When nothing is hidden (the normal state) the builder returns `TRUE`, so listings cost exactly what they cost today. Lease transitions (revoked, restored, and a new once-per-crossing `lease_expired`) emit `global_catalog.source.changed`, which now also refreshes the `global-catalog-genres` snapshot and purges the peer's `global_content_cache`.

**Tech Stack:** Python 3.13, SQLAlchemy `text()` on psycopg2, Dramatiq, PostgreSQL 15, Go (read plane, `pgx`). No new dependency.

**Spec:** `docs/plans/2026-11-10-federation-hybrid-design.md` FED-D6, FED-D7 ("once it expires, cached remote results are hidden but kept"), §7 (revocation; peer offline: visible as unavailable, nothing deleted). FED4 plan `docs/plans/2026-11-28-federation-fed4-deltas-leases-plan.md` (Review Focus 1: hidden "from the global catalogue") and its final review's OPEN-gap design.

## Decisions (confirm before execution)
1. **Scope = discovery listings.** Global search (documents + legacy, FastAPI and Go), genre list/detail and its snapshot, decade artists, artist/album page child lists, global radio, `browse_artist_filters`, `browse_media_mood`, and the Subsonic global listings. **Not** user-owned references (likes, playlists, crates, library, recent home items): FED-D6 keeps references; opening or playing them already fails closed (resolver `NoGlobalSource`, owner revalidation). Documented.
2. **Read-time filter, not stored state.** Stored counts (`source_count`, `has_local`, `has_remote`) and `global_catalog_search_documents` stay untouched (expiry hides, never deletes). Genre counts computed in listing queries apply the filter; `supporting_source_count` in entity genres may still include hidden sources (documented).
3. **Zero cost when nothing is hidden:** the fragment builder returns `TRUE` for an empty hidden set; queries that are module-level constants get a `{remote_visibility}` placeholder substituted per call.
4. **Expiry needs an event:** migration `172` adds `federation_catalog_cursors.lease_expiry_announced_at TIMESTAMPTZ`; the 120 s catalog sync run announces each crossing once (`reason="lease_expired"`), and a renewal resets the marker.
5. **Go read plane** filters its own search SQL the same way (it bypasses Python); no fallback to FastAPI.

## Global Constraints
- **Expiry hides, never deletes:** no new path tombstones/deletes `federation_catalog_items`, `global_catalog_sources` or canonical rows.
- **Keep-predicate (exact semantics):** an entity is visible iff `has_local` OR there exists a `global_catalog_sources` row for it with `source_kind = 'federated' AND source_deleted_at IS NULL AND NOT source_stale AND node_uid <> ALL(:hidden_peer_uids)`.
- **Hidden peers:** `node_uid` of cursors where NOT `lease_valid_sql(...)` (revoked, or expired). Live-only peers (no cursor row) are never hidden.
- **db layer** rules (`crate.db.queries|repositories|jobs.*`, `*, session=None`, `__all__`, `asyncio.to_thread` from async routes). No N+1. Privacy: no query text logged (FED-D16).
- **Migration** `172`, after `171`, wired only from its migration.
- **Go:** read plane rules in `app/readplane/AGENTS.md`; table-driven tests.
- **Branching:** `feat/fed4b-listings` from `integ/federation` (after the FED4 merge); merge locally into `integ/federation` at the end; no push.
- **Testing:** scoped tests per task; one full validation (backend suite + `go test ./...` in `app/readplane`) at the end.

## Review Focus
1. **A peer is revoked:** within one sync run its remote-only entities vanish from global search (FastAPI and Go), browse, Subsonic and the genre list; entities that also have a local or another visible peer's source stay. Pinned in Tasks 3-6.
2. **A lease merely expires (owner offline > 24 h):** the same entities vanish at the next sync run after expiry, and the genre snapshot is refreshed once. Pinned in Task 2 (`test_expiry_is_announced_once`).
3. **Regrant:** everything reappears; nothing had been deleted. Pinned in Task 3 (`test_regrant_restores_listing_without_reconcile`).
4. **Nothing hidden:** listings run exactly the pre-FED4b SQL (no anti-join). Pinned in Task 1 (`test_fragment_is_true_when_nothing_hidden`) and per entry point by asserting the rendered SQL.
5. **User references:** a liked track from a revoked peer stays in the user's likes; opening it is refused. Pinned in Task 4 (`test_user_references_stay_listed`).

---

### Task 1: Hidden peers and the visibility fragment
**Files:** Create `app/crate/db/queries/federation_visibility.py`; Test `app/tests/test_federation_visibility.py` (`pg_db`).
**Produces:**
- `hidden_peer_uids(*, session=None) -> frozenset[str]` — one query (`SELECT node_uid::text FROM federation_catalog_cursors c WHERE NOT <lease_valid_sql("c")>`), memoised per process for `HIDDEN_PEERS_TTL_S = 5`; `clear_hidden_peer_cache()` for tests and for the lease-transition hook.
- `remote_visibility_sql(*, entity_alias: str, uid_column: str, entity_type: str, hidden: frozenset[str]) -> str` — `"TRUE"` when `hidden` is empty; otherwise `({a}.has_local OR EXISTS (SELECT 1 FROM global_catalog_sources vis WHERE vis.entity_type = '{entity_type}' AND vis.global_entity_uid = {a}.{uid_column} AND vis.source_kind = 'federated' AND vis.source_deleted_at IS NULL AND NOT vis.source_stale AND vis.node_uid <> ALL(CAST(:hidden_peer_uids AS uuid[]))))`. Validate alias/column as identifiers and `entity_type` against `{"artist","album","track"}`.
- `visibility_params(hidden) -> dict` — `{}` when empty, else `{"hidden_peer_uids": sorted(hidden)}`.
- [ ] Step 1 tests: `test_hidden_peers_are_revoked_or_expired_only` (valid, NULL, revoked, expired, no-cursor peers), `test_fragment_is_true_when_nothing_hidden`, `test_fragment_keeps_local_and_other_peer_sources` (pg_db: entity with a hidden peer source only → filtered; + local → kept; + visible peer → kept), `test_identifiers_are_validated`, `test_memo_ttl` (inject clock).
- [ ] Step 2 run → fail; Step 3 implement; Step 4 green; Step 5 commit `feat(federation): hidden-peer set and canonical visibility fragment`.

### Task 2: Lease transitions refresh caches, and expiry gets an event
**Files:** Create `app/crate/db/schema_sections/federation_catalog_lease_expiry_v172.py`, `app/crate/db/migrations/versions/172_federation_lease_expiry_marker.py`; Modify `app/crate/db/repositories/federation_catalog.py` (renewal resets the marker; new `list_unannounced_expired_leases`, `mark_lease_expiry_announced`), `app/crate/worker_handlers/federation.py` (`_announce_catalog_access` also calls `invalidate_source_cache(node_uid)` on revocation and `clear_hidden_peer_cache()`; `_handle_catalog_sync` announces new expiries with `reason="lease_expired"`), `app/crate/projector.py` (`_projection_actions`: `global_catalog` events with reason in `{lease_revoked, lease_restored, lease_expired}` also run `refresh_global_catalog_genre_snapshots`), `app/tests/test_crate_schema_definition.py` (head 172).
**Tests:** `app/tests/test_federation_lease_expiry_events.py` (`pg_db`): `test_expiry_is_announced_once` (two sync runs after expiry → one event; renewal then a later expiry → announced again), `test_revocation_purges_content_cache`, `test_lease_events_refresh_genre_snapshot` (projector action list), migration up/down test.
- [ ] TDD steps as above; commit `feat(federation): announce lease expiry and refresh caches on lease transitions (migration 172)`.

### Task 3: Global search (FastAPI)
**Files:** Modify `app/crate/db/queries/global_catalog.py` (`search_global_catalog`: `_SEARCH_DOCUMENTS_SQL` `ranked` CTE filters `document` with the fragment (alias `document`, `global_entity_uid`, per `document.entity_type` — build one fragment per type and OR them, or join through the canonical table; pick the simplest that keeps one statement); legacy `_SEARCH_{ARTISTS,ALBUMS,TRACKS}_SQL` filter `a`/`t`; the tracks `preferred_quality` LATERAL skips sources of hidden peers).
**Tests:** extend `app/tests/test_global_catalog_search*.py` or new `app/tests/test_global_catalog_visibility.py` (`pg_db`): `test_search_hides_remote_only_entities_of_hidden_peers` (documents and legacy paths), `test_search_keeps_entities_with_other_sources`, `test_regrant_restores_listing_without_reconcile`, `test_search_sql_unchanged_when_nothing_hidden` (rendered SQL has no `hidden_peer_uids`).
- [ ] TDD; commit `feat(federation): global search hides peers without a valid lease`.

### Task 4: Browse listings and pages
**Files:** Modify `app/crate/db/queries/global_catalog.py` (genre list/detail SQL incl. their counts, `get_global_decade_artists`, artist/album page child lists, `_global_radio_tracks_sql`), `app/crate/db/queries/browse_artist_filters.py` (`_merge_remote_global_genres`), `app/crate/db/queries/browse_media_mood.py` (`_GLOBAL_MOOD_TRACKS_CTE` `remote_track_sources`).
**Tests:** `app/tests/test_global_catalog_visibility.py` (extend): one hidden/kept pair per function (parametrise where the fixtures allow), `test_genre_counts_exclude_hidden_only_entities`, `test_user_references_stay_listed` (a like/playlist entry of a hidden peer's track is still listed by the user library query; resolving it raises `NoGlobalSource`).
- [ ] TDD; commit `feat(federation): browse listings hide peers without a valid lease`.

### Task 5: Subsonic global listings
**Files:** Modify `app/crate/db/queries/subsonic_global.py` (`_AVAILABLE_SOURCE` and the two inline copies at ~63-71 and ~91-97).
**Tests:** extend the Subsonic global tests (grep `subsonic_global`): hidden/kept for artists, albums, tracks-by-genre and search.
- [ ] TDD; commit `feat(federation): Subsonic global listings hide peers without a valid lease`.

### Task 6: Go read plane search
**Files:** Modify `app/readplane/internal/catalog/global_store.go` (`GlobalSearch` documents path ~97 and `globalSearchLegacy` ~155, incl. its `source_health` and preferred-quality LATERAL); add a hidden-peer lookup with the same 5 s memo; Test: table-driven tests beside it (follow the package's existing DB-test pattern).
**Produces:** identical keep-predicate semantics to Task 1; empty hidden set → unchanged SQL.
- [ ] TDD (`cd app/readplane && go test ./internal/catalog/...`); commit `feat(readplane): global search hides peers without a valid lease`.

### Task 7: Docs, full validation, merge
- [ ] Replace the FED4 "known limitation" in `docs/technical/federation-protocol.md` with the behaviour (scope, user references, counts caveat, Go parity); upgrade doc: migration 172.
- [ ] Validation: pyright (known local noise only), ruff check/format, backend suite (same ignores as FED4), `cd app/readplane && go test ./...` (and `go vet`), scale.json, `viz.test.ts`.
- [ ] Merge locally into `integ/federation` (`--no-ff`), no push.
