# Listen facet pages: enriched context tiles Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The related scenes and labels in the scene and label API responses carry an artist count, a cover and their top artists, so the context tiles on Listen scene and label pages show a count line and the dimmed mosaic backdrop from the approved mockup, closing mockup deviation 2 of phase 1.

**Architecture:** A new `EntityRelatedOut` schema (an `EntityRef` plus `artist_count`, `cover_url`, `top_artist_ids`) replaces `EntityRef` on the four relation fields of `SceneOut` (`broader`, `narrower`, `anchors`) and `LabelOut` (`anchored_scenes`). One batched query per detail request fills the three extra fields for all related entities. In Listen the page model carries them into `FacetContextTile` and the tile renders a detail line and a backdrop (cover, else the adaptive artist mosaic, else nothing), reusing `FacetBackdropView`.

**Tech Stack:** FastAPI + Pydantic, SQLAlchemy in `app/crate/db/`, pytest with `pg_db`; React 19, Vitest and Testing Library, Storybook and Playwright showcase.

**Spec:** `docs/plans/2026-12-11-listen-facet-pages-design.md` (sections 3.3 and 7.1 describe the tiles and the deviation this plan closes). Visual source: `tools/crate-ui-showcase/reviews/FacetPageReview.tsx` and `tools/design-system-preview/review-1bf-facet-pages.html`.

## Global Constraints

- Same branch and PR as phase 1 (`feat/listen-facet-pages`); do not push or open the PR here.
- Backend rules: SQL only in `app/crate/db/`; reads use `read_scope()` and pass `session=` down; batch with `ANY(:ids)`, no N+1; never `COUNT`/`SUM`/`AVG` over `library_tracks` during an HTTP request; one consolidated query for all related entities of a request.
- API contract tests must stay green: `test_openapi_contract`, `test_metric_catalog_contract`, `test_metric_route_budget`, `test_permissions`, `test_entities_api`. Regenerate any checked-in OpenAPI/TypeScript contract artifact the repo keeps (look for one) in the same commit.
- Listen-local components only; no emojis in UI text; i18n in all seven catalogs with ICU plurals if a string is added (prefer reusing `common.artistCountLabel`); Prettier 3.1.0 only.
- Python tests from `app/`: `PYTHONPATH=/home/diego/Code/Ninja/crate/.venv/lib/python3.13/site-packages:. /home/diego/.local/bin/python3.13 -m pytest <files> -q -p no:cacheprovider` (the repo `.venv` python is a dangling symlink). Vitest from the worktree root: `npx vitest run --root app/listen <paths>` (i18n and policy tests from `app/listen`).
- "If you touch it, you test it". Scoped tests per task; one full validation at the end.
- Tile visuals: kicker, name and a count line; backdrop mosaic dimmed, as in the mockup; no new one-off styles beyond what the mockup review already uses.

## Review Focus

1. A related entity with no members: `artist_count: 0`, `top_artist_ids: []`, no cover; the tile still renders (name and kicker, count line hidden when 0) without a mosaic and without a crash (Tasks 1 and 2).
2. A related entity whose `cover_url` is null falls back to the mosaic; a cover that 404s at runtime falls back too (Task 2).
3. A scene listed twice (for example in `narrower` and `anchors`) does not duplicate or break the batched lookup (Task 1).
4. Related entities that were deleted or are unreviewed: the enrichment query must tolerate slugs that return no row (defaults, not a KeyError) (Task 1).
5. Old clients and cached responses without the new fields: the Listen adapter treats missing `artist_count`, `cover_url` or `top_artist_ids` as absent, not as a crash (Task 2).

## File Structure

| Path                                                                      | Responsibility                                       |
| ------------------------------------------------------------------------- | ---------------------------------------------------- |
| `app/crate/api/schemas/entities.py`                                       | `EntityRelatedOut`; relation fields typed with it    |
| `app/crate/db/queries/entities.py` (or the module that builds the detail) | One batched enrichment lookup for related entities   |
| `app/crate/api/entities.py`                                               | Detail routes call the lookup and fill the relations |
| `app/tests/test_entities_api.py` (or a new test module)                   | Contract and behaviour tests                         |
| `app/listen/src/components/facet/facet-types.ts`, `facet-page-model.ts`   | Types and model carry the new fields                 |
| `app/listen/src/components/facet/FacetPage.tsx` and a small tile wrapper  | Context tile with count line and backdrop            |

---

### Task 1: Enrich related entities in the scene and label API

**Files:**

- Modify: `app/crate/api/schemas/entities.py`, the module that builds scene and label detail (find it from `app/crate/api/entities.py`), `app/crate/db/queries/entities.py` (or the concrete module that already holds the member and artist-count queries for entities)
- Test: `app/tests/test_entities_api.py` (extend) or a new `app/tests/test_entity_related_enrichment.py`

**Interfaces:**

- Produces `EntityRelatedOut(EntityRef)` with `artist_count: int`, `cover_url: str | None`, `top_artist_ids: list[int]` (at most 4, the same ordering the entity's own `members` use); `SceneOut.broader: EntityRelatedOut | None`, `SceneOut.narrower: list[EntityRelatedOut]`, `SceneOut.anchors: list[EntityRelatedOut]`, `LabelOut.anchored_scenes: list[EntityRelatedOut]`. `EntityRef` itself stays for any other user.
- Consumes the existing `cover_url` helper from the entity covers work (`crate/entity_covers.py`), the existing way `artist_count` is computed for the entity itself, and the existing members ordering.
- Produces a function in `crate.db.queries.entities` that takes `(kind, slugs, session=)` for scenes and labels and returns a mapping slug to `{artist_count, cover_path, top_artist_ids}` using `ANY(:slugs)`, with defaults for slugs that return no row.

- [ ] **Step 1: Write failing tests** with `pg_db` and the existing fixtures in `test_entities_api.py`: a scene with `broader`, two `narrower` and one `anchors` label, each related entity having a different member count (0, 2, 5), one with a cover file and one without: assert every related item has `artist_count`, `cover_url` (non-null only for the one with a cover), `top_artist_ids` (length at most 4, equal to the first ids of that entity's own members ordering); a label page: `anchored_scenes` enriched the same way; a related entity with zero members gives `0`, `null`, `[]`; the same slug present in two relation lists yields consistent values; a slug that is in the relation list but returns no enrichment row gets defaults.
- [ ] **Step 2: Run** the new tests. Expected: FAIL.
- [ ] **Step 3: Implement** the schema, the batched query (a single consolidated query for all related slugs of a request, scenes and labels separately) and the route wiring. Prove in a test that the lookup runs once per request with all slugs (a call counter on the function, or a statement counter if the repo has one).
- [ ] **Step 4: Run** the new or extended file plus `test_entities_api`, `test_openapi_contract`, `test_metric_catalog_contract`, `test_metric_route_budget`, `test_permissions`. Expected: PASS; regenerate checked-in contract artifacts if a contract test demands it.
- [ ] **Step 5: Run** ruff check, ruff format and pyright on changed Python files.
- [ ] **Step 6: Commit** `feat(entities): artist count, cover and top artists on related scenes and labels`.

---

### Task 2: Context tiles show count and backdrop in Listen

**Files:**

- Modify: `app/listen/src/components/facet/facet-types.ts`, `facet-page-model.ts` (+ its test), `FacetPage.tsx` (the context section), `app/listen/src/pages/FacetEntityPage.test.tsx`
- Create (if the tile needs a wrapper to host a backdrop): `app/listen/src/components/facet/FacetContextTile.tsx` + test
- Test: `facet-page-model.test.ts`, `FacetContextTile.test.tsx` (or the page test)

**Interfaces:**

- Consumes the Task 1 fields on the related items: `artist_count?: number`, `cover_url?: string | null`, `top_artist_ids?: number[]` (all optional on the client type: old cached responses may lack them), `FacetBackdropView`/`FacetBackdrop` from phase 1, `GenreTileView variant="related"` (read its props: it already accepts a detail line; check whether it accepts a backdrop slot, otherwise the wrapper composes it).
- Produces `FacetContextTile` gains `artistCount: number | null`, `coverUrl: string | null`, `mosaicArtistIds: number[]`; the tile renders kicker, name, a count line via `common.artistCountLabel` when `artistCount` is a number greater than 0, and a dimmed backdrop (cover first, else adaptive mosaic of `mosaicArtistIds`, else none).

- [ ] **Step 1: Write failing tests.** Model: tiles carry `artistCount`, `coverUrl`, `mosaicArtistIds` from the new fields; missing fields give `null`, `null`, `[]`. Tile component: with count 5 it shows "5 artists" and a backdrop; with a cover it renders the cover image, a failing cover falls back to the mosaic; with no ids and no cover it renders no backdrop; count 0 hides the count line; a missing count shows no count line. Page test: a scene with a related tile shows its count line and a backdrop image sourced from the artist photo URL.
- [ ] **Step 2: Run** `npx vitest run --root app/listen src/components/facet src/pages/FacetEntityPage.test.tsx`. Expected: FAIL.
- [ ] **Step 3: Implement** types, model fields and the tile, composing `FacetBackdropView` dimmed exactly as `tools/crate-ui-showcase/reviews/FacetPageReview.tsx` did in the approved mockup (read its context tile styles: use the same classes/tokens, no new one-offs).
- [ ] **Step 4: Run** the same command plus `src/pages/Genre.test.tsx` (the genre page shares `GenreTileView`). Expected: PASS. Typecheck, eslint, Prettier.
- [ ] **Step 5: Commit** `feat(listen): context tiles show artist count and backdrop`.

---

### Task 3: Showcase review, docs, validation

**Files:**

- Modify: `tools/crate-ui-showcase/reviews/FacetPageReview.tsx` (fixtures carry the new fields; the review's tiles use the real tile if feasible or mirror it as phase 1 did), `tools/crate-ui-showcase/facet-pages-review.spec.ts` (tiles show count line and backdrop; sparse mode), `tools/crate-ui-showcase/README.md`, `docs/plans/2026-12-11-listen-facet-pages-design.md` (remove deviation 2 and the "tiles kicker+name only" wording in 3.2/3.3/7.1; state the API enrichment)

- [ ] **Step 1: Update the spec first** so the tile assertion expects a count line (for example "5 artists") plus a backdrop element; run it and see it FAIL.
- [ ] **Step 2: Update the review fixtures and tile markup**, then re-run the spec with the preview (:5186, from this worktree) and Storybook up. Expected: PASS at 375 and 1200 on both hosts. Look at screenshots and report anything off.
- [ ] **Step 3: Docs.**
- [ ] **Step 4: Full validation once:** Listen typecheck, lint, the full Listen vitest from `app/listen`, `npm run i18n:check`, `npm run design-system:showcase:check`, listen-desktop typecheck, the backend files named in Global Constraints, Prettier 3.1.0 on changed files.
- [ ] **Step 5: Commit** `docs(showcase): context tiles with count and backdrop`.
