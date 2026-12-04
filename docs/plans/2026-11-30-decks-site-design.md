# decks.cratemusic.app: Design

Status: design agreed with Diego on 2026-11-30, section by section. Implementation plan to follow once this spec is
approved.

## Goal

A site for **Decks**, Crate's desktop DJ app (a GPL fork of Mixxx, repository `thecrateapp/crate-decks`), at
`decks.cratemusic.app`. Its audience is DJs, bedroom and gigging, arriving from r/Beatmatch, r/DJs, r/Mixxx and
Instagram (`content/voice/positioning.md`). The site's job: let a DJ hear what Decks does in a few seconds, make the
Crate server requirement plain, and get them to download Decks or set up Crate.

Message, from the positioning doc: _"Your whole library as a DJ library: Smart Mix plans the transition, Decks plays
it."_ Final copy is written during implementation, following `content/voice/`.

The site is one more piece of the Crate universe (website, Listen, admin, `ryoku.cratemusic.app`): it follows the
Crate website's aesthetic exactly. English only, like `cratemusic.app`.

## Launch and primary action

- The site goes live with Decks' first public release, **`decks-v1.0.0-beta`** (gate G6 of the Decks plan). Before
  that it is built and reviewed, not deployed.
- Primary call to action: **Download**, the package for the visitor's OS first (AppImage or `.deb`, DMG, MSI), from
  the GitHub release.

## Honesty

- Decks needs a Crate server: Crate 3.4.0 for the library, 3.5.0 for the full contract (cues and corrections,
  `docs/technical/crate-decks.md`). The hero copy and the Download section say so; Powered by Crate explains it.
- Decks is a fork of Mixxx under the GPL; the site credits Mixxx and links the source.
- Unsigned packages: the Download section states the Gatekeeper (macOS) and SmartScreen (Windows) warnings plainly.

## Structure

One page, in this order.

### 1. Hero: a transition you can hear

- A full-screen web recreation of Decks' two decks in the `CrateDecks` skin, drawn with Canvas 2D or WebGL2 (design
  system v3, §3.5; no video, no chart libraries):
  - two waveforms moving;
  - the crossfader;
  - between the decks, the Smart Mix plan: gain curves, bass handoff and entry point, with a playhead running
    through it.

  The transition loops.

- **Sound needs a click** (browser autoplay rules): the hero starts silent, animated, with a visible
  "Listen to the transition" button; pressing it plays that transition's audio in sync with the picture. Audio stops
  when the hero leaves the viewport.
- **Copy appears on scroll**: no text over the hero at first; on scroll, the positioning line, **Download** for the
  visitor's OS and a "Needs a Crate server" line. The copy is in the HTML from the start, for search engines and
  screen readers.
- **Two or three transitions** with a discreet selector, each named with its tracks' title and artist (for
  example a long blend, a beatmatch with bass handoff, an industrial pair).
- **Smoothness** (the risk that removed Ryoku's animated hero):
  - the animation is computed in the browser from each transition's plan data and a light, precomputed waveform;
  - with `prefers-reduced-motion` the hero shows a still frame of the transition's midpoint;
  - on low-end devices, or when the frame rate falls under 50 fps, it switches to a still image with the Listen
    button;
  - a Playwright frame-time measure is an acceptance criterion (average ≥ 50 fps, no long stalls), plus Diego's
    look on his laptop.
- **What is shown is what sounded**: each transition's data comes from Decks' G4 render harness
  (`CrateDecksG4Render`, the real engine, AutoDJ processor and `SmartMixDirector`). The audio, the curves the
  director actually applied, the plan and the waveform all come from the same render.

### 2. What it is

Three or four sentences and three pillars, each with a real screenshot of the skin, through the Crate site's
`Showcase` component (as on `ryoku.cratemusic.app`):

- **Smart Mix in the decks**: Crate plans the transition; Decks' engine plays it, with beatmatch, bass handoff and
  gain.
- **Your whole library**: Crate's library to browse, DJ search, offline cache, Compatibles with the Camelot wheel.
- **Stems and the rest of a DJ app**: stems, cues synced with Crate, Auto DJ, MIDI and HID controllers, effects.

### 3. Built on Mixxx

A short, plain block: Decks is a fork of Mixxx, GPL, and stays free. Links to Decks' source and to Mixxx. Why it
exists: Mixxx is the engine, Crate brings the library and the brain. It is the credit the licence asks for, and it
builds trust with the Mixxx community.

### 4. Powered by Crate

What Crate is; Decks needs a Crate server; one command to install it (`cratemusic.app/install`); the minimum
versions; a prominent link to `cratemusic.app`.

### 5. Download

- The package for the visitor's OS first, the other three below, each with its size and SHA256.
- The Gatekeeper and SmartScreen warnings, and that the AppImage needs PipeWire or ALSA.
- Links to all releases and to the release notes.
- Release data is read from the latest GitHub release **at build time**. A new release triggers a rebuild.

### 6. Footer

`cratemusic.app`, Listen, Decks' repository, the blog. Credits: Mixxx (GPL), Solar icons (CC BY 4.0), the fonts
(OFL), and the demo tracks with their rights holders.

## Demo tracks and rights

- The tracks come from the dev library's test set: the 80 "Spike ·" tracks and the G3 sets, with audio and v10
  profiles. The pairs that **match best** are chosen: highest Smart Mix plan score, a beatmatch with bass handoff
  where possible, compatible keys, and a clean result on G4's automatic metrics (beat phase in the overlap, voice
  on voice, EBU R128 steps). Diego picks by ear among the best few.
- **Rights**: Diego confirmed on 2026-11-30 that he holds the rights or the artists' permission to publish these
  transitions on the site. The footer credits the artists.
- **The audio stays outside git.** The monorepo is public, and committing the audio would distribute it beyond the
  site. As with Ryoku's video, the audio lives on the production server in a directory mounted into the site's
  container and served by its nginx with long cache headers; a sync command uploads it without deleting anything
  else. Only derived data goes into git (plan, applied curves, light waveform, timing), and nothing in git reproduces
  the audio.

## Demo pipeline

1. Pair selection: a script over the dev stack (planner scores, G4 metrics) proposes the best pairs; Diego chooses.
2. Render: the G4 harness renders each chosen transition on the real engine and exports the mixed audio, the
   director's applied curves, the plan and a downsampled waveform.
3. Encode: Opus (WebM) and AAC (MP4, for Safari), loudness-normalised to a common target.
4. Package: one JSON per transition in `app/decks/src/data/demos/` (plan, curves, waveform, track names, artist
   credits); audio files to the server through the sync command.
5. Reproducible: one command regenerates everything when Smart Mix changes.

## Technical

- **`app/decks` in the Crate monorepo**: Astro, like `app/web` and `app/ryoku`. The aesthetic is imported, not
  copied: a Vite alias points at `app/web/src` for tokens, fonts, base styles and the components that fit
  (`Showcase`, navigation, footer). If the Crate site changes, this one follows.
- **Hero renderer**: hand-built Canvas 2D or WebGL2 per Crate's instrument rule; the Decks skin's look (colours,
  deck layout, plan view) is redrawn from `res/crate-design/tokens.json` and the approved Decks mockups, not
  screenshotted.
- **Deployment**, like `ryoku.cratemusic.app` and `docs.cratemusic.app`: a new service in
  `docker-compose.project.yaml` with a Traefik router `Host(decks.cratemusic.app)` and its certificate; the image
  builds in "Build & Push Docker Images" and deploys with `make deploy`. Diego creates the DNS record for
  `decks.cratemusic.app` and authorises the deploy.
- **Release data at build time**: the build reads the GitHub API for the latest `decks-v*` release (assets, sizes,
  SHA256 from the release's checksum files); if GitHub fails, the build fails rather than ship wrong links.

## Tests

- Vitest: the release reader (OS detection, asset mapping, GitHub failure), audio/animation sync, the reduced-motion
  and low-performance fallbacks.
- Playwright: the hero loads silent, Listen plays, the selector switches transitions, reduced motion shows a still
  frame, download links point at the release; the frame-time measure above.
- The Crate site's checks that apply (`.agents/skills/web-design-guidelines/`, links, contrast) and a page-weight
  budget excluding audio.

## Phases

1. **Hero mockup** in HTML with one transition's real data. Diego approves it before the rest is built (the approved
   mockup is the spec).
2. **The full site** with screenshots and placeholder download data.
3. **The real demos**: pair selection, renders, Diego's pick.
4. **Deploy** when `decks-v1.0.0-beta` exists (G6), on Diego's word.

## Related work (separate designs)

- **Link from `cratemusic.app`** to `decks.cratemusic.app` (navigation, the developers roadmap that mentions Decks,
  and possibly a section): small, designed when this site exists.
- **A blog post on cratemusic.app about building Decks** (the Mixxx fork, the spike, Smart Mix on the real engine,
  G4 against Android, progressive playback, packaging): its own outline and approval.

## Out of scope

- User documentation (the site links to `docs.cratemusic.app` when Decks has pages there).
- A blog of its own; languages other than English; accounts or forms.
- A hosted demo Crate server.
