# decks.cratemusic.app v2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A multi-page site: cratemusic.app's particle hero, the transition in a frame below it, four feature pages,
and the Transitions, Controllers and Releases pages.

**Architecture:** `app/decks` stays one Astro site. The entry imports cratemusic.app's hero code from `app/web`
through the `@crate-web` alias; the transition reuses the hero stage already in `app/decks/src/lib/hero`. Reference
pages are static, built from data committed to the repository or read from GitHub at build time.

**Tech Stack:** Astro, GSAP, Lenis, WebGL (through `app/web/src/scripts/field`), Vitest, Playwright, nginx, Docker.

**Spec:** `docs/plans/2026-12-04-decks-site-v2-design.md` (amends `2026-11-30-decks-site-design.md`). The home mockup
`crate-agents/decks-mockups/home-v2` (outside git) is the spec for layout and motion.

## Global Constraints

- English only, no emojis, copy in Crate's voice (`content/voice/`): direct, factual, honest about limits.
- The aesthetic and the hero code are imported from `app/web`, never copied.
- Home headline "Your whole library as a DJ library." / "Smart Mix plans the transition, Decks plays it." / "Needs a
  Crate server, 3.4.0 or later"; everything needs 3.5.0.
- Transitions, in order: `28a006aa…` (Caribou into Front 242), `9f93fb20…` (SDH Semiotics Department of Heteronyms
  into Sister Machine Gun), `02d7186a…` (Om Unit into Turnstile).
- No audio and no screenshots in git. `public/{fonts,icons,backdrop,data}` are synced from `app/web/public` and
  git-ignored.
- Every path `app/decks/Dockerfile` copies from `app/web` is watched by `scripts/release_manifest.py`.
- The page-weight budget (163840 B gzip of scripts) holds for every page.
- Controllers are "included", never "tested".
- Commits are conventional (`feat(decks-site): …`), without AI attribution. Nothing is pushed or deployed.

## Review Focus

1. No WebGL, or the context lost: the entry shows the still mark and the copy; nothing throws (Task 1).
2. `prefers-reduced-motion`: no particle animation; the framed transition is a still frame, silent until asked
   (Tasks 1 and 2).
3. Leaving the full window by Escape or Close: the page scrolls again, where it was, with focus back on the button
   (Task 2).
4. A phone at 375 px: no route scrolls sideways and every control answers a tap (Task 7).
5. A controller search with no match, or typed in another case: a plain "no mapping" line; matches ignore case
   (Task 6).

---

### Task 1: The entry, cratemusic.app's hero

**Files:**
- Create: `app/decks/src/components/Entry.astro`, `app/decks/src/components/Statement.astro`, `e2e/entry.spec.ts`
- Modify: `src/layouts/Site.astro` (a `backdrop` prop: `"full"` on the home, `"dim"` elsewhere, with Base.astro's
  backdrop markup and styles and `initBackdrop`), `scripts/sync-web-assets.mjs` (also `backdrop`, `data`),
  `.gitignore`, `Dockerfile`, `src/pages/index.astro`, `e2e/download.spec.ts`
- Modify: `scripts/release_manifest.py`, `.github/workflows/test-deploy-tooling.yml`

**Interfaces:**
- Consumes: `initHero()` from `@crate-web/scripts/hero/mark` (needs `#field`, `.hero-pin .hero-sticky`,
  `.hero-copy [data-split]`, `img.mark-static`, `.mark-solid` with `.solid-*` layers, `.scrim`, optional
  `.statement p`, and fades the canvas as `.film` enters), `detectOS` from `src/lib/releases.ts`.
- Produces: `<Entry />` with `section#entry`, a `[data-download]` link (`data-linux`, `data-windows`) and a link to
  `#listen`; `<Statement />` with `section.statement`.

- [ ] **Step 1:** Write `e2e/entry.spec.ts`: the h1 reads "Your whole library as a DJ library." in the server HTML;
  "Needs a Crate server, 3.4.0 or later" shows; `/data/library-cloud.bin` and `/backdrop/shop-1920.jpg` answer 200;
  no page error. Without WebGL (`HTMLCanvasElement.getContext("webgl…")` stubbed to null): `.mark-static` reaches
  opacity 1. Reduced motion: `.mark-static` opacity 1 and `#field` stays at opacity 0. Move the hero assertions of
  `download.spec.ts` to `#entry [data-download]`.
- [ ] **Step 2:** `npm run build && npx playwright test entry download`; expected: FAIL (no `#entry`).
- [ ] **Step 3:** Build the components from the mockup's markup, carry the mark, scan, sheen, pin and sticky styles of
  `app/web/src/components/Hero.astro` into `Entry.astro`, add the Dockerfile `COPY` lines for
  `app/web/src/scripts/field/`, `app/web/src/scripts/hero/`, `app/web/public/backdrop/`, `app/web/public/data/`, and
  the same patterns to the `decks-site` ImageSpec and the deploy-tooling triggers.
- [ ] **Step 4:** Run the site's `npm test`, `build`, `playwright test entry download`, and
  `pytest app/tests/test_release_manifest.py app/tests/test_deploy_release_commands.py`; expected: PASS.
- [ ] **Step 5:** Commit `feat(decks-site): open on cratemusic.app's particle hero`.

### Task 2: The transition in a frame

**Files:**
- Create: `src/lib/hero/captions.ts`, `captions.test.ts`, `src/components/Listen.astro`, `src/styles/listen.css`,
  `e2e/listen.spec.ts`
- Delete: `src/components/Hero.astro`, `src/styles/hero.css`, `e2e/hero.spec.ts`
- Modify: `src/pages/index.astro`, `e2e/{missing-audio,visibility,reduced-motion,frame-rate,mobile,smoke}.spec.ts`

**Interfaces:**
- Produces: `captionAt(plan: DemoTransition["plan"], tS: number): "entry" | "bass" | "exit" | null` (null before
  `startS`; "entry" to `bassHandoffS`, or to the middle when null; "bass" to `endS`; then "exit").
- Produces: `<Listen heading={string} />`: `section#listen.film` with `data-frames`, `[data-step="entry|bass|exit"]`
  captions (`.is-on`), the stage's selector and Listen, `[data-expand]` "Show the whole window", `[data-close]`, and
  a `listen:select` `CustomEvent<string>` it obeys (a demo id).

- [ ] **Step 1:** Write `captions.test.ts` (the four ranges with `bassHandoffS` 25 and with null) and
  `listen.spec.ts`: silent on load and no audio playing; three demos in the Global Constraints order; switching
  changes the title; the toolbar and decks are hidden in the frame; "Show the whole window" shows them over the page
  and locks scroll; Escape and Close restore `scrollY`, unlock and focus `[data-expand]`. Port the other specs to
  `#listen` (scroll it into view first).
- [ ] **Step 2:** `npm test` and `playwright test`; expected: FAIL.
- [ ] **Step 3:** Move Hero.astro's script into `Listen.astro` (player, stage, perf guard, load errors), run the loop
  only while the section is in view and the tab visible, and pause audio when it leaves. The frame is 520 px high
  (560 px under 760 px width) with `.app > :first-child` and `.app > .decks` hidden; the full window is the frame
  fixed over the page, and the stage is rebuilt on each change of size mode.
- [ ] **Step 4:** Run everything; expected: PASS, including the 50 fps measure on the framed view.
- [ ] **Step 5:** Commit `feat(decks-site): the transition in a frame, with its captions`.

### Task 3: Features on the home, and the four feature pages

**Files:**
- Create: `src/data/features.ts`, `features.test.ts`, `src/components/Features.astro`,
  `src/components/DownloadCall.astro`, `src/pages/[feature].astro`, `e2e/features.spec.ts`
- Delete: `src/components/WhatItIs.astro`
- Modify: `src/data/nav.ts` (Features `/#features`, Transitions `/transitions`, Controllers `/controllers`, Releases
  `/releases`, Docs `https://docs.cratemusic.app/decks`, Download `/#download` accent), `src/pages/index.astro`,
  `src/layouts/Site.astro` (footer in the layout), `e2e/sections.spec.ts`

**Interfaces:**
- Produces: `FEATURES: Feature[]`, `Feature = { slug: "smart-mix" | "library" | "stems" | "everything-else"; title;
  card; lede; blocks: { heading: string; text: string }[]; shots: string[] /* ids in SHOTS */; manual: string /* a
  docs.cratemusic.app/decks URL */ }`.
- Produces: `shotById(id: string): ShowcaseShot` in `src/data/shots.ts`.

- [ ] **Step 1:** Write `features.test.ts` (four slugs; every shot id resolves; every manual URL starts with
  `https://docs.cratemusic.app/decks/`) and `features.spec.ts`: `/smart-mix`, `/library`, `/stems`,
  `/everything-else` answer 200 with one h1, a manual link and a link to `/#download`; `/stems` contains "macOS 14",
  "13.4" and "off by default"; `/library` contains "off by default"; `sections.spec.ts` expects four cards linking to
  the four pages and links to Transitions, Controllers, Releases and the manual.
- [ ] **Step 2:** Run; expected: FAIL.
- [ ] **Step 3:** Write the content from the crate-decks README (Features section) and release notes, claim by claim;
  `/smart-mix` shows shots `smart-mix`, `plan`; `/library` `library`, `compatibles`; `/stems` `stems`. Cards and the
  reference row follow the mockup.
- [ ] **Step 4:** Run; expected: PASS.
- [ ] **Step 5:** Commit `feat(decks-site): the feature pages`.

### Task 4: The Transitions page

**Files:**
- Create: `scripts/add-demo-facts.mjs`, `src/pages/transitions.astro`, `e2e/transitions.spec.ts`
- Modify: `src/lib/demo.ts`, `demo.test.ts`, `src/data/demos/*.json`

**Interfaces:**
- Produces: optional `DemoTransition.facts = { curve: "equal-power" | "dj-blend"; lockedShare: number /* 0..1 */;
  beatClashS: number; voiceOnVoiceS: number; levelStepLu: number; dipLu: number }`, validated by `parseDemo`.
- `node scripts/add-demo-facts.mjs <metrics.json> <pairs.json>` writes `facts` into each committed demo whose id is
  `<outgoing>-<incoming>` of a pair, from `metrics[pair]["decks-v3"]` and `pairs[].plans["smart-mix-v3"].curve`;
  it fails for a demo without a match. Inputs: `crate-agents/decks-demos/{metrics/metrics.json,pairs.json}`.

- [ ] **Step 1:** Tests: `demo.test.ts` accepts valid facts, refuses a share of 1.2 by name; `transitions.spec.ts`:
  one entry per demo with its length, keys, tempo, "Beats locked", "Voice over voice" and "Level dip" figures, a
  "Play this one" button that selects it in `#listen`, and a sentence saying how it was measured.
- [ ] **Step 2:** Run; expected: FAIL.
- [ ] **Step 3:** Implement, run the script, build the page around `<Listen />` (`listen:select`).
- [ ] **Step 4:** Run; expected: PASS.
- [ ] **Step 5:** Commit `feat(decks-site): what Smart Mix decided in each transition`.

### Task 5: Releases

**Files:**
- Create: `src/pages/releases.astro`, `e2e/releases.spec.ts`
- Modify: `src/lib/releases.ts`, `releases.test.ts`, `src/data/release.ts`, `src/data/release.fixture.json` (adds
  each release's `body`), `package.json` (`@astrojs/markdown-remark`, the version Astro installs)

**Interfaces:**
- Produces: `fetchReleases(fetchFn, opts?): Promise<ReleaseNote[]>`, `ReleaseNote = { tag; version; date /* ISO */;
  url; prerelease: boolean; notes: string /* markdown, may be empty */ }`, newest first, drafts and non `decks-v`
  tags left out; `loadReleases()` in `data/release.ts`, in the same mode as `loadRelease()`.

- [ ] **Step 1:** Tests: order, filtering and an empty body; `releases.spec.ts`: the latest shows its version, date,
  rendered notes (a table from the markdown) and five package links to the release; older releases list a
  link each.
- [ ] **Step 2:** Run; expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run, also `DECKS_RELEASES=live npm run build`; expected: PASS.
- [ ] **Step 5:** Commit `feat(decks-site): every release and its notes`.

### Task 6: Controllers

**Files:**
- Create: `scripts/extract-controllers.mjs`, `src/data/controllers.json`, `src/lib/controllers.ts`,
  `controllers.test.ts`, `src/pages/controllers.astro`, `e2e/controllers.spec.ts`

**Interfaces:**
- `node scripts/extract-controllers.mjs <crate-decks checkout> <tag>` reads `res/controllers/*.{midi,hid,bulk}.xml`
  at the tag with `git show`, takes `<info><name>` and `<author>`, the type from the extension, and writes
  `{ tag, mappings: { name; author; type: "MIDI" | "HID" | "USB bulk"; file }[] }`, sorted by name.
- Produces: `searchMappings(mappings, query: string, type: Mapping["type"] | "all"): Mapping[]` (case and accent
  insensitive, every word must match name or file).

- [ ] **Step 1:** Tests: `controllers.test.ts` for search (case, two words, type filter, no match);
  `controllers.spec.ts`: the page states the tag and the count in the JSON, typing "AKAI" narrows the list, "HID"
  filters, nonsense shows "No mapping matches", and the page says "included".
- [ ] **Step 2:** Run; expected: FAIL.
- [ ] **Step 3:** Write the script, run it on `decks-v1.0.0-beta`, build the page: every mapping in the HTML,
  filtered in the browser.
- [ ] **Step 4:** Run; expected: PASS.
- [ ] **Step 5:** Commit `feat(decks-site): the controller mappings Decks ships`.

### Task 7: The whole site

**Files:** Create `e2e/routes.spec.ts`; modify whatever it finds.

- [ ] **Step 1:** Write `routes.spec.ts`: for `/`, the four feature pages, `/transitions`, `/controllers`,
  `/releases`: 200, no page error, one h1, a canonical URL, every internal link answers 200, and at 375 px
  `scrollWidth <= 375`.
- [ ] **Step 2:** Run; fix what fails.
- [ ] **Step 3:** `npm test`, `build`, `budget`, `playwright test`, the two pytest files, `docker build` with
  `DECKS_RELEASES=fixture` and `curl` of every route and one audio range; expected: PASS, 200 and 206.
- [ ] **Step 4:** Commit `test(decks-site): every route, on desktop and phone`.
- [ ] **Step 5:** Diego measures the entry and the framed transition in Firefox at their real size.

## Later

The manual (`docs/decks/`, phase 4 of the design) is brought up to date in its own change, with the next Decks beta.
