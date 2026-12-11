# decks.cratemusic.app, second design: product and reference

Status: scope agreed with Diego on 2026-12-04 (a product site with reference pages, and the three transitions he
picked). The home mockup and this document await his review. It amends `2026-11-30-decks-site-design.md`: whatever
is not changed here stays.

## Why

The first home opened on a full screen of Decks mid-transition. It was overwhelming and said what Decks is only
after a scroll. The site should also be somewhere a DJ comes back to, not a leaflet.

## Home

The approved mockup (`crate-agents/decks-mockups/home-v2`, not in git) is the spec for layout and motion.

1. **Entry**, cratemusic.app's hero as it is: the record-shop backdrop, the library cloud condensing into the mark,
   the extruded mark following the pointer, and on scroll the burst back into the cloud. The code is imported from
   `app/web` (`scripts/hero/mark`, `scripts/field`), not copied. Copy: "Your whole library as a DJ library." /
   "Smart Mix plans the transition, Decks plays it." / Download for the visitor's system and "Hear a transition" /
   the version and "Needs a Crate server, 3.4.0 or later".
2. **Statement**, formed by the same particles: two short paragraphs on what Decks is.
3. **Hear it**: the transition in a frame, reduced to the two waveforms and the Smart Mix plan, with three captions
   (entry, bass swap, exit) that light up as it passes. "Show the whole window" opens Decks' full window over the
   page; Escape or Close returns. Transitions, in this order: Caribou into Front 242, SDH Semiotics Department of
   Heteronyms into Sister Machine Gun, Om Unit into Turnstile. It animates and sounds only while in view; reduced
   motion shows a still frame.
4. **Features**: four cards leading to their pages, and a row leading to Transitions, Controllers, Releases and the
   manual.
5. Built on Mixxx, Powered by Crate, Download and the footer, as built.

The mark is Crate's until Decks has its own. That logo is a separate design; adopting it means one SVG and a logo
path parameter in `app/web`'s hero.

## Pages

Amended with Diego on 2026-12-04, after he saw the first feature pages: the site moves from marketing towards
engineering, shorter than Crate's blog. A feature page explains how the feature is built, organised around its own
mechanism (no fixed blog template), in roughly 1,000 to 1,500 words: diagrams, a few code excerpts, what was
measured with its caveats, limits, and the files involved. Every statement traces to code at a pinned commit of
`crate-decks` or to a report; excerpts are generated from that commit by a script, never retyped. Engine classes
Decks inherits are named as the code names them. At most one capture per page.

| Route | What it explains | Sources |
| --- | --- | --- |
| `/smart-mix` | The plan the server answers, its local checks, the director that plays it, the curves and the bass swap, what the decks show; measured against Crate's Android player | `src/crate/smartmix/`, the contract, the G4/G4b report (after-fix figures, §12; limits, §9) |
| `/library` | The library mirror, DJ search, download by ranges and playing while downloading, the cache, the analysis import | `src/crate/library/`, `src/crate/cache/`, `src/crate/analysis/` |
| `/stems` | Separation on the machine, the stem files, stems in the deck, refining a plan | `src/crate/inference/`, `src/crate/stems/`, the STEM-G2 report (second round) |
| `/living-with-a-fork` | Replaces "The rest of a DJ app": own code kept apart, the patched files, the brand layer, design tokens, CI and packaging; the cherry-pick policy and how features of upstream come, case by case | `AGENTS.md`, `docs/mixxx-merges.md`, `CRATE_PATCHES.md` |

`/smart-mix` is written first, as the model page, and the other three follow Diego's review of it.
`/transitions`, `/controllers` and `/releases` stay as built. The manual stays at `docs.cratemusic.app/decks`, and
the client-server contract is linked, not repeated. No accounts, forum or blog of its own.

On the home, the four cards become an index of these pages, one line each; the bar carries them; blocks that read
as a leaflet are trimmed. The particles, the transition and Download stay.

## Launch

The captures and the hero show the live mix on the decks (Smart Mix line, mix marks, phrase rule, "Cached"), which
`decks-v1.0.0-beta` does not have: it comes after it (crate-decks#70). The site goes live with the next beta, so
that what it shows is what it offers.

## Technical

- Astro, several pages, one layout with a navigation of its own and the footer.
- The image also copies `app/web/src/scripts/field/`, `scripts/hero/`, `public/backdrop/` and `public/data/`;
  `scripts/release_manifest.py` watches the same paths.
- The page-weight budget applies to every page.
- The particle hero is WebGL: accepted by a measure in Diego's own Firefox at its real size, as the first hero was.

## Tests

- Vitest: the release list, the controller extraction, the caption steps against a demo's plan.
- Playwright: every route loads without errors; the hero degrades to the still mark without WebGL and with reduced
  motion; the transition is silent until asked, pauses out of view and opens and closes the full window; the
  controller search; a 375 px pass over every page.

## Phases

1. Home.
2. The four feature pages.
3. Transitions, controllers and releases.
4. The manual.

## Open

- Decks' own logo.
- What rebuilds the site when a Decks release appears (`repository_dispatch` from the release workflow, or a daily
  schedule).
