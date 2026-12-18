# Facet listening: rollups, listening line and near what you hear (phase 3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cross the facet pages and the Home rail with the user's listening history: two per-user rollups (`user_scene_stats`, `user_label_stats`), a one-line "Your listening" summary with an All / Heard / New to you artist filter on genre, scene and label pages, and a Home rail that ranks from the rollups and adds "near what you hear" scenes.

**Architecture:** The existing projection job (`user_listening_projections.py`) builds the two rollups from the just-rebuilt `user_artist_stats` of each window, through one materialized artist-to-entity membership per refresh (the assignment views cannot use an index on the entity id, so they are read once per kind, not once per window). A per-user API (`/api/me/facets/...`) serves the summary and the filtered artist list; scenes and labels read the rollups, genres join members with `user_artist_stats` per request. Home swaps its phase 2 ranking for the rollups (falling back to the phase 2 weighting for users without rollup rows) and appends adjacent scenes.

**Tech Stack:** PostgreSQL (migration + schema section), FastAPI, pytest (`pg_db`), React 19, Vitest, i18n (7 catalogs), Playwright review specs.

**Spec:** `docs/plans/2026-12-11-listen-facet-pages-design.md` sections 6.1 to 6.4 and 8. Phase 2 plan: `2026-12-16-listen-facet-pages-phase2-plan.md`.

## Global Constraints

- Branch `feat/listen-facet-listening`, worktree `/home/diego/Code/Ninja/crate-agents/facet-listening`, stacked on `feat/listen-facet-map` (PR #522). One PR; base `feat/listen-facet-map`. No push, PR or merge without Diego asking.
- All SQL stays in `app/crate/db/`; reads use `read_scope()` with `session=` passed down; batch with `ANY(:ids)`; never COUNT/SUM/AVG over `library_tracks` in a request; never build snapshots in a request.
- Projections: the incremental path and the full rebuild change together, and a test compares them (`test_incremental_refresh_matches_a_full_rebuild`, `_TABLES` in `test_user_listening_projections.py`).
- Migrations (`app/crate/db/AGENTS.md`): next id is head + 1 (head on this branch is `184`, so `185`), raw SQL through `op.execute`, idempotent DDL, feature DDL in `schema_sections/<feature>_v185.py` called from both `upgrade()` and `schema_bootstrap.py`; shipped migrations are immutable; new indexes on large tables `CREATE INDEX CONCURRENTLY`. `origin/main` may take 184/185 first: the renumber list is the migration file, its section file and function, `schema_bootstrap.py`, `tests/test_crate_schema_definition.py` (`test_crate_migration_follows_the_current_main_head`) and the per-feature migration test.
  - Stack renumber (2026-12-18): the rollup shipped on this branch as `185` and is now `190_user_facet_stats` (`down_revision = "189"`), section `activity_v190.py` with `create_/drop_user_facet_stats_v190_schema`. `main` took 184-188 (federation) and entity covers became 189. The steps below keep the ids they were written with except where they name files and functions.
- Privacy (spec 6.4): per-user numbers never enter public or federated payloads or any `/api/scenes`, `/api/labels`, `/api/catalog` response; new tables use `user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE` (account erasure is FK cascade; there is no table list to update); per-user endpoints live under `/api/me` and are never cached publicly.
- No emojis in UI text. i18n: 7 catalogs (en, es, fr, de, it, ca, eu), flat dotted keys, ICU plurals; after editing run `node scripts/i18n-check.mjs --write-metadata` then `npm run i18n:check` from `app/listen`. Prettier 3.1.0 only. New glyphs use Solar via `@crate/ui/icons`. Listen-local components need no showcase catalogue entry; extend the existing reviews and run `npm run design-system:showcase:check`.
- Backend tests from `app/`: `PYTHONPATH=/home/diego/Code/Ninja/crate/.venv/lib/python3.13/site-packages:. /home/diego/.local/bin/python3.13 -m pytest <files> -q -p no:cacheprovider`; ruff via `/home/diego/Code/Ninja/crate/.venv/bin/ruff`. Scoped tests while iterating; one full validation at the end. The committed visual PNG baselines come only from the `update-listen-visual` CI job.

## Decisions to confirm (the recommended default is what the tasks implement)

1. **Rollup key and columns.** `user_scene_stats` / `user_label_stats`: `(user_id, stat_window, scene_id | label_id)` primary key with `ON DELETE CASCADE` to the entity table, plus the `user_genre_stats` metric columns and one extra column, `artist_count` (distinct heard artists), because "X of Y artists heard" cannot be answered from plays alone. Keyed by entity id (not slug) so renames and merges leave no stale rows.
2. **Source of membership.** The assignment views (stored rows + tag-derived + catalog), not only `artist_scenes` / `artist_labels`, so the numbers agree with the page's artist count (the spec text says tables; this follows what the page shows).
3. **Genres get no rollup.** `user_genre_stats` is keyed by raw tag strings, not canonical slugs. Genre summaries are computed per request from the genre's members and `user_artist_stats`.
4. **Windows.** The line shows the 90-day window (plays and heard artists); "new to you" means never heard (all-time). The rollups keep all seven windows like the other stats tables.
5. **Filter is server-side.** `GET /api/me/facets/{kind}/{slug}/artists?filter=heard|new` returns the same artist shape as the members list, because the pages load only 50 members. "All" keeps using the already loaded members.
6. **Backfill.** Existing users get rollup rows through a versioned state check in the projection state plus the existing sweep (a bounded number of users per sweep). Until a user has rows, Home falls back to the phase 2 weighting.
7. **Near what you hear.** Scenes only (spec 6.3), through `broader`, `narrower` and shared `scene_labels` anchors, minus heard scenes, ranked by artists shared with the user's heard artists; tiles carry `reason: "near"`.
8. **Facet mix link** stays deferred. Migration id `185` is renumbered when this stack retargets to `main` (done: final id `190`).

## Review Focus

- A user with no plays in a facet: no listening line, no filter control, summary returns zeros without error.
- A user whose plays came from artists missing in `library_artists`: they drop out of the rollups (the name bridge); counts never exceed the member total.
- An artist in several scenes counts once per scene; the sum over scenes exceeds total plays (not a bug, do not "fix" it).
- Rollup refresh cost: at most 2 view reads per refresh (one per kind), not 14; measured, not assumed.
- Incremental refresh equals full rebuild for the new tables, including a track removed from the library.
- A scene deleted or merged: its rollup rows disappear (FK cascade); the Home rail never shows a vanished entity.
- Public payloads (`/api/scenes/*`, `/api/labels/*`, Explore bundle, Home tiles' catalog fields) contain no per-user numbers; the summary endpoint requires auth.
- A stale summary after plays: the listening line refreshes on the `history` cache scope.

---

### Task 1: Schema, migration and the two rollups

**Files:**

- Create: `app/crate/db/schema_sections/activity_v190.py`, `app/crate/db/migrations/versions/190_user_facet_stats.py` (drafted as `activity_v185.py` / `185_user_facet_stats.py`)
- Modify: `app/crate/db/schema_bootstrap.py`, `app/crate/db/jobs/user_listening_projections.py`, `app/tests/test_crate_schema_definition.py`, `app/tests/test_entity_covers_migration.py` (relax the bootstrap-tail assertion to `all(... in ...)` as the v183 test does)
- Test: `app/tests/test_user_facet_stats_migration.py` (new), `app/tests/test_user_listening_projections.py`

**Interfaces:**

- Produces tables `user_scene_stats(user_id, stat_window, scene_id, play_count, complete_play_count, minutes_listened, first_played_at, last_played_at, artist_count)` and `user_label_stats(... label_id ...)`, primary key `(user_id, stat_window, scene_id|label_id)`, index `(user_id, stat_window, play_count DESC)`.
- Produces `create_user_facet_stats_v190_schema(cur)` / `drop_user_facet_stats_v190_schema(cur)` (drafted with the `_v185_` suffix).
- Changes `_rebuild_window_stats` in `user_listening_projections.py`: after the artist table of a window is rebuilt, also fill both facet tables from that window's `user_artist_stats`.

- [ ] **Step 1: Failing tests.** Migration test (replay against the section, bootstrap tail, downgrade; model on `test_listening_projection_migrations.py`). Projection tests: add both tables to `_TABLES` so `test_incremental_refresh_matches_a_full_rebuild` covers them; `test_scene_rollup_counts_plays_and_distinct_artists_per_window` (two artists in one scene, one in two scenes, one outside `library_artists`); `test_label_rollup_uses_the_label_view_branches`; `test_rollup_rows_vanish_when_the_entity_is_deleted`; `test_removed_track_updates_the_facet_rollups`. Create scenes/labels and memberships with `create_entity` / `assign_artist` from `crate.db.repositories.entities`; plays with `seed_listening_history`.
- [ ] **Step 2: Run to confirm failure.**
- [ ] **Step 3: Implement the DDL** (idempotent, `CREATE TABLE IF NOT EXISTS`) and the migration `185` (`down_revision = "184"`; final id `190`, `down_revision = "189"`), wired into `schema_bootstrap.py`, and update the schema-head test to `185`.
- [ ] **Step 4: Implement the rollup SQL.** Once per refresh, materialize the user's membership: heard artist ids from the all-time `user_artist_stats` joined by exact name to `library_artists`, then one read of `artist_scene_assignments` and one of `artist_label_assignments` restricted with `artist_id = ANY(:ids)` into temp tables (`ON COMMIT DROP`) or a MATERIALIZED CTE reused by every window; per window aggregate `user_artist_stats` of that window joined to the membership, `SUM` the metric columns, `COUNT(DISTINCT artist)` into `artist_count`. Mind the literal-brace escaping of `insert_sql.format(...)`. If the planner does not push `artist_id = ANY` through the view, keep the temp-table approach.
- [ ] **Step 5: Measure.** Run `CRATE_STATS_BENCH=1 pytest tests/test_stats_projection_bench.py -s` before and after (extend the bench library with scenes and labels if cheap) and record both numbers in the task report; note that production-size `EXPLAIN ANALYZE` is a PR item (`TEST_GAP:` comment in the module).
- [ ] **Step 6: Run** the migration, projection, entity and schema tests; ruff.
- [ ] **Step 7: Commit** `feat(db): scene and label listening rollups`.

### Task 2: Backfill for existing users

**Files:**

- Modify: `app/crate/db/jobs/user_listening_projections.py` (`user_listening_projections_pending`, state), the projection state table's schema section (in the same migration `185`, final id `190`, if a column is needed), `app/crate/worker_handlers/analysis.py` (`schedule_dirty_listening_refreshes` sweep)
- Test: `app/tests/test_user_listening_projections.py`, a sweep test next to the existing `schedule_dirty_listening_refreshes` tests

**Interfaces:**

- Produces `FACET_STATS_VERSION = 1` and a persisted per-user marker (version column on the existing projection state row, added in migration 185, final id 190, idempotently); `user_listening_projections_pending(user_id)` is true when the marker is below the constant; a successful refresh sets it. The sweep queues at most `FACET_BACKFILL_PER_SWEEP = 25` such users per 300 s run through the existing `refresh_user_listening_stats` task dedup key.

- [ ] **Step 1: Failing tests**: `test_user_without_facet_marker_is_pending`, `test_refresh_sets_the_marker_and_clears_pending`, `test_sweep_queues_at_most_the_backfill_batch`, `test_new_user_without_plays_is_not_swept` (no events, nothing to build).
- [ ] **Step 2: Implement, run, ruff.** First read the projection state table and the timezone-state path so the marker reuses it; if there is no per-user state row to extend, say so in the report and use a small dedicated column on the user stats state instead.
- [ ] **Step 3: Commit** `feat(db): backfill facet rollups for existing users`.

### Task 3: Facet summary and filtered artists queries

**Files:**

- Create: `app/crate/db/queries/user_facet_summary.py`
- Test: `app/tests/test_user_facet_summary.py`

**Interfaces:**

- Produces:
  - `get_user_facet_summary(user_id: int, kind: Literal["genre","scene","label"], slug: str, *, session=None) -> dict | None` returning `{"kind","slug","window":"90d","plays":int,"heard_artists":int,"total_artists":int,"new_artists":int,"last_played_at":str|None}`; `None` when the facet does not exist. Scenes and labels: plays and heard from the 90d rollup row, `new_artists = total - heard_all_time` with heard all-time from the all-time rollup row, `total_artists` from `summarize_related_entities`. Genres: members from the genre membership helper (`_genre_target_cte` in `genres_library_detail.py`, canonical or raw slug as the genre page resolves it) joined by exact name to `user_artist_stats` 90d and all_time with `ANY(:names)`.
  - `list_user_facet_artists(user_id, kind, slug, filter: Literal["heard","new"], *, limit: int = 50, session=None) -> list[dict] | None` returning the same artist dicts as the members list (reuse `list_entity_members` ordering/shape for scene and label; the genre artist shape the genre page uses), restricted to heard-all-time or never-heard members.
- Consumes: Task 1 tables, `summarize_related_entities`, `list_entity_members`.

- [ ] **Step 1: Failing tests** (`pg_db`, real rollups through `refresh_user_listening_aggregates`): `test_summary_of_an_unplayed_scene_is_zero_with_total`, `test_summary_counts_heard_new_and_plays_for_a_scene`, `test_label_summary_matches_label_members`, `test_genre_summary_joins_members_with_artist_stats`, `test_unknown_facet_returns_none`, `test_heard_filter_lists_only_played_members_in_member_order`, `test_new_filter_excludes_played_members`, `test_summary_is_scoped_to_the_user` (another user's plays never leak), `test_new_plus_heard_never_exceeds_total`.
- [ ] **Step 2: Implement; run; ruff.** Slug resolution (alias to canonical) goes through the same `_find(kind)` the entity routes use.
- [ ] **Step 3: Commit** `feat(db): per-user facet summary and heard/new artist lists`.

### Task 4: `/api/me/facets` endpoints

**Files:**

- Create: `app/crate/api/me_facets.py` and its schemas in `app/crate/api/schemas/me.py` (or a new `schemas/me_facets.py`)
- Modify: `app/crate/api/__init__.py` (router registration), `app/crate/api/openapi.py` (auth prefix if `/api/me` is not already covered)
- Test: `app/tests/test_me_facets_api.py` (use the `test_app`/`api_client` patterns of `test_api.py`)

**Interfaces:**

- Produces `GET /api/me/facets/{kind}/{slug}/summary` -> `FacetSummaryResponse(kind, slug, window, plays, heard_artists, total_artists, new_artists, last_played_at)` and `GET /api/me/facets/{kind}/{slug}/artists?filter=heard|new&limit=` -> `list[...]` of the members-list artist shape; `kind` is one of `genre|scene|label` (422 otherwise), 404 for an unknown facet, 401 without a session; permission `library.view` through `require_permission` like the entity reads; handlers are sync `def`; `response_model` and `responses=_ME_RESPONSES` conventions of `me.py`; no `Cache-Control` public headers.

- [ ] **Step 1: Failing tests**: auth required (401), unknown kind 422, unknown slug 404, summary payload shape, artists filter validation, limit bounds, `test_openapi_contract` includes the routes, and the response never includes other users' data.
- [ ] **Step 2: Implement, run `test_openapi_contract.py`, ruff.**
- [ ] **Step 3: Commit** `feat(api): per-user facet summary and artist filters`.

### Task 5: Home rail from the rollups, plus near what you hear

**Files:**

- Modify: `app/crate/db/home_facet_map.py`, `app/crate/db/home_personalized_discovery.py` (pass `user_id`), `app/crate/api/schemas/browse.py` (`EntityTileResponse.reason: Literal["heard","near"] = "heard"`)
- Create: `app/crate/db/queries/near_scenes.py`
- Test: `app/tests/test_home_facet_map.py`, `app/tests/test_near_scenes.py`

**Interfaces:**

- Produces `near_scenes(heard_scene_ids: Sequence[int], *, limit: int = 8, session=None) -> list[dict]` returning `[{"scene_id", "slug", "shared_artists"}]`: candidates are the broader scene of each heard scene, the narrower scenes, siblings under the same `broader_id`, and scenes sharing a `scene_labels` anchor; excluded: heard scenes and unreviewed scenes; ranked by `count(DISTINCT artist)` shared with the artists of the heard scenes (one MATERIALIZED membership read, like `summarize_related_entities`), then name.
- Changes: `build_facet_map(context, *, user_id: int, per_kind: int = 8, session=None)`: for scenes and labels read the 90d rows of `user_scene_stats` / `user_label_stats` ordered by `play_count DESC, last_played_at DESC` and resolve them through `entity_tiles`; when the user has no rollup rows for a kind keep the phase 2 weighting for that kind; genres unchanged; append `near_scenes` after the heard scenes (tiles carry `reason: "near"`, at most `per_kind` scenes in total); interleave order unchanged.

- [ ] **Step 1: Failing tests**: `test_heard_scenes_rank_by_rollup_plays`, `test_user_without_rollup_rows_keeps_the_phase2_ranking`, `test_near_scenes_exclude_heard_and_unreviewed`, `test_near_scenes_rank_by_shared_artists`, `test_near_scenes_use_label_anchors`, `test_near_tiles_carry_reason_near_and_no_numbers`, `test_failure_in_near_scenes_keeps_the_heard_tiles`. `near_scenes` gets pg_db tests with a small scene tree.
- [ ] **Step 2: Implement, run `test_home_facet_map.py`, home surface tests and `test_openapi_contract.py`, ruff.**
- [ ] **Step 3: Commit** `feat(home): rank the facet map from rollups and add near scenes`.

### Task 6: Listen — listening line, filter and Home near tiles

**Files:**

- Create: `app/listen/src/components/facet/FacetListeningLine.tsx` (+ test), `app/listen/src/components/facet/use-facet-summary.ts` (+ test), `app/listen/src/components/facet/use-facet-artists.ts` (+ test)
- Modify: `app/listen/src/components/facet/FacetPage.tsx` (line after the pills, filter control beside the artist `SectionHeader`), the genre page (`components/explore/GenreDetailSections.tsx` or `GenreDetailContent`: line under `GenreHero`, filter on `ArtistsSection`), `app/listen/src/lib/cache.ts` (`/api/me/facets` -> scope `history`) and `lib/cache.test.ts`, `components/facet/facet-types.ts` (`FacetTileData.reason?`), `FacetTile.tsx` / `HomeFacetMap.tsx` (kicker for `reason: "near"`), i18n catalogs + metadata
- Test: the new tests above plus `FacetPage` and genre page tests

**Interfaces:**

- Consumes the Task 4 endpoints. `useFacetSummary(kind, slug)` -> `{summary | null, loading}` through `useApi("/api/me/facets/${kind}/${encoded slug}/summary")` (single encode). `useFacetArtists(kind, slug, filter)` fetches `/artists?filter=` only when `filter !== "all"`.
- `FacetListeningLine({ summary })` renders one line: "Your listening · 90 days, N plays, X of Y artists heard, Z new to you" with a small bar (CSS width, heard / total) and returns `null` when `plays === 0 && heard_artists === 0`. i18n keys `facet.listening.{line,heard,new,bar}` with ICU plurals; filter chips `facet.filter.{all,heard,new}`; `home.facetMap.near`. Filter control: `SegmentedControl` All / Heard / New to you, shown only when the summary has plays; "New to you" is hidden when `new_artists === 0`.

- [ ] **Step 1: Failing tests**: line renders the translated plurals and the bar width; hidden at zero plays; summary URL single-encoded; the cache scope pin; filter switches the list to the filtered fetch and back to the loaded members; filter control hidden without plays; empty filtered result shows the existing empty copy; near tile shows the near kicker; genre page shows the line under the hero.
- [ ] **Step 2: Implement; i18n in 7 catalogs; run `npx vitest run src/components/facet src/components/explore src/components/home src/lib/cache.test.ts src/i18n`, typecheck, lint, Prettier 3.1.0.**
- [ ] **Step 3: Commit** `feat(listen): your listening line and heard/new filter on facet pages`.

### Task 7: Showcase, fixtures, docs and full validation

**Files:**

- Modify: `tools/crate-ui-showcase/reviews/FacetPageReview.tsx` and `facet-pages-review.spec.ts` (listening line, filter, zero-plays state), `reviews/HomeLibraryReview.tsx` (near tile), `tests/listen-visual/fixtures.ts`, `docs/plans/2026-12-11-listen-facet-pages-design.md` (status, sections 6 and 8 as implemented, decisions above), `docs/technical/listening-stats-projections.md` (the two tables, the single-membership-read rule, the benchmark numbers from Task 1)

- [ ] **Step 1: Extend the reviews** (hand-mirrored with relative imports, as before); run both hosts at 375 and 1200.
- [ ] **Step 2: Fixtures** for the summary and near tiles so the Listen visual specs still pass; never regenerate PNGs.
- [ ] **Step 3: Docs.**
- [ ] **Step 4: Full validation once**: Listen vitest full, typecheck, lint, listen-desktop typecheck, `npm run i18n:check`, `npm run design-system:showcase:check`, backend pytest for every touched file plus `test_openapi_contract.py` and `test_crate_schema_definition.py`, ruff, Prettier 3.1.0 on changed files, the review specs, Go read plane tests, Listen visual smoke without `--update-snapshots` (known pre-existing: `design-system:storybook:typecheck`, Admin `admin-shell-review`, local `genre-default-dark` mismatch).
- [ ] **Step 5: Commit** `test/docs(listen): review the listening line and near tiles`.

## Self-review

- Spec 6.1 (rollups, same keys/windows, same job, name bridge): Tasks 1 and 2. 6.2 (line, All/Heard/New, summary endpoint): Tasks 3, 4, 6 (the endpoint path is the one in the spec, plus an artists variant the spec does not name; decision 5). 6.3 (top facets by plays, near what you hear): Task 5. 6.4 (privacy, erasure): Global Constraints and Task 1 FK cascade. Section 8 risk (rebuild cost): Task 1 steps 4 and 5.
- Type consistency: `EntityTileResponse.reason`/`FacetTileData.reason`, `get_user_facet_summary` keys equal `FacetSummaryResponse` fields, `near_scenes` output feeds `entity_tiles`, `FACET_STATS_VERSION` used only in Task 2.
- Risks: view read cost per refresh (Task 1 measures); genre slug resolution for the summary (Task 3 reuses the genre page's resolver, tested); migration number collisions with `main` (renumber list in Global Constraints).
