# Listen facet pages, phase 1: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give genres, scenes and labels their own Listen routes (`/genres/:slug`, `/scenes/:slug`, `/labels/:slug`) with one shared hero, artwork fallback and link scheme, and link to them from artist pills and search.

**Architecture:** Scene and label pages are one `FacetEntityPage` fed by `GET /api/{scenes|labels}/{slug}` through a pure adapter (`buildFacetPageModel`). The genre page keeps its own body and shares the hero (`FacetHeroView`, the generalised `GenreHeroView`), the share path and the URL helper. Play on scene and label pages starts the existing facet-seeded shaped radio (`seed_type: "facet"`, value `scene:<slug>`). All new components are Listen-local.

**Tech Stack:** React 19, react-router, react-i18next with ICU, Vitest and Testing Library, Storybook and Playwright (showcase), pytest with `pg_db`.

**Spec:** `docs/plans/2026-12-11-listen-facet-pages-design.md` (approved 2026-12-12). Visual source: `tools/design-system-preview/review-1bf-facet-pages.html`.

## Global Constraints

- Branch `feat/listen-facet-pages` from `main` after PR #513 (admin covers, `cover_url` on scenes and labels) is merged; if it is not, rebase onto `feat/entity-covers`.
- One PR for this phase. Home and Explore rails (phase 2) and listening history (phase 3) are out.
- `/explore?genre=slug` redirects to `/genres/slug` now; removing the redirect is a later change.
- No emojis in UI text. Listen uses `notify` from `@crate/ui/lib/notify` and the shared icon catalogue (Solar).
- A component goes into `@crate/ui` only when admin and Listen both use it: everything here lives under `app/listen/src`.
- i18n: every new string in all seven catalogs (en, es, fr, de, it, ca, eu), ICU plurals for counts, flat dotted keys; then `node scripts/i18n-check.mjs --write-metadata` and `npm run i18n:check` from `app/listen`.
- Prettier 3.1.0 only: `npx -y prettier@3.1.0 --write <files>`.
- "If you touch it, you test it". Run only the scoped tests named in each task; the full validation runs once, in the last task.
- Visual deviations from the approved mockup are listed under "Deviations" and need Diego's answer before merge.
- Do not commit `.venv` (untracked symlink in worktrees).

## Deviations from the approved mockup (confirm with Diego)

1. One primary "Play" (starts the facet radio), as on the genre page. The mockup shows "Play" and "Radio" as two buttons, but there is no separate play-the-scene source.
2. Context tiles show kicker and name only: related entities carry no artist count or cover in the API, so no detail line and no dimmed mosaic behind them.
   Closed by `2026-12-14-listen-facet-pages-context-tiles-plan.md`: tiles now show the count and a dimmed backdrop.
3. Hero meta shows the artist count only: the entity API has no album or track totals.
4. The genre page body is unchanged (shows, related genres, artists, albums); it shares the hero, eyebrow, URL and share path. Folding its sections into `FacetEntityPage` adds regression risk for no phase-1 gain.

## Review Focus

Inputs the spec implies but no happy-path test exercises. Each has a test in the task that owns the code.

1. Unknown slug (`GET` 404) shows the not-found state, not a spinner or an error banner (Task 7).
2. A scene or label with zero members renders the hero and no members, albums or mosaic, without crashing (Tasks 6 and 7).
3. Slugs with spaces or uppercase, and the legacy `/explore?genre=Post Hardcore`, are encoded exactly once on redirect and in links (Tasks 2 and 3).
4. A radio that cannot start (the API answers with no tracks, or fails) shows the "not available" toast, never a thrown error (Task 7).
5. A member without an artist slug still renders a working card (by id), and a member with no albums adds no empty albums section (Tasks 6 and 7).
6. `/explore?genre=` with an empty value does not redirect and shows the Explore landing (Task 3).

## File Structure

| Path (under `app/listen/src`)                | Responsibility                                                    |
| -------------------------------------------- | ----------------------------------------------------------------- |
| `lib/facet-routes.ts`                        | `facetPagePath(kind, slug)`: the only place that builds page URLs |
| `components/facet/facet-types.ts`            | API types for scene and label detail, and the page model          |
| `components/facet/facet-page-model.ts`       | `buildFacetPageModel`: detail to page model (pure)                |
| `components/facet/use-entity-page.ts`        | `useEntityPage(kind, slug)`: the detail fetch                     |
| `components/facet/FacetHeroView.tsx`         | Generalised `GenreHeroView` (moved from `components/explore`)     |
| `components/facet/FacetBackdrop.tsx`         | Cover, else artist mosaic, else nothing                           |
| `components/facet/use-facet-page-actions.ts` | Radio, share and menu entries                                     |
| `components/facet/FacetPage.tsx`             | Layout: hero, pills, context tiles, members, albums               |
| `pages/FacetEntityPage.tsx`                  | Route element for scenes and labels (loading, not found, page)    |
| `pages/Genre.tsx`                            | Route element for `/genres/:slug`                                 |
| `components/artist/artist-facet-pills.ts`    | Artist pills with page links                                      |
| `components/facet/use-entity-search.ts`      | Scene and label search for the search page                        |
| `components/facet/SearchEntityResults.tsx`   | Scene and label rows on the search page                           |

---

### Task 1: Pin the scene and label facet radio seeds (backend)

The radio already accepts `seed_type: "facet"` with `dimension:slug`; `artist_facet_assignments` is a view that includes scene and label assignments (migration 183). This task proves it, so the client can rely on it.

**Files:**

- Test: `app/tests/test_entity_radio_seeds.py` (create)

**Interfaces:**

- Consumes: `crate.db.repositories.entities.create_entity(kind, attrs, *, source)`, `assign_artist(kind, artist_id, slug, *, source)`, `tests.test_entities_migration.insert_artist(session) -> int`, `crate.db.queries.artist_facets.get_artists_for_facet(dimension, slug)`, `crate.db.queries.paths_endpoint_queries.resolve_endpoint_label("facet", "dimension:slug")`.
- Produces: nothing; a regression guard.

- [ ] **Step 1: Write `test_scene_and_label_facet_seeds_resolve_members_and_name`**, parametrised over `("scene", "Canterbury Scene")` and `("label", "Factory Records")` with the `pg_db` fixture. Create the entity (a scene needs `kind: "collective"`), insert one artist, assign it with `source="manual"`. Assert `get_artists_for_facet(kind, slug)` equals `[{"artist_id": artist_id, "artist_name": <inserted name>}]` and `resolve_endpoint_label("facet", f"{kind}:{slug}") == name`. Follow `test_artist_facets.py::test_facet_seed_resolves_canonical_slug_and_artists` for fixtures and import paths.
- [ ] **Step 2: Run** `cd app && ../.venv/bin/python -m pytest tests/test_entity_radio_seeds.py -q -p no:cacheprovider`. Expected: PASS (characterisation).
- [ ] **Step 3: If a case fails**, fix the query that does not read the view (start at `crate/db/queries/artist_facets.py` and `paths_endpoint_queries.py`) and re-run until green. If both pass, change nothing.
- [ ] **Step 4: Commit** `test(radio): pin scene and label facet seeds`.

---

### Task 2: Page URL helper and link migration

**Files:**

- Create: `lib/facet-routes.ts`, `lib/facet-routes.test.ts`
- Modify: `components/actions/genre-actions.ts` (`genrePagePath`), `components/artist/ArtistBioModal.tsx:130`, `components/crates/CratePageHeader.tsx:126`, `components/explore/use-genre-detail-actions.ts:69` (share URL), `components/radio/radio-station-view.ts:121`, `pages/AlbumContent.tsx:100`
- Test: `components/actions/genre-actions.test.ts:44`, `pages/StatsAnalyticsSections.test.tsx:105`, `components/actions/radio-actions.test.ts:13,21` (update expectations)

**Interfaces:**

- Produces: `type FacetPageKind = "genre" | "scene" | "label"`; `facetPagePath(kind: FacetPageKind, slug: string): string` returning `/genres/<enc>`, `/scenes/<enc>` or `/labels/<enc>` with `encodeURIComponent`; `genrePagePath(slug)` keeps its name and now returns `facetPagePath("genre", slug)`.

- [ ] **Step 1: Write `facet-routes.test.ts`**: `facetPagePath("genre", "post hardcore") === "/genres/post%20hardcore"`, `facetPagePath("scene", "madchester") === "/scenes/madchester"`, `facetPagePath("label", "factory-records") === "/labels/factory-records"`, and `facetPagePath("genre", "Rock/Pop") === "/genres/Rock%2FPop"` (one encoding, slash included).
- [ ] **Step 2: Run** `npx vitest run --root app/listen src/lib/facet-routes.test.ts`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement `lib/facet-routes.ts`.**
- [ ] **Step 4: Point every `/explore?genre=` site at the helper** (the six files above); the share URL in `use-genre-detail-actions.ts` becomes `publicShareUrl(genrePagePath(data.slug))`.
- [ ] **Step 5: Update the three existing test expectations** (`genre-actions.test.ts:44`, `StatsAnalyticsSections.test.tsx:105` to `"/genres/shoegaze"`, `radio-actions.test.ts` seed path to `/genres/hardcore`), then run those test files plus `facet-routes.test.ts`. Expected: PASS.
- [ ] **Step 6: Commit** `feat(listen): one helper for genre, scene and label page URLs`.

---

### Task 3: `/genres/:slug` route, legacy redirect, Explore cleanup

**Files:**

- Create: `pages/Genre.tsx`, `pages/Genre.test.tsx`
- Modify: `app-shell/route-table.tsx` (route table entry near `explore`), `pages/Explore.tsx` (`useTransparentHeader(searchParams.has("genre"))`, the `genre` branch, `GenreExplorer onOpen`), `components/explore/explore-navigation.ts`, `components/explore/ExploreDetailViews.tsx` (related-genre open)
- Test: `app-shell/route-table.test.tsx`, `pages/Explore.test.tsx` (genre-page tests at ~339-592 move out), `pages/ExploreBrowse.test.tsx` (lines 55, 82, 122, 125, 147), `components/layout/Shell.test.tsx:228`

**Interfaces:**

- Consumes: `GenreDetailView({ slug, onBack })` (existing), `genrePagePath`, `heroRoute` in `route-table.tsx`.
- Produces: `legacyGenreRedirect(location: { search: string; hash: string }): string | null` in `explore-navigation.ts`; `ExploreSelection` becomes `"decade" | "playlistCategory"`; route `{ path: "genres/:slug", element: heroRoute(<Genre />) }`.

- [ ] **Step 1: Write tests first.**
  - `route-table.test.tsx`: the protected paths contain `genres/:slug`.
  - `legacyGenreRedirect` cases (in `ExploreBrowse.test.tsx`): `{ search: "?genre=Post Hardcore&keep=1", hash: "#x" }` gives `"/genres/Post%20Hardcore?keep=1#x"`; `{ search: "?genre=", hash: "" }` gives `null`; `{ search: "?decade=1990s", hash: "" }` gives `null`.
  - `Genre.test.tsx`: move the genre-page tests out of `Explore.test.tsx` so they mount `<Genre />` at `/genres/:slug` with route `/genres/hardcore`; assertions unchanged. In `Explore.test.tsx` add `redirects /explore?genre=hardcore to /genres/hardcore`.
- [ ] **Step 2: Run** `npx vitest run --root app/listen src/app-shell/route-table.test.tsx src/pages/Genre.test.tsx src/pages/Explore.test.tsx src/pages/ExploreBrowse.test.tsx`. Expected: FAIL.
- [ ] **Step 3: Implement.** `Genre.tsx` reads `useParams().slug` and renders `GenreDetailView` with `onBack` going to `/explore`. `Explore.tsx` computes `legacyGenreRedirect(location)` first and returns `<Navigate to={...} replace />` when it is not null; remove the `genre` branch and the `useTransparentHeader(searchParams.has("genre"))` call (the route wraps in `heroRoute`). `GenreExplorer.onOpen` and the related-genre tiles navigate with `genrePagePath`.
- [ ] **Step 4: Run the same command plus `src/components/layout/Shell.test.tsx`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(listen): /genres/:slug route and redirect from /explore?genre`.

---

### Task 4: Strings for the whole phase

All later tasks use these keys, so they land once. English values below; the other six catalogs get real translations, not English fallbacks.

**Files:**

- Modify: the seven `app/listen/src/i18n/catalogs/*.json` and `.metadata/*.json`

**Interfaces:**

- Produces these keys (ICU `select` carries the kind so translators keep whole sentences):
  - `facet.kind.scene` "Scene", `facet.kind.label` "Label"
  - `facet.years.range` "{first} to {last}", `facet.years.from` "From {first}", `facet.years.until` "Until {last}"
  - `facet.dimension.genre` "genre", `facet.dimension.origin` "origin", `facet.dimension.alsoKnownAs` "also known as"
  - `facet.context.partOf` "Part of", `facet.context.inside` "Inside", `facet.context.label` "Label", `facet.context.scene` "Scene"
  - `facet.scene.contextTitle` "Around this scene", `facet.scene.contextSubtitle` "Where it sits, what grew inside it and who anchored it.", `facet.label.contextTitle` "Scenes it anchors", `facet.label.contextSubtitle` "Scenes where this label is a defining name."
  - `facet.scene.membersTitle` "Artists", `facet.label.membersTitle` "Roster", `facet.scene.albumsTitle` "Top albums", `facet.label.albumsTitle` "Top releases"
  - `facet.coverAlt` "{name} cover"
  - `facet.notFound` "{kind, select, scene {Scene not found} label {Label not found} other {Not found}}"
  - `facet.actions.primaryGroup` "{kind, select, scene {Primary scene actions} label {Primary label actions} other {Primary actions}}", `facet.actions.secondaryGroup` (same shape, "Secondary ..."), `facet.actions.playRadio` "{kind, select, scene {Play scene radio} label {Play label radio} other {Play radio}}", `facet.actions.share` "{kind, select, scene {Share scene} label {Share label} other {Share}}"
  - `facet.menu.detail` "{artists, plural, one {# artist} other {# artists}}"
  - `facet.toasts.radioUnavailable` "{kind, select, scene {Scene radio is not available yet} label {Label radio is not available yet} other {Radio is not available yet}}", `facet.toasts.radioFailed` "{kind, select, scene {Failed to start scene radio} label {Failed to start label radio} other {Failed to start radio}}"
  - `share.kind.scene` "scene", `share.kind.label` "label"
  - `search.sections.scenes` "Scenes", `search.sections.labels` "Labels"
- Reused as they are: `player.play`, `common.share`, `common.more`, `share.copyLink`, `share.toasts.linkCopied`, `share.toasts.copyFailed`, `common.artistCountLabel`, `nav.collection.artists`, `nav.collection.albums`, `genre.kind`.

- [ ] **Step 1: Add the keys to `en.json`** next to the `genre.*` block and to the other six catalogs in the same position.
- [ ] **Step 2: Write metadata and check:** from `app/listen` run `node scripts/i18n-check.mjs --write-metadata` then `npm run i18n:check`. Expected: no errors.
- [ ] **Step 3: Run** `npx vitest run --root app/listen src/i18n`. Expected: PASS.
- [ ] **Step 4: Commit** `feat(listen): strings for scene and label pages`.

---

### Task 5: `FacetHeroView`

**Files:**

- Move: `components/explore/GenreHeroView.tsx` to `components/facet/FacetHeroView.tsx` (`git mv`)
- Modify: `components/explore/GenreDetailHero.tsx`, `tools/crate-ui-showcase/reviews/ExploreBrowseReview.tsx:293` (import and props)
- Test: `components/facet/FacetHeroView.test.tsx` (create)

**Interfaces:**

- Produces: `FacetHeroView(props: { name: string; eyebrow?: string; subtitle?: string | null; description?: string | null; counts: { artists?: number; albums?: number; tracks?: number }; renderImage?: (className: string) => ReactNode; actions?: ReactNode })`. A count renders only when its key is present (zero still renders); each uses `t("common.artistCountLabel" | "common.albumCountLabel" | "common.trackCountLabel", { count })`.

- [ ] **Step 1: Write `FacetHeroView.test.tsx`**: with `eyebrow="Scene"`, `subtitle="Manchester, England"` it shows both and the title as a heading; with only `counts={{ artists: 0 }}` it shows "0 artists" and no albums or tracks text; with no `subtitle` and no `eyebrow` neither appears.
- [ ] **Step 2: Run** `npx vitest run --root app/listen src/components/facet/FacetHeroView.test.tsx`. Expected: FAIL.
- [ ] **Step 3: Move and generalise the component**, keeping the background, scrim and gradient exactly as `GenreHeroView` has them. `GenreDetailHero.tsx` passes `eyebrow={t("genre.kind")}` and `counts={{ artists, albums, tracks }}`.
- [ ] **Step 4: Run** the new test plus `npx vitest run --root app/listen src/pages/Genre.test.tsx src/components/explore`. Expected: PASS.
- [ ] **Step 5: Commit** `refactor(listen): generalise the genre hero into FacetHeroView`.

---

### Task 6: Detail types, adapter, fetch hook

**Files:**

- Create: `components/facet/facet-types.ts`, `components/facet/facet-page-model.ts`, `components/facet/facet-page-model.test.ts`, `components/facet/use-entity-page.ts`

**Interfaces:**

- Consumes: `facetPagePath`, `GenreFacetProfileItem` from `@crate/ui/domain/genres/FacetPill`, `TFunction` from i18next, `useApi`.
- Produces:

  - `type EntityKind = "scene" | "label"`; `EntityRef { slug: string; name: string }`; `EntityMemberAlbum { id: number; name: string; slug?: string | null; year?: string | null }`; `EntityMember { artist_id: number; name: string; slug?: string | null; album_count?: number | null; top_albums: EntityMemberAlbum[] }`; `SceneDetail` and `LabelDetail` mirroring `SceneOut` and `LabelOut` (`slug`, `name`, `description`, `country`, `artist_count`, `aliases`, `members`, `cover_url?`, plus scene: `kind`, `place`, `genre_slug`, `first_year`, `last_year`, `broader`, `narrower`, `anchors`; label: `anchored_scenes`).
  - `FacetContextTile { kind: FacetPageKind; slug: string; name: string; relation: string; href: string }`, `FacetMember { artistId: number; slug: string | null; name: string; albumCount: number | null }`, `FacetAlbum { albumId: number; slug: string | null; name: string; artist: string; year: string | null }`.
  - `FacetPageModel { kind: EntityKind; slug: string; name: string; eyebrow: string; subtitle: string | null; description: string | null; artistCount: number; facets: GenreFacetProfileItem[]; context: { title: string; subtitle: string; tiles: FacetContextTile[] }; membersTitle: string; albumsTitle: string; members: FacetMember[]; albums: FacetAlbum[]; coverUrl: string | null; mosaicArtistIds: number[] }`.
  - `buildFacetPageModel(kind: EntityKind, detail: SceneDetail | LabelDetail, t: TFunction): FacetPageModel`.
  - `useEntityPage(kind: EntityKind, slug: string)` returning `{ data, loading, error, status, refetch }` from `useApi<SceneDetail | LabelDetail>(\`/api/${kind}s/${encodeURIComponent(slug)}?limit=50\`)`.

- [ ] **Step 1: Write `facet-page-model.test.ts`** with a `t` that returns the key plus its params, and these cases:
  - Full scene: `subtitle` is place, country, then `facet.years.range`; facets are, in order, the genre pill (`dimension: "genre"`, `href: "/genres/<genre_slug>"`), the origin pill (`dimension: "origin"`, no href) and one `also known as` pill per alias; tiles are `broader` as `facet.context.partOf`, each `narrower` as `inside`, each `anchors` entry as `label`, with `href: "/scenes/<slug>"` or `"/labels/<slug>"`; `mosaicArtistIds` are the first four member ids; `coverUrl` is `cover_url`.
  - Label: tiles come from `anchored_scenes` with relation `facet.context.scene`; `eyebrow` is `facet.kind.label`.
  - Sparse (empty description, aliases, tiles, no country or years, zero members): `description === null`, `facets === []`, `context.tiles === []`, `members === []`, `albums === []`, `subtitle === null`, `mosaicArtistIds === []`.
  - Albums: flattened from every member's `top_albums`, carrying the member's name as `artist`, deduplicated by album id.
  - Years: only `first_year` gives `facet.years.from`; only `last_year` gives `facet.years.until`.
  - Member without a slug keeps `slug: null` and its id.
- [ ] **Step 2: Run** `npx vitest run --root app/listen src/components/facet/facet-page-model.test.ts`. Expected: FAIL.
- [ ] **Step 3: Implement types, adapter and hook.** The genre pill name is the slug with hyphens as spaces. Use the detail's `slug` (canonical), not the route's, so an alias URL shares the canonical link.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(listen): scene and label page model`.

---

### Task 7: Artwork, actions, layout and the page

**Files:**

- Create: `components/facet/FacetBackdrop.tsx`, `components/facet/FacetBackdrop.test.tsx`, `components/facet/use-facet-page-actions.ts`, `components/facet/use-facet-page-actions.test.tsx`, `components/facet/FacetPage.tsx`, `pages/FacetEntityPage.tsx`, `pages/FacetEntityPage.test.tsx`
- Modify: `app-shell/route-table.tsx` (routes `scenes/:slug` and `labels/:slug`), `lib/radio.ts` (`startShapedRadio` seed-type cast) and `contexts/player-types.ts` (`RadioSeedType` gains `"facet"`), `lib/social-share.ts` (`ShareSubjectKind` gains `"scene" | "label"`)
- Test: `app-shell/route-table.test.tsx` (the two paths)

**Interfaces:**

- Consumes: `FacetPageModel`, `useEntityPage`, `FacetHeroView`, `ListenHeroActionBar`, `FacetPillRow`, `GenreTileView`, `ArtistCard`, `AlbumCard`, `BrowseReadState`, `ErrorState`, `startShapedRadio("seeded", "facet", "<kind>:<slug>")`, `artistPhotoApiUrl({ artistId }, { size: 640, format: "webp" })`, `CrateImage`, `openShareSheet`, `publicShareUrl`, `facetPagePath`, `notify`, `useIsDesktop`.
- Produces:

  - `FacetBackdrop({ coverUrl, artistIds, alt, className }: { coverUrl: string | null; artistIds: number[]; alt: string; className: string })`: the cover while it loads; on error or when absent a mosaic with one cell per artist id (up to four, a 2 by 2 grid); with no ids, `null`.
  - `useFacetPageActions({ kind, slug, name, imageUrl }: { kind: EntityKind; slug: string; name: string; imageUrl: string | null }): { startingRadio: boolean; playRadio: () => Promise<void>; share: () => void; menuActions: ItemActionMenuEntry[] }`. `menuActions` always holds copy link (`share.copyLink`, copies `publicShareUrl(facetPagePath(kind, slug))`, toast `share.toasts.linkCopied`, failure `share.toasts.copyFailed`); it also holds share when the viewport is not desktop. `playRadio` starts the facet radio and toasts `facet.toasts.radioUnavailable` when no tracks come back and `facet.toasts.radioFailed` on a throw.
  - `FacetPage({ model, actions }: { model: FacetPageModel; actions: ReturnType<typeof useFacetPageActions> })`: hero (primary Play with `facet.actions.playRadio` as its aria label; Share as a secondary action on desktop only; the menu from `menuActions`), `FacetPillRow` when `facets` is not empty, the context section when it has tiles, then members and albums, each hidden when empty. Mobile shows the first 12 members and albums, desktop all.
  - Routes `{ path: "scenes/:slug", element: heroRoute(<FacetEntityPage kind="scene" />) }` and `labels/:slug` likewise. `FacetEntityPage({ kind })` reads `:slug`, shows `BrowseReadState` while loading or on a non-404 error, `ErrorState kind="notFound"` with `t("facet.notFound", { kind })` on 404, else `FacetPage`.

- [ ] **Step 1: Write `FacetBackdrop.test.tsx`**: cover set shows one image with that `src`; firing `error` on it swaps to four mosaic images whose sources contain each artist id; no cover and two ids gives two images; no cover and no ids renders nothing.
- [ ] **Step 2: Write `use-facet-page-actions.test.tsx`**: `playRadio` calls `startShapedRadio` with `("seeded", "facet", "scene:madchester")`; an empty `tracks` list calls `notify.info` with the `radioUnavailable` text; a rejection calls `notify.error` with `radioFailed`; on a mobile viewport `menuActions` keys are `["share", "copy-link"]`, on desktop `["copy-link"]`.
- [ ] **Step 3: Write `FacetEntityPage.test.tsx`** (mock `useEntityPage`): a full scene shows its title as a heading, the "Part of" tile linking to `/scenes/<broader>`, the artists section with one card per member and a member without slug still rendered; a 404 shows `Scene not found` and no hero; zero members shows the hero and no artists or albums headings; sparse data shows no pill row and no context heading; a label page shows `Roster` and `Top releases`.
- [ ] **Step 4: Run** `npx vitest run --root app/listen src/components/facet src/pages/FacetEntityPage.test.tsx src/app-shell/route-table.test.tsx`. Expected: FAIL.
- [ ] **Step 5: Implement the three modules, the two routes, the `"facet"` seed type and the two share kinds.** In `lib/radio.ts` add `"facet"` to the cast; `startShapedRadio` already takes a free string seed. Mirror the structure of `use-genre-detail-actions.ts` but with the `facet.*` keys.
- [ ] **Step 6: Run** the command from Step 4 plus `npx vitest run --root app/listen src/lib src/contexts`. Expected: PASS.
- [ ] **Step 7: Commit** `feat(listen): scene and label pages`.

---

### Task 8: Artist pills link into the pages

**Files:**

- Create: `components/artist/artist-facet-pills.ts`, `components/artist/artist-facet-pills.test.ts`
- Modify: `components/artist/artist-model.ts` (`ArtistDetail` gains optional `scenes` and `labels`), `components/artist/ArtistBioModal.tsx` (`facets={buildArtistFacetPills(artist)}`)

**Interfaces:**

- Produces: `buildArtistFacetPills(artist: { facet_profile?: GenreFacetProfileItem[]; scenes?: { slug: string; name: string }[]; labels?: { slug: string; name: string }[] }): GenreFacetProfileItem[]`. Items with `dimension` `scene` or `label` get `href: facetPagePath(<kind>, slug)`; scenes and labels listed in `scenes` and `labels` but missing from `facet_profile` are appended as `{ dimension, slug, name, href }`; no duplicates by `dimension:slug`; other facets keep their order and have no href.

- [ ] **Step 1: Write `artist-facet-pills.test.ts`**: a `facet_profile` scene item gains `href: "/scenes/<slug>"`; `era` and `origin` items stay without href; a scene present in `scenes` but not in the profile is appended once; the same scene in both is not duplicated; undefined inputs return `[]`.
- [ ] **Step 2: Run** `npx vitest run --root app/listen src/components/artist/artist-facet-pills.test.ts`. Expected: FAIL.
- [ ] **Step 3: Implement the function and use it in `ArtistBioModal.tsx`.**
- [ ] **Step 4: Run** that test plus `npx vitest run --root app/listen src/components/artist`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(listen): artist scene and label pills link to their pages`.

---

### Task 9: Scenes and labels in search

**Files:**

- Create: `components/facet/use-entity-search.ts`, `components/facet/use-entity-search.test.ts`, `components/facet/SearchEntityResults.tsx`, `components/facet/SearchEntityResults.test.tsx`
- Modify: `pages/SearchResults.tsx` (calls the hook), `pages/SearchResultsContent.tsx` (new optional `entities` prop, section after artists)

**Interfaces:**

- Produces: `useEntitySearch(query: string): { scenes: EntityListItem[]; labels: EntityListItem[] }` with `EntityListItem { slug: string; name: string; place?: string | null; country?: string | null; artist_count: number }`. It queries `/api/scenes?q=<q>&limit=8` and `/api/labels?q=<q>&limit=8` only for a trimmed query of two or more characters, aborts on change, and returns empty lists on any failure (the section is additive). `SearchEntityResults({ scenes, labels })` renders a `search.sections.scenes` and a `search.sections.labels` section, each a rail of `GenreTileView` (`variant="related"`, kicker `facet.kind.<kind>`, name, detail `common.artistCountLabel`) that opens `facetPagePath`; nothing when both lists are empty.

- [ ] **Step 1: Write the hook test**: a one-character query makes no requests; a two-character query requests both URLs with `limit=8` and returns the items; a rejected request yields empty lists and no throw; changing the query aborts the previous request.
- [ ] **Step 2: Write `SearchEntityResults.test.tsx`**: both lists render two headings; only scenes renders one heading; empty renders nothing; clicking a tile navigates to `/scenes/madchester`.
- [ ] **Step 3: Run** `npx vitest run --root app/listen src/components/facet/use-entity-search.test.ts src/components/facet/SearchEntityResults.test.tsx`. Expected: FAIL.
- [ ] **Step 4: Implement both, and wire `SearchResults.tsx` and `SearchResultsContent.tsx`.** The no-results state must still show when artists, albums, tracks and entities are all empty, and must not show when only entities match.
- [ ] **Step 5: Run** the command from Step 3 plus `npx vitest run --root app/listen src/pages/SearchResults.test.tsx src/pages/use-search-results.test.ts`. Expected: PASS.
- [ ] **Step 6: Commit** `feat(listen): scenes and labels in search results`.

---

### Task 10: Showcase review, story and docs

The standalone mockup page and `FacetPageReview.tsx` exist uncommitted in the worktree. This task makes them use the real components and registers the story.

**Files:**

- Modify: `tools/crate-ui-showcase/reviews/FacetPageReview.tsx` (import `FacetHeroView`, `FacetBackdrop`; apply the four deviations), `tools/design-system-preview/review-1bf-facet-pages.tsx` and `.html`, `tools/design-system-preview/vite.config.mjs`, `tools/crate-ui-showcase/README.md` (a "1BF Facet pages" section like the 1BC one), `docs/plans/2026-12-11-listen-facet-pages-design.md` (corrections below)
- Create: `tools/crate-ui-showcase/stories/Review1BFFacetPages.stories.tsx` (`id: "reviews-1bf-facet-pages"`, title `Reviews/1BF/Facet pages`, story `Complete`), `tools/crate-ui-showcase/facet-pages-review.spec.ts`

**Interfaces:**

- Consumes: `FacetHeroView`, `FacetBackdrop`, `GenreTileView`.
- Produces: standalone page `review-1bf-facet-pages.html` on 5186 and story id `reviews-1bf-facet-pages--complete` on 6006.

- [ ] **Step 1: Write `facet-pages-review.spec.ts`** modelled on `explore-browse-review.spec.ts`: for both hosts and widths 375 and 1200, load the page, expect no page errors and no `/api/` requests; at 375 the header menu opens as a sheet with "Share" and "Copy link"; at 1200 "Share" is a visible action and the menu holds only "Copy link"; the Sparse data control hides the pill row and the context heading.
- [ ] **Step 2: Update `FacetPageReview.tsx`** to render the hero through `FacetHeroView` and the artwork through `FacetBackdrop`, with the single Play button, context tiles without detail line or mosaic, and artist-only hero meta. Keep the listening line and Heard filter, labelled as phase 3 in the page subtitle.
- [ ] **Step 3: Add the story, the README section and the design-doc corrections:** section 5 says admin covers shipped in PR #513 and the pages read `cover_url`; section 3.4 says search uses `/api/scenes?q=` and `/api/labels?q=` (the `fields=entities` option only works for local scope and not for the network stream) and artist pills are built from the artist response's `scenes` and `labels`; section 3.5 records that Play and Radio use the existing `facet` seed (`artist_facet_assignments` is a view that includes scenes and labels) and `library.view` is in the default `user` role, so there is no backend change except the pinning test; section 3.6 says Listen-local components need no catalogue entry (confirmed by the 1BC precedent).
- [ ] **Step 4: Run** `npm run design-system:showcase:check`. If it demands a catalogue entry, add one for the new module and refresh it with the refresh script its output names; otherwise change nothing.
- [ ] **Step 5: Run the spec** with the preview (5186) and Storybook (6006) up: `npx playwright test --config tools/crate-ui-showcase/playwright.config.mjs facet-pages-review.spec.ts` (use the config path `explore-browse-review.spec.ts` runs with if it differs). Expected: PASS.
- [ ] **Step 6: Commit** `docs(showcase): facet pages review, story and design corrections`.

---

### Task 11: Final validation and PR

- [ ] **Step 1: Run the full Listen checks once:** the typecheck and lint scripts of `app/listen/package.json`, `npx vitest run --root app/listen`, and `cd app/listen && npm run i18n:check`. Expected: all green.
- [ ] **Step 2: Run** `npm run design-system:showcase:check` and `cd app && ../.venv/bin/python -m pytest tests/test_entity_radio_seeds.py tests/test_entities_api.py -q -p no:cacheprovider`. Expected: green.
- [ ] **Step 3: Check Prettier** on every changed file with `npx -y prettier@3.1.0 --check`.
- [ ] **Step 4: Visual pass on the running app:** open `/scenes/<slug>`, `/labels/<slug>`, `/genres/<slug>` and `/explore?genre=<slug>` (redirect) at 375 and 1280 wide, with and without a cover; compare with `review-1bf-facet-pages.html`.
- [ ] **Step 5: Push and open the PR** `feat(listen): genre, scene and label pages`, listing the four deviations and anything left unchecked.
