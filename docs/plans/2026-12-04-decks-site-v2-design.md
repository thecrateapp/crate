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

| Route | What it holds | Source |
| --- | --- | --- |
| `/smart-mix` | Who plans and who plays; Auto DJ mode and guidance while mixing by hand; the plan view's lanes; the live mix on the decks | README, captures |
| `/library` | The Crate library, DJ search, cache and offline sets, progressive playback (off by default), Compatibles, Radio, Music Paths, what is written back | README, captures |
| `/stems` | Separation on your computer, the model download, GPU options, macOS 14 (Apple silicon) or 13.4 (Intel), shared stem files, stems in the decks; stem actions in transitions are off by default | README, captures |
| `/everything-else` | Controllers, effects, sound, recording, broadcasting, vinyl control, hybrid laptops | README, manual |
| `/transitions` | Each published demo with its player, what Smart Mix decided (entry, length, curve, keys, tempo) and the measured numbers, weak ones included | demo JSON, plus the G4 metrics added to it at packaging |
| `/controllers` | The mappings Decks ships, searchable by maker and model, MIDI or HID. "Included", never "tested" | a committed JSON extracted from `res/controllers/` of the released tag by a script |
| `/releases` | Every Decks release: notes, packages and checksums of the latest, links for older ones | GitHub releases at build time, extending `lib/releases.ts` |

Every feature page ends with Download and its manual page. The manual stays at `docs.cratemusic.app/decks`; it is
not duplicated, and it is brought up to date (verified 2026-11-10, before stems and the live mix). No accounts,
forum or blog of its own; posts about Decks go to cratemusic.app's blog.

## Launch

The captures and the hero show the live mix on the decks (Smart Mix line, mix marks, phrase rule, "Cached"), which
`decks-v1.0.0-beta` does not have: it merged afterwards (crate-decks#70). The site goes live with the next beta, so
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
