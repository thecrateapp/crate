# decks.cratemusic.app Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Crate-styled one-page site for Decks at `decks.cratemusic.app` whose hero plays a real Smart Mix transition rendered by Decks, with Download for the visitor's OS.

**Architecture:** `app/decks` is an Astro site in the Crate monorepo built exactly like `app/ryoku` (the `@crate-web` alias onto `app/web/src`, `scripts/sync-web-assets.mjs`, its own nginx image behind Traefik, media outside git). The hero is a hand-built Canvas renderer driven by per-transition JSON exported from Decks' G4 render harness; the audio lives on the server under `/media/demos/`. Release data comes from the GitHub API at build time.

**Tech Stack:** Astro, GSAP, Lenis (the versions `app/web` pins), Canvas 2D, Vitest, Playwright, nginx, Docker/Traefik, ffmpeg; C++/GoogleTest in `thecrateapp/crate-decks` for the demo export.

**Spec:** `docs/plans/2026-11-30-decks-site-design.md`

## Global Constraints

- English only. The aesthetic is imported from `app/web` (`@crate-web/styles/tokens.css`, `base.css`, fonts, `Showcase`), never copied.
- Message: "Your whole library as a DJ library: Smart Mix plans the transition, Decks plays it." (wording may be polished, meaning unchanged; copy follows `content/voice/`). No emojis in UI text.
- Primary action: Download. The page states that Decks needs a Crate server: Crate 3.4.0 for the library, 3.5.0 for the full contract.
- Decks is credited as a fork of Mixxx under the GPL, with links to `https://github.com/thecrateapp/crate-decks` and `https://mixxx.org`.
- First release: tag `decks-v1.0.0-beta`. Releases are read from `GET /repos/thecrateapp/crate-decks/releases` (newest non-draft `decks-v*`, prereleases included), not `/releases/latest`, which skips prereleases.
- The hero is Canvas 2D (WebGL2 only if Canvas misses 50 fps); no video, no chart libraries; it honours `prefers-reduced-motion`.
- No audio and no screenshots in git: both are served from `/media/` (`/media/demos/`, `/media/shots/`), a mounted host directory, uploaded with `make decks-media-sync`.
- `app/decks` is not an npm workspace: `npm ci --prefix app/decks`. Dev port 5178.
- Commits: conventional (`feat(decks-site): ...`), no AI attribution. Monorepo branch `feat/decks-site`; Decks repo branch `feat/decks-demo-export`. PRs with `gh ... -R <repo>` always.

## Review Focus

1. Demo audio missing or failing to load (first deploy, a file not uploaded): the animation keeps looping, Listen is disabled with a short note, nothing throws. Task 5 adds `missing-audio.spec.ts`.
2. Safari, which cannot play Opus in WebM: the hero picks the AAC (`.m4a`) source. Task 5 tests `pickSource()` with a mocked `canPlayType`.
3. The tab hidden or the hero scrolled away while playing: audio pauses and the render loop stops. Task 5 adds `visibility.spec.ts`.
4. A visitor whose OS is unknown or unsupported (Linux ARM, ChromeOS, iPadOS): no wrong "for your system" package; all four are listed equally. Task 7 tests `detectOS()` with those user agents.
5. A phone-width, touch-only visitor: hero, selector and Download fit 375 px with no horizontal scroll and the selector works by tap. Task 6 adds `mobile.spec.ts`.

---

### Task 1: Scaffold `app/decks` on the Crate web foundation

**Files:** create `app/decks/{package.json,astro.config.mjs,tsconfig.json,vitest.config.ts,playwright.config.ts}`, `scripts/sync-web-assets.mjs`, `src/layouts/Site.astro`, `src/pages/index.astro`, `e2e/smoke.spec.ts`.

**Interfaces:** as `app/ryoku` (alias `@crate-web`, `dedupe`, `server.fs.allow`, `site: "https://decks.cratemusic.app"`); `index.astro` has six sections with ids `hero`, `what`, `mixxx`, `crate`, `download`, `footer`.

- [ ] **Step 1:** Write `e2e/smoke.spec.ts`: the page loads, the six ids exist, a `tokens.css` custom property resolves on `:root`.
- [ ] **Step 2:** Run it; expected: fail (no app).
- [ ] **Step 3:** Scaffold by mirroring `app/ryoku` (same dependency versions; scripts `dev` on 5178, `build` = `astro check && astro build`, `test`, `test:e2e`, `budget` = `node ../web/scripts/check-budget.mjs dist 163840`).
- [ ] **Step 4:** `npm ci --prefix app/decks`, build, `test:e2e`; expected: pass.
- [ ] **Step 5:** Commit `feat(decks-site): scaffold app/decks on the Crate web foundation`.

### Task 2: Demo export from the G4 harness (crate-decks repo)

**Files:** create `src/test/crate/demobundle.{h,cpp}`, `src/test/crate/demobundle_test.cpp`; modify `src/test/crate/decksg4render_test.cpp`, `CMakeLists.txt` (test list). No Mixxx file is touched.

**Interfaces:** `crate::test::writeDemoBundle(const QString& dir, const DemoInput& in) -> bool` writes `dir/demo.json` and `dir/mix.wav` (the main output, 48 kHz stereo float as rendered). `DemoInput` = the render's per-callback trace (time, each deck's gain, low EQ, crossfader), the plan (start, end, entry point, bass handoff time or none, mode), both tracks' title/artist/BPM/Camelot key, and each deck's solo output. `demo.json` schema `decks-demo/1`: `{ schema, id, mode, durationS, outgoing, incoming, plan: { startS, endS, entryS, bassHandoffS|null }, curves: { rateHz: 30, gainOut[], gainIn[], lowOut[], lowIn[], xfader[] }, waveform: { rateHz: 100, out[], in[] } }`; curves resampled from the trace, waveform = peak of each deck's solo output per 10 ms, 0..1. When `CRATE_DECKS_DEMO_OUT` is set, `CrateDecksG4Render.RendersAutoDJTransitions` writes one bundle per rendered pair under it (id = `<outgoing-uid>-<incoming-uid>`).

- [ ] **Step 1:** Write `demobundle_test.cpp`: `WritesCurvesAt30HzFromTrace` (a synthetic 2 s trace at 1024-frame callbacks gives 60 samples matching the trace at those times), `WaveformPeaksPer10ms`, `JsonHasSchemaAndBothTracks`, `NoBassHandoffWritesNull`.
- [ ] **Step 2:** Run `build/mixxx-test --gtest_filter='DemoBundleTest.*'`; expected: fail.
- [ ] **Step 3:** Implement `writeDemoBundle` and the env hook in the harness.
- [ ] **Step 4:** Run the unit tests (pass); render one existing G4 pair with the env set against the dev stack and check the bundle by eye (curves cross where the plan says).
- [ ] **Step 5:** Commit `test(decks): export a demo bundle from the G4 render harness`; push, PR, merge on green.

### Task 3: Package demos for the site

**Files:** create `app/decks/scripts/package-demo.mjs`, `app/decks/src/lib/demo.ts`, `app/decks/src/lib/demo.test.ts`, `app/decks/src/data/demos/.gitkeep`.

**Interfaces:** `demo.ts` exports the `DemoTransition` type (the `decks-demo/1` schema plus `title: string`, `credits: string`, `audio: { webm: string; m4a: string }`) and `parseDemo(json: unknown): DemoTransition` (throws on a wrong schema, a curve whose length is not `durationS * 30` ± 1, or values outside 0..1). `package-demo.mjs <bundleDir> --title <t> --credits <c> --out-json src/data/demos --out-media <dir>`: ffmpeg `loudnorm` to -16 LUFS integrated, Opus 128 kb/s in WebM and AAC 160 kb/s in M4A named `<id>.webm` / `<id>.m4a` into `--out-media`, and `<id>.json` (validated with `parseDemo`) into `--out-json` with `audio` paths under `/media/demos/`.

- [ ] **Step 1:** Write `demo.test.ts`: a valid fixture parses; wrong schema, short curve and an out-of-range gain each throw with the field name.
- [ ] **Step 2:** Run `npm run --prefix app/decks test`; expected: fail.
- [ ] **Step 3:** Implement `demo.ts` and the script; run the script on Task 2's bundle into a temp dir and probe the outputs with `ffprobe` (codec, duration within 0.1 s of `durationS`).
- [ ] **Step 4:** Tests pass. The generated JSON may be committed (derived data); the audio is never added to git.
- [ ] **Step 5:** Commit `feat(decks-site): package Decks demo renders for the site`.

### Task 4: Hero frame model

**Files:** create `app/decks/src/lib/hero/frame.ts`, `frame.test.ts`.

**Interfaces:** `frameAt(demo: DemoTransition, tS: number): HeroFrame` with `HeroFrame = { tS; progress /*0..1*/; gainOut; gainIn; lowOut; lowIn; xfader; phase: "before" | "overlap" | "after"; bassHandedOff: boolean; waveOut: { center: number; peaks: Float32Array }; waveIn: { center: number; peaks: Float32Array } }` (linear interpolation between 30 Hz curve samples; `tS` wraps at `durationS` for the loop; waveform windows of 8 s centred on each deck's play position).

- [ ] **Step 1:** Write `frame.test.ts`: at `plan.startS` the phase turns `overlap`; at `bassHandoffS` `bassHandedOff` flips; interpolation halfway between samples is the mean; `tS = durationS + 1` equals `tS = 1`; gains stay in 0..1.
- [ ] **Step 2:** Run; expected: fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run; expected: pass.
- [ ] **Step 5:** Commit `feat(decks-site): hero frame model from a demo's curves`.

### Task 5: Hero renderer, audio and fallbacks

**Files:** create `app/decks/src/lib/hero/{render.ts,player.ts,perf.ts}`, `player.test.ts`, `perf.test.ts`, `src/components/Hero.astro`, `e2e/{hero,missing-audio,visibility,reduced-motion,frame-rate}.spec.ts`.

**Interfaces:**

- `drawFrame(ctx: CanvasRenderingContext2D, frame: HeroFrame, theme: HeroTheme, size: { w; h; dpr })`: two decks with waveforms, the crossfader, the plan lane between them (gain curves, bass handoff marker, entry point, playhead). Colours and fonts come from `HeroTheme`, read once from the CSS custom properties of `tokens.css`. The layout follows the approved Decks mockups (crate-decks design work).
- `createPlayer(audio: HTMLAudioElement, demo: DemoTransition): { play(); pause(); time(): number; ready: Promise<boolean> }`: `time()` is `audio.currentTime` while playing, a wall-clock loop otherwise.
- `pickSource(canPlay: (mime: string) => string): "webm" | "m4a"` prefers `audio/webm; codecs=opus`.
- `perfGuard({ thresholdFps: 50, windowMs: 2000, onDegrade })`, fed each frame's timestamp.
- `Hero.astro`: the canvas, the Listen button, the selector (one button per demo), and the copy (positioning line, Download for the visitor's OS, "Needs a Crate server") in the HTML, revealed on scroll. A still-image fallback, `/media/shots/hero-still.webp`.

- [ ] **Step 1:** Write `player.test.ts` (`pickSource` with Safari-like and Chrome-like `canPlayType`; `time()` follows `currentTime` while playing and loops when paused) and `perf.test.ts` (sustained 40 fps over 2 s calls `onDegrade` once; 60 fps never does).
- [ ] **Step 2:** Run; expected: fail.
- [ ] **Step 3:** Implement the libs and `Hero.astro`:
  - the render loop runs on `requestAnimationFrame`, paused by `IntersectionObserver` and `visibilitychange`;
  - reduced motion draws `frameAt(demo, durationS / 2)` once, with no loop;
  - `onDegrade` swaps to the still image.
- [ ] **Step 4:** Write the specs, then run them; expected: pass with a fixture demo.
  - `hero`: no audio plays on load; Listen starts playback; the selector switches demo and title.
  - `missing-audio`: route `/media/demos/**` to 404; the canvas animates, Listen is disabled with a note, no page error.
  - `visibility`: hide the page; audio paused, no new frames.
  - `reduced-motion`: a single still frame, no rAF loop.
  - `frame-rate`: Chromium, 1280×800, 10 s; average ≥ 50 fps, no frame gap > 100 ms.
- [ ] **Step 5:** Commit `feat(decks-site): the hero, a transition you can hear`.

### Hero rebuild after the approved mockup (2026-12-04)

Replaces the renderer of Tasks 4 and 5. The first hero did not show Decks; Diego approved an HTML mockup
(`site-hero.html`: the main window with the Smart Mix plan where the library is) as the spec, and confirmed it
smooth on their machine (Firefox, 3840 x 2400 at 90 Hz) only once nothing was painted per frame.

- Kept: the `decks-demo/1` pipeline (Tasks 2 and 3), `perf.ts`, `pickSource()`, and the Review Focus specs.
- Removed: `render.ts`, `frame.ts` and the fixture transitions in the selector.
- **H1. Demo data:** `waveform.outRms`/`inRms`, and `grid { periodS, downbeatS }`, which `package-demo.mjs`
  estimates from the overlap's onsets (the export has no beats yet). Unit tests.
- **H2. Clock:** the picture runs on the frame's timestamp; with sound it is steered to the audio, which Firefox
  reports in 40 ms steps. Unit tests.
- **H3. Mix state:** a pure function from a demo and a time to what every part shows (texts, lanes, meters,
  knobs, bar and beat). Unit tests.
- **H4. Skin and stage:** the mockup's markup, widgets and styles, scoped to the hero. Per frame only transforms,
  opacities and changed text: waveform strips are canvas tiles painted once, SVG widgets at most 20 times a second.
- **H5. Hero:** Listen, selector, copy on scroll, the fallbacks and the e2e specs.
- Acceptance: the specs, the 50 fps measure, and a measure in Diego's own Firefox at its real size (headless
  figures hid the stutter twice).

### Task 6: Review gate, then the other sections

- [ ] **Step 1: Review gate.** Package one existing G4 pair (Tasks 2–3) and serve the site locally (`npm run --prefix app/decks dev`). Diego approves the hero against the Decks look (the approved mockup is the spec) before anything else is built; iterate Tasks 4–5 until he does.
- [ ] **Step 2:** Capture the skin screenshots with Decks' offscreen capture harness (the V3 `CrateViews` capture): decks with a Smart Mix plan, the Crate library, Compatibles with the Camelot wheel, stems, preferences. Save them as WebP into `media/decks/shots/` (outside git) and register them in `src/data/shots.ts` (`{ id; alt; src: "/media/shots/<id>.webp" }`).
- [ ] **Step 3:** Write `e2e/{sections,mobile}.spec.ts`:
  - the three pillars with their shots, through the web's `Showcase`;
  - the Mixxx block links to both repositories and says GPL;
  - the Crate block links `https://cratemusic.app` and `/install`, and names Crate 3.4.0 and 3.5.0;
  - the footer credits Mixxx, Solar (CC BY 4.0), the fonts (OFL) and every demo's artists from `src/data/demos/*.json`;
  - at 375 px, `scrollWidth <= 375` and the selector works by tap.
- [ ] **Step 4:** Build `src/components/{WhatItIs,BuiltOnMixxx,PoweredByCrate,SiteFooter}.astro` on the web's tokens and copy from `content/voice/`; run the specs, `budget` and the web's design checks (`.agents/skills/web-design-guidelines/`: links, contrast, focus); expected: pass.
- [ ] **Step 5:** Commit `feat(decks-site): what it is, Mixxx, Crate and footer sections`.

### Task 7: Download from the latest release

**Files:** create `app/decks/src/lib/releases.ts`, `releases.test.ts`, `src/data/release.fixture.json`, `src/components/Download.astro`, `e2e/download.spec.ts`.

**Interfaces:**

- `fetchRelease(fetchFn: typeof fetch, opts?: { repo?: string; tagPrefix?: string }): Promise<Release>`:
  - reads `/repos/thecrateapp/crate-decks/releases?per_page=20` and picks the newest non-draft tag starting with `decks-v`;
  - maps assets by name: `.AppImage` → `linux-appimage`, `.deb` → `linux-deb`, `-arm64.dmg` / `-x86_64.dmg` → `macos-arm64` / `macos-x86_64`, `.msi` → `windows`;
  - takes sizes from the API and SHA256 from the release's `SHA256SUMS*.txt` assets;
  - throws on no matching release, a missing package kind or a missing checksum.
- `Release = { tag; version; url; notesUrl; packages: Package[] }`, `Package = { kind; name; url; size; sha256 }`.
- `detectOS(ua: string, platform?: string): "linux" | "macos" | "windows" | "unknown"`; iPadOS, ChromeOS and Linux ARM give `unknown`.
- Build mode `DECKS_RELEASES`: `live` (default for the image) or `fixture` (dev, tests, and CI before the first release).

- [ ] **Step 1:** Write `releases.test.ts`: the fixture maps to five packages with checksums; a draft is skipped and a prerelease is taken; a missing `.msi` throws naming it; `detectOS` for Windows, macOS (Intel and Apple Silicon UA), Ubuntu, iPadOS, ChromeOS, Linux aarch64.
- [ ] **Step 2:** Run; expected: fail.
- [ ] **Step 3:** Implement. `Download.astro` shows:
  - the visitor's package first (client-side `detectOS`), and the others below with size and SHA256;
  - the Gatekeeper and SmartScreen notes, and PipeWire/ALSA for the AppImage;
  - links to all releases and to the notes.

  The hero's Download button uses the same data.

- [ ] **Step 4:** Write `download.spec.ts` (fixture mode: each link equals the fixture's asset URL; an unknown UA lists four equal packages); run all tests; expected: pass.
- [ ] **Step 5:** Commit `feat(decks-site): download the latest Decks release`.

### Task 8: Image, routing and media (no deploy)

**Files:** create `app/decks/Dockerfile`, `app/decks/nginx.conf`; modify `docker-compose.project.yaml` (service `crate-decks-site`), `Makefile` (`decks-media-sync`), the release/deploy places `crate-ryoku-site` appears (`grep -rn crate-ryoku-site` outside `.github/`).

**Interfaces:** as `crate-ryoku-site`:

- Traefik router `decks`, rule `Host(decks.cratemusic.app)` in backticks, `websecure`, `letsencrypt`.
- Volume `./media/decks:/usr/share/nginx/media:ro`.
- nginx `location /media/ { alias /usr/share/nginx/media/; expires 30d; }`, plus `audio/webm` and `audio/mp4` types and byte-range support.
- `make decks-media-sync SRC=<dir>`: `rsync -av --chmod=D755,F644` into `$(SERVER_PATH)/media/decks/`, never `--delete`.
- The Dockerfile takes `DECKS_RELEASES` as a build arg.

- [ ] **Step 1:** Build the image locally with `DECKS_RELEASES=fixture`, run it with a temp media dir holding one `.webm`, `curl -fsS` `/` and `curl -r 0-99` on the audio; expected: fail before the files exist.
- [ ] **Step 2:** Write the Dockerfile and `nginx.conf`; rerun; expected: 200 and 206.
- [ ] **Step 3:** Add the compose service and the Make target; run the deploy-tooling tests and `docker compose -f docker-compose.project.yaml config`.
- [ ] **Step 4:** Commit `feat(decks-site): ship app/decks as crate-decks-site behind decks.cratemusic.app`; push, PR, merge on Diego's word (the "factory checks" ruleset applies).

### Task 9: The real demos

- [ ] **Step 1:** Extend `tools/smart-mix-eval/decks_g4/select_pairs.py` with `--best N`. It ranks every planned edge of the dev library's test set (the "Spike ·" tracks and the G3 sets) by:
  - plan score;
  - beatmatch with bass handoff;
  - Camelot compatibility;
  - G4 metrics (beat phase in the overlap, voice on voice, EBU R128 steps).

  Add a test in `tests/test_decks_g4.py` that the ranking puts a clean beatmatch pair above a clashing one.

- [ ] **Step 2:** Render the top 8 with Task 2's export; package them with Task 3 into a local preview.
- [ ] **Step 3: Review gate.** Diego listens and picks two or three (a long blend, a beatmatch with bass handoff, an industrial pair), with the titles and credits to show.
- [ ] **Step 4:** Commit the chosen demos' JSON; `make decks-media-sync SRC=<audio dir>` once Diego authorises the upload.

### Task 10: Launch (G6)

- [ ] **Step 1:** When `decks-v1.0.0-beta` exists, add the `build-decks-site` job to `.github/workflows/build-images.yml`:
  - mirror `build-ryoku-site`;
  - change detection on `app/decks/**` and `app/web/src/styles/**`;
  - build arg `DECKS_RELEASES=live`;
  - a trigger to rebuild on a new Decks release: `repository_dispatch` from the Decks release workflow, or a daily schedule (Diego chooses).
- [ ] **Step 2:** Diego creates the `decks.cratemusic.app` DNS record; media synced (shots, demos, `hero-still.webp`).
- [ ] **Step 3:** Merge and let the image build. On Diego's word, run `make deploy-preflight VERSION=<sha>` then `make deploy VERSION=<sha>`. Verify `https://decks.cratemusic.app`: the hero silent then Listen, each demo, Download links, mobile, reduced motion. Record it in the Crate handoff.
- [ ] **Step 4:** Then the related designs: the link from `cratemusic.app` and the blog post about building Decks.
