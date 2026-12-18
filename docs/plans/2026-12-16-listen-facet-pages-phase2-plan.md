# Facet map: Home rail and Explore sections (phase 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put genres, scenes and labels into Home (one mixed "Your map" rail with kind chips and a see-all view) and Explore (a "Scenes" and a "Labels" section under the genre grid), and weight the facet mix seeds by plays.

**Architecture:** One tile payload shape `{kind, slug, name, artist_count, cover_url, top_artist_ids}` is produced by two backend helpers (`entity_tiles`, `genre_tiles`), carried in the per-user `home:discovery` snapshot (`facet_map`) and in the cached Explore bundle (`scenes`, `labels`), and drawn by one shared Listen tile, `FacetTile`, extracted from the phase 1 `ContextTile`. Home ranks the user's own facets from data the snapshot already loads (top artists weighted by 90-day plays); phase 3 later swaps that source for the `user_*_stats` rollups.

**Tech Stack:** FastAPI + SQLAlchemy text queries, pytest (`pg_db`), React 19 + Vitest + Testing Library, i18n (7 catalogs), Playwright review specs, the `tools/crate-ui-showcase` registry.

**Spec:** `docs/plans/2026-12-11-listen-facet-pages-design.md` (section 4; section 6.3 "near what you hear" stays in phase 3). Phase 1 plans: `2026-12-12-listen-facet-pages-phase1-plan.md`, `2026-12-14-listen-facet-pages-context-tiles-plan.md`.

## Global Constraints

- Branch `feat/listen-facet-map`, worktree `/home/diego/Code/Ninja/crate-agents/facet-map`, stacked on `feat/listen-facet-pages` (PR #520, itself on #513). One PR for phase 2, base `feat/listen-facet-pages`.
- All SQL stays in `app/crate/db/`; reads use `read_scope()` with `session=` passed down; batch with `ANY(:ids)`; never COUNT/SUM/AVG over `library_tracks` in a request; never build snapshots in a request.
- No emojis in UI text. Listen notifications use `notify`; new glyphs use Solar via `@crate/ui/icons`.
- i18n: 7 catalogs (en, es, fr, de, it, ca, eu), flat dotted keys, ICU plurals; after editing run `node scripts/i18n-check.mjs --write-metadata` then `npm run i18n:check` from `app/listen`. New strings that look English in other locales go in the english-fallback allowlists only when a true cognate.
- Prettier 3.1.0 only (`npx -y prettier@3.1.0`).
- Backend tests from `app/`: `PYTHONPATH=/home/diego/Code/Ninja/crate/.venv/lib/python3.13/site-packages:. /home/diego/.local/bin/python3.13 -m pytest <files> -q -p no:cacheprovider`; ruff via `../.venv/bin/ruff`.
- Shared visual components need a showcase entry; `FacetTile` is Listen-local (as the phase 1 facet components), so no catalogue entry; extend the existing Explore review and add a Home rail review, and run `npm run design-system:showcase:check`.
- Scoped tests while iterating; one full validation at the end.
- Per-user data (the `facet_map` ranking) lives only in the per-user snapshot and `/api/me/*`; the Explore bundle stays free of per-user fields.

## Decisions to confirm (recommended defaults are what the tasks implement)

1. **Home source without rollups.** Rank facets from the user's top 40 interest artists (the input `_facet_mix_seeds` already uses), weighted by 90-day plays; genres come from `mix_seed_genres`. Scenes and labels only when `reviewed`. Phase 3 replaces the source with `user_scene_stats` / `user_label_stats`.
2. **"All" chip order.** Round-robin by rank across genre, scene, label (so no kind drowns the others), first 12 shown; kind chips filter the same list. The server returns up to 8 per kind.
3. **Explore threshold.** Reviewed entities with at least 3 artists, top 8 per kind by artist count, section hidden when empty. No "see all" yet.
4. **Facet mix link.** The spec says the rail "links to the same mixes". Deferred: tiles open the facet page; mixes stay in Custom mixes. Say if you want a mix action on the tile menu.
5. **Name.** English "Your map"; the other six catalogs translate it.

## Review Focus

- A user with no plays and no follows: `facet_map` is `[]`, the Home section renders nothing, nothing throws.
- Followed-only artists (no plays) still count (weight 1) so a new account with follows gets a rail.
- Unreviewed scenes/labels never appear in Home or Explore even when assigned to the user's artists.
- A scene or label that vanished or lost its reviewed flag between snapshot builds: the tile still opens the page (404 handled by the page), and the next refresh drops it; entity edits already stale `home:` snapshots (`library` scope).
- Explore with fewer than the threshold of artists everywhere: no empty headings.
- Slug with spaces/accents or `&` in a rail tile opens `/scenes/<encoded>` through `facetPagePath` (single encode).
- Genre tile with no cover and no mosaic ids: renders text-only, same as a context tile.

---

### Task 1: Entity tile queries and the Explore bundle

**Files:**

- Modify: `app/crate/db/queries/entities.py` (add after `summarize_related_entities`)
- Modify: `app/crate/api/browse.py` (`api_browse_explore_page`, cache key `v3`)
- Modify: `app/crate/api/schemas/browse.py` (`BrowseExplorePageResponse`)
- Test: `app/tests/test_entity_tiles.py` (new), plus the existing explore-page test (find with `grep -rn "explore-page" app/tests`)

**Interfaces:**

- Produces (Python):
  - `EXPLORE_ENTITY_MIN_ARTISTS = 3`, `EXPLORE_ENTITY_LIMIT = 8` in `crate.db.queries.entities`.
  - `entity_tiles(kind: EntityKind, slugs: Sequence[str], *, reviewed_only: bool = True, session: Session | None = None) -> dict[str, dict]` returning `{slug: {"kind", "slug", "name", "artist_count", "cover_url", "top_artist_ids"}}` for existing entities only (and reviewed ones when `reviewed_only`); missing slugs are omitted. `cover_url` is `entity_cover_public_url(kind, slug)` when `cover_path` is set, else `None`.
  - `explore_entity_tiles(kind: EntityKind, *, min_artists: int = EXPLORE_ENTITY_MIN_ARTISTS, limit: int = EXPLORE_ENTITY_LIMIT, session: Session | None = None) -> list[dict]`: reviewed slugs (one cheap select), then `entity_tiles`, filter `artist_count >= min_artists`, sort `(-artist_count, name.casefold(), slug)`, cut to `limit`.
- Produces (API): `GET /api/browse/explore-page` gains `scenes: list[EntityTileResponse]` and `labels: list[EntityTileResponse]`, `EntityTileResponse(kind: Literal["scene","label","genre"], slug: str, name: str, artist_count: int, cover_url: str | None, top_artist_ids: list[int])` defined in `app/crate/api/schemas/browse.py` (reused by Task 2's schema).

- [ ] **Step 1: Write failing tests** in `test_entity_tiles.py` (`pg_db`): `test_entity_tiles_skip_unreviewed`, `test_entity_tiles_include_unreviewed_when_asked`, `test_entity_tiles_omit_missing_slugs`, `test_entity_tiles_cover_url_only_with_cover_path`, `test_explore_entity_tiles_filters_by_min_artists_and_orders_by_count` (three scenes with 5, 3, 2 artists; 2 excluded; order 5 then 3; limit honoured), `test_explore_entity_tiles_empty_when_nothing_reviewed`. Reuse `_insert_artist`/`_approve`-style helpers from `test_artist_facets.py` and the fixtures of `test_entity_related_enrichment.py` for assignments.
- [ ] **Step 2: Run to confirm they fail** (`ImportError` / missing function).
- [ ] **Step 3: Implement `entity_tiles` and `explore_entity_tiles`.** `entity_tiles` selects `slug, name, cover_path, reviewed` with `slug = ANY(:slugs)` through `_entity_table(kind)`, then calls `summarize_related_entities` once with the surviving slugs. No per-slug queries.
- [ ] **Step 4: Failing API test** `test_explore_page_includes_reviewed_scenes_and_labels` (patch `explore_entity_tiles` in `crate.api.browse`; assert keys `scenes`, `labels` and that the cache key changed to `listen:explore_page:v3:`). Then wire both lists into the payload with a `try/except` that logs and falls back to `[]` (same pattern as `recent_global_artists`), add the schema fields with `default_factory=list`, bump the cache key to `v3`.
- [ ] **Step 5: Run** the new test files plus `test_entity_related_enrichment.py` and the existing explore-page test; ruff clean.
- [ ] **Step 6: Commit** `feat(api): reviewed scene and label tiles in the explore bundle`.

### Task 2: Home `facet_map` in the discovery snapshot

**Files:**

- Create: `app/crate/db/home_facet_map.py`
- Modify: `app/crate/db/home_personalized_discovery.py` (`build_home_discovery_payload` adds `"facet_map"`; `get_home_section` gets a `"facet-map"` branch)
- Modify: `app/crate/db/home_discovery_surface.py` (`_cold_home_payload`: `"facet_map": []`)
- Modify: `app/crate/db/home_section_surface.py` (`_SECTION_METADATA["facet-map"] = ("Your map", "Genres, scenes and labels you listen to", "facet_map")`)
- Create: `app/crate/db/queries/genre_tiles.py` for `genre_tiles`
- Modify: `app/crate/api/schemas/me.py` (`HomeDiscoveryResponse.facet_map: list[EntityTileResponse] = []`)
- Test: `app/tests/test_home_facet_map.py` (new), `app/tests/test_home_surfaces.py` (cold payload + section), `app/tests/test_home_projection_policy.py` (cold keys)

**Interfaces:**

- Consumes: `entity_tiles` (Task 1), `get_artist_facets_by_names`, the Home context dict (`top_artists` rows with `artist_name` and `play_count`, `interest_artists_lower`, `mix_seed_genres` items with `slug` and `score`).
- Produces:

  - `genre_tiles(slugs: Sequence[str], *, session: Session | None = None) -> dict[str, dict]` with the same tile shape (`kind: "genre"`, `name` from `get_genre_display_name`, `artist_count` = distinct library artists through `genre_taxonomy_nodes` -> aliases -> `genres` -> `artist_genres` -> `library_artists`, `cover_url` mirroring `get_browse_filter_genres`: taxonomy cover when set, else the top artist's background URL, `top_artist_ids: []`), one query with `ANY(:slugs)`.
  - `plays_by_artist(context: dict) -> dict[str, int]` in `app/crate/db/home_context.py`: lowercase `artist_name` to `play_count` from `context["top_artists"]` (shared with Task 3).
  - `build_facet_map(context: dict, *, per_kind: int = 8, session: Session | None = None) -> list[dict]` in `home_facet_map.py`.
  - The server returns the full interleaved list (at most 24); the 12-item "All" cut is a Listen concern.

- [ ] **Step 1: Failing unit tests** for the ranking, with `get_artist_facets_by_names`, `entity_tiles` and `genre_tiles` monkeypatched: `test_scene_weight_is_the_sum_of_play_counts_of_its_artists`, `test_followed_only_artists_weigh_one`, `test_only_scene_and_label_dimensions_are_ranked` (era/origin ignored), `test_unreviewed_entities_are_dropped` (tile lookup returns nothing), `test_kinds_are_interleaved_by_rank` (g1,s1,l1,g2,s2,l2,...), `test_each_kind_capped_at_eight`, `test_empty_context_returns_empty_list`, `test_tile_payload_has_no_play_counts` (privacy: no `plays`/`weight` key leaks).
- [ ] **Step 2: Run to confirm failure.**
- [ ] **Step 3: Implement `build_facet_map`.** Weight per `(dimension, slug)` = sum over the first 40 `interest_artists_lower` of `max(plays.get(name, 0), 1)`. Rank by `(-weight, name.casefold())`, take `per_kind * 2` candidates per kind, resolve through `entity_tiles(..., reviewed_only=True)`, keep the first `per_kind` that resolved. Genres: `mix_seed_genres` order (already breadth-first by family), resolved through `genre_tiles`, first `per_kind`. Interleave round-robin `genre, scene, label`.
- [ ] **Step 4: pg_db test for `genre_tiles`** (`test_genre_tiles_counts_artists_and_builds_cover_url`): one genre with a taxonomy cover, one without (falls back to artist background), unknown slug omitted. Implement. Verify the slug used by `mix_seed_genres` resolves on `GET /api/catalog/genres/{slug}`; if a taxonomy slug differs from the page slug, map through the same alias lookup the catalog route uses and add a test for it.
- [ ] **Step 5: Register the key** in the four places (payload, cold payload, `_SECTION_METADATA`, `get_home_section` `"facet-map"` branch calling `build_facet_map` and returning `items` per the existing section shape), add the schema field, extend `test_home_surfaces.py` (cold payload has `facet_map == []`; `get_cached_home_section(user, "facet-map")` returns the sliced list) and `test_home_projection_policy.py`.
- [ ] **Step 6: Failure isolation test** `test_facet_map_failure_does_not_break_the_snapshot`: when `build_facet_map` raises, the payload still builds with `facet_map == []` and a warning logged (same defensive pattern as `test_home_mixes_survive_a_failing_facet_seed_read`).
- [ ] **Step 7: Run** the new and touched test files plus `test_home_mix_generation.py`; ruff clean.
- [ ] **Step 8: Record an `EXPLAIN ANALYZE`** of the `entity_tiles` and `genre_tiles` statements on a prod-shaped dataset in the PR notes (`TEST_GAP: needs production-shaped data`).
- [ ] **Step 9: Commit** `feat(home): rank the user's genres, scenes and labels into a facet map`.

### Task 3: Weight facet mix seeds by plays

**Files:**

- Modify: `app/crate/db/home_builder_mix_generation.py` (`_facet_mix_seeds`, caller `_build_custom_mix_summaries`) and `get_home_mix` in `app/crate/db/home_personalized_collections.py`
- Test: `app/tests/test_home_mix_generation.py`

**Interfaces:**

- Changes: `_facet_mix_seeds(interest_artists_lower: list[str], *, limit: int = 3, plays_by_artist: Mapping[str, int] | None = None) -> list[dict]`. Each artist adds `max(plays_by_artist.get(name, 0), 1)` (1 when the mapping is omitted, which keeps current behaviour). The sort key keeps the dimension order first and uses `-weight` instead of `-artist_count`; returned items keep `artist_count` (number of artists) and do not expose the weight.
- Consumes: `plays_by_artist(context)` from Task 2.

- [ ] **Step 1: Failing tests**: `test_facet_seed_prefers_the_scene_carrying_more_plays` (scene A has 3 artists with 1 play each, scene B has 1 artist with 500 plays: B first; before the change A first), `test_facet_seed_without_plays_matches_the_old_ordering`, `test_facet_seed_keeps_limit_three`.
- [ ] **Step 2: Run to confirm failure; implement; pass.** `get_home_mix` rebuilds seeds for `facet-*` ids: it must pass the same mapping, otherwise a mix id could resolve to a different seed set than the list showed (test `test_facet_mix_detail_resolves_a_seed_chosen_by_play_weight`).
- [ ] **Step 3: Run** `test_home_mix_generation.py`, ruff. **Commit** `fix(home): weight facet mix seeds by listening plays`.

### Task 4: Shared `FacetTile` in Listen

**Files:**

- Create: `app/listen/src/components/facet/FacetTile.tsx`, `FacetTile.test.tsx`
- Modify: `app/listen/src/components/facet/FacetPage.tsx` (replace the private `ContextTile`), `facet-types.ts`, `facet-page-model.ts`

**Interfaces:**

- Produces:
  - `FacetTileData = { kind: FacetPageKind; slug: string; name: string; artist_count: number; cover_url: string | null; top_artist_ids: number[] }` (API shape) in `facet-types.ts`.
  - `FacetTile({ tile: FacetTileData; variant?: "room" | "related"; kicker: string })`: renders `GenreTileView` with `detail` = `t("common.artistCountLabel", { count })` when `artist_count > 0`, the `FacetBackdrop variant="tile"` when there is a cover or mosaic ids, `href = facetPagePath(kind, slug)`, navigation through `useNavigate`.
- Consumes: `GenreTileView`, `FacetBackdrop`, `facetPagePath`.

- [ ] **Step 1: Failing tests**: `renders kicker, name and the artist count`, `hides the count when artist_count is 0`, `opens /scenes/<slug> with a single encode for a slug containing spaces and ampersands`, `renders the backdrop for a cover and for mosaic ids, none otherwise`, `genre kind opens /genres/<slug>`.
- [ ] **Step 2: Implement by moving the `ContextTile` logic** out of `FacetPage.tsx`; `FacetPage` maps its `FacetContextTile` onto `FacetTileData` (adapter in `facet-page-model.ts`) so its existing tests keep passing unchanged.
- [ ] **Step 3: Run** `facet/` vitest scope and typecheck. **Commit** `refactor(listen): share one facet tile between the pages and the rails`.

### Task 5: Explore Scenes and Labels sections

**Files:**

- Modify: `app/listen/src/components/explore/explore-model.ts` (`ExplorePageData` gains `scenes?: FacetTileData[]`, `labels?: FacetTileData[]`)
- Modify: `app/listen/src/pages/ExploreLandingSections.tsx` (new `FacetRooms({ kind, tiles })`), `app/listen/src/pages/Explore.tsx` (render right after `GenreExplorer`)
- Modify: i18n catalogs + metadata
- Test: `app/listen/src/pages/ExploreLandingSections.test.tsx`, `ExploreBrowse.test.tsx`, `Explore.test.tsx`

**Interfaces:**

- Consumes: `FacetTile` (Task 4), the `scenes` / `labels` keys from Task 1.
- Produces i18n keys (all 7 catalogs): `explore.facetRooms.scenes.title`, `.scenes.subtitle`, `explore.facetRooms.labels.title`, `.labels.subtitle`; the tile kicker reuses the phase 1 kind eyebrow keys (look them up in `en.json`; add only if absent).

- [ ] **Step 1: Failing tests**: `renders a Scenes section with tiles that open /scenes/<slug>`, `renders Labels independently`, `hides a section when its list is empty or missing` (no heading rendered), `both hidden when the payload predates the keys` (older cached bundle without the keys), `sections sit after the genre rooms`.
- [ ] **Step 2: Implement** with the genre-room grid classes (`grid gap-3 sm:grid-cols-2 xl:grid-cols-4`), `variant="room"`, a `SectionHeader` per section, no "view all".
- [ ] **Step 3: i18n** in the 7 catalogs, metadata, `npm run i18n:check`.
- [ ] **Step 4: Run** the three test files and typecheck. **Commit** `feat(listen): scenes and labels sections in Explore`.

### Task 6: Home "Your map" rail and see-all view

**Files:**

- Create: `app/listen/src/components/home/HomeFacetMap.tsx`, `HomeFacetMap.test.tsx`
- Modify: `app/listen/src/components/home/home-types.ts` (`HomeDiscoveryPayload.facet_map?`, `HomeSectionId` + `HomeSectionDetailPayload` gain `"facet-map"`), `app/listen/src/pages/HomeContent.tsx`, `app/listen/src/pages/HomeSection.tsx`, `app/listen/src/pages/home-page-model.ts`, i18n catalogs + metadata
- Test: `app/listen/src/pages/Home.test.tsx` (fixture gains `facet_map`), new `app/listen/src/pages/HomeSection.test.tsx`

**Interfaces:**

- Consumes: `FacetTile`, `FacetTileData`, `openHomeSection`.
- Produces: `FacetMapSection({ items: FacetTileData[]; onViewAll: (id: HomeSectionId) => void })` with chips All / Genres / Scenes / Labels (a `SegmentedControl` from `@crate/ui`; a chip for a kind with no items is not shown; "All" shows the first 12 of the server order; a kind chip shows that kind's items). Returns `null` when `items` is empty. i18n: `home.facetMap.title` ("Your map"), `home.facetMap.subtitle`, `home.facetMap.chips.{all,genre,scene,label}`, `home.facetMap.empty`.

- [ ] **Step 1: Failing tests**: `renders nothing for an empty list`, `shows the first 12 on All`, `chip filters by kind and hides chips for absent kinds`, `chip selection resets when the list changes`, `View all calls onViewAll("facet-map")`, `tile opens the facet page`, `Home renders the section after Essentials on desktop and in HomeCommonRails on mobile`, `HomeSection renders the see-all grid for facet-map and unknown ids still show the not-found state`.
- [ ] **Step 2: Implement** the component and wire it: desktop between `EssentialsSection` and `HomeCommonRails`; mobile first in `HomeCommonRails`; `HomeSection.tsx` branch `data.id === "facet-map"` renders a `MediaGrid` of `FacetTile`.
- [ ] **Step 3: i18n** 7 catalogs, metadata, `npm run i18n:check`.
- [ ] **Step 4: Run** the touched Home tests, typecheck, lint. **Commit** `feat(listen): "Your map" rail on Home`.

### Task 7: Showcase, visual fixtures, docs and full validation

**Files:**

- Modify: `tools/crate-ui-showcase/reviews/ExploreBrowseReview.tsx` and `explore-browse-review.spec.ts` (Scenes and Labels groups)
- Modify: `tools/crate-ui-showcase/reviews/HomeLibraryReview.tsx` and its spec (a "Your map" scene)
- Modify: `tests/listen-visual/fixtures.ts` (`homeDiscovery.facet_map`, explore page `scenes` / `labels`), `docs/plans/2026-12-11-listen-facet-pages-design.md` (status, section 4 as implemented, deviations)

- [ ] **Step 1: Extend the reviews**; both hosts (Storybook and the preview host :5186) must render them; run their Playwright specs at 375 and 1200.
- [ ] **Step 2: Update the visual fixtures**; note that `home-*` and `explore-*` Listen baselines change and need the `update-listen-visual` job after the PR opens.
- [ ] **Step 3: Update the design doc** (section 4 status, decisions 1 to 5 above, known limits: no mix link, Explore threshold, source swap in phase 3).
- [ ] **Step 4: Full validation once**: Listen vitest, typecheck, lint, `npm run i18n:check`, `npm run design-system:showcase:check`, backend pytest for all touched files, ruff, Prettier 3.1.0 on changed files, Listen visual smoke.
- [ ] **Step 5: Commit** `test/docs(listen): review scenes, labels and the facet map rail`.

## Self-review

- Spec 4.1 (rail, chips, `facet_map` key, four registration places, section detail): Tasks 2 and 6. 4.2 (Explore sections, reviewed, minimum artists, hide when empty): Tasks 1 and 5. 4.3 (weight by plays, same limit): Task 3. The mix link and the 6.3 "near what you hear" half are deliberately out (decision 4, phase 3).
- Type consistency: `FacetTileData` fields equal `EntityTileResponse` fields (snake_case, as the API). `entity_tiles`, `genre_tiles`, `build_facet_map`, `explore_entity_tiles`, `plays_by_artist` are named identically in every task.
- Risks: genre slug equivalence between `mix_seed_genres` and the genre page (Task 2 step 4 settles it with a test); view scans in `entity_tiles` (bounded: at most 16 slugs per Home build; all reviewed slugs per Explore build behind the 600 s cache; measured in Task 2 step 8).
