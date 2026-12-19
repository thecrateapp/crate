# Crate v3 visual progress preview

Current Stack Map review: [standalone page](http://127.0.0.1:5186/review-stack-map.html).
The real Admin instrument uses sample data, selectable service neighborhoods and
an inspector; mobile switches between application and observability. Its scene
is shared with Storybook `Reviews/Admin/Stack Map`. Observed, degraded, stale and
unavailable samples make no backend requests. See the
[checkpoint evidence](../../docs/technical/evidence/observability/stack-map-visual-checkpoint.md).

A local review surface for the real `@crate/ui` components and current tokens. It uses fictional
music/library data, bundled brand fonts and the existing workspace tooling. No backend or login
is needed. It is separate from the Listen and Admin production entries.

From the repository root, after `npm install`:

```bash
npm run design-system:preview
```

Open <http://127.0.0.1:5186/#primitivas>. The preview adapts to desktop and mobile. Buttons pause
motion and move the StatNumber caption. System reduced-motion preferences are respected.

```bash
npm run design-system:preview:build
```

The optional static build is written to this directory's ignored `dist/` folder.

## Keep it current

- Extend this same page at each review checkpoint, using the actual component subpath imports.
- Add each new component's source file to the Tailwind `@source` list in `style.css`.
- Show useful states and working controls, with representative fictional data.
- Keep the approved specimens alongside additions so progress remains visible.
- Do not override a specimen's typography or state styling to improve the mockup.
- Check desktop/mobile layout, interactions and browser errors; record the checkpoint and pending
  CI/device QA in the handover. This preview does not replace production visual baselines.

Current: Checkpoint 1A approved by Diego on 2026-10-15: MonoLabel, StatusDot and StatNumber.
Checkpoint 1B approved by Diego on 2026-10-15: HairlineList / HairlineRow and CratePill / CrateChip.
Jump directly to <http://127.0.0.1:5186/#filas-y-chips> for the additions. Row selection and genre
filters are interactive; the reset action clears filters without toggle semantics.

## Browser smoke checks

```bash
npm run design-system:preview:test
```

Uses the installed Playwright Chromium by default. For a local Chrome installation instead:

```bash
PLAYWRIGHT_CHANNEL=chrome npm run design-system:preview:test
```

The checks cover desktop/mobile layout, real typography, 44px touch targets, row selection,
filter semantics and held-pointer reduced-motion behavior (both system and Crate preferences).
They run without screenshots or backend access; they do not approve the Linux CI visual baselines.

## GenrePill / Checkpoint 1C

Open <http://127.0.0.1:5186/#genre-pill> to review the retained genre component with percentages.
Uses the real GenrePill/GenrePillRow: artist profile, missing/0/100%, long names, selection and
independent removal. Removing a label leaves the other percentages unchanged. The v3 visual
treatment was approved by Diego on 2026-10-15; approved 1A/1B examples stay on the page.

## Keyboard focus / Checkpoint 1D

The next local review is <http://127.0.0.1:5186/#foco>. Use Tab / Shift+Tab to traverse standard,
primary, field and row controls; selecting the example text exercises the shared selection colours.
The mockup uses the same token/component focus rules as the apps. Following Diego's feedback,
the ring now matches the existing Listen search: 2px action cyan flush to controls and CTAs,
with an inset ring on clipped rows and menus. It animates on and off over 500 ms using the same
curve as the real search: fade plus expansion/contraction, without a delay. Rapid refocus reverses
from the current state. Reduced motion (system/Crate) and forced colours keep static focus.
Existing component shadows and hover/press transitions stay intact. Browser checks cover
initial/intermediate/final frames, exit after settled focus, interruption and preference changes,
alongside keyboard/pointer behaviour, offsets, real Select options, selection and touch targets.
Local verification and the pending visual/CI/device reviews are tracked in the handover.

Diego accepted the current 1D implementation provisionally to keep moving on 2026-10-15.
Further visual polishing of the focus fade is deferred; this is not final visual approval of
parity with Listen. Keep this specimen and revisit it in a later pass.

## Linux Admin reference captures / Checkpoint 1E

Open <http://127.0.0.1:5186/#base-admin> for the seven committed Linux CI Admin references,
before card/panel adoption. The gallery uses the actual baseline PNGs, so it works on a clean
clone. Each thumbnail opens its full-page image. Approved 1A–1C and provisional 1D remain visible.

Source: workflow run `38807507930`, renderer `c7e9e961`, Playwright 1.63.0 Noble on Linux x64.
The handover records the artifact digest and image review; `tests/visual/capture-manifest.json`
retains its original provenance. These are baseline references, not approval of a future restyle.

For advisory local rendering without changing baselines:

```bash
CRATE_VISUAL_SMOKE=1 PLAYWRIGHT_CHANNEL=chrome npm run test:admin-e2e -- --workers=1
CRATE_VISUAL_SMOKE=1 PLAYWRIGHT_CHANNEL=chrome npm run test:listen-visual -- --workers=1
```

Smoke mode writes only to ignored test results and does not compare or approve baselines. Both
capture configurations default to comparison-only mode; recording is rejected outside the pinned
Linux amd64 CI runtime. After publication approval, dispatch **Frontend Tests** on the published
branch with **update_visual = true**, review its artifact and manifest, then import the PNGs and
run comparison CI. Keep each checkpoint's new changes separate from the reviewed references.

On a Linux x86_64 host with Docker, `make visual-baselines SUITE=admin|listen|all` is the local
equivalent of that job: it runs the same pinned image with `CI=true`, `npm ci` and
`--update-snapshots --workers=2`, then writes `tests/visual/capture-manifest.json` with
`"source": "local"`. Review the changed PNGs as you would the CI artifact before committing.

## Admin card contrast / Checkpoint 1F

Open <http://127.0.0.1:5186/#contraste-admin> for the two real Admin surfaces changed by Task 1.0:
four Audio Profile KPI boxes and the image-crop modal. Each has a local **Before / With border**
comparison. The only product change adds `border border-border-quiet` to these two callsites.
The 1E gallery remains the committed Linux reference; it passes comparison CI in run `38808354069`.

Local comparison PNGs are optional, ignored review assets under
`.artifacts/admin-contrast/{before,after}/`. A clean clone displays explicit missing-image
placeholders until they are supplied. The before images were preserved before adding the borders. Canonical 1F captures are now imported and comparison CI passes in
run `38860652793`; these optional comparison assets remain advisory local renders.
Regenerate advisory after images from the current real components with:

```bash
CRATE_VISUAL_SMOKE=1 PLAYWRIGHT_CHANNEL=chrome npm run test:admin-e2e -- --workers=1 --grep 'quiet hairline'
```

Copy the resulting `admin-audio-profile-kpis.png` and `admin-image-crop-modal.png` from the two
ignored `test-results/admin-e2e/` test directories into `.artifacts/admin-contrast/after/`.
Do not overwrite the preserved before images with renders of the changed components. The tests
open deterministic analysis data and a synthetic crop image, then cancel without submitting an
upload. They check actual rendered borders against the quiet token.

The 1F canonical Linux review and comparison CI are complete, along with the local route
walkthrough recorded in the handover. The optional local comparison images remain advisory.
InstrumentPanel 1G below is approved and published as `473604f7`; its Linux captures are reviewed.

### Audio Profile target clarified — 2026-10-16

The existing 1F KPI comparison is a temporary repair to the legacy component, not the final design.
`#audio-profile-objetivo` shows Diego's supplied site reference, copied without alteration into
`references/admin-track-readout.png`. This is a visual reference, not a generated baseline or a
working TrackReadout. The final Task 3.9b component has large figures above rules, five feature
bars and a bipolar Bliss strip, without metric cards or icons, and uses the existing V3 tokens.
The image's LUFS label does not override the app's `dB` contract before validated integrated LUFS.

Admin V3 removes almost all icons, including redundant icons beside text actions/navigation;
Task 1b.8 plans the reviewed migration and limited functional exceptions. Listen/desktop icons
remain under their existing convention. The mockup retains the 1E Linux references and 1F local
comparisons without presenting either as the final Audio Profile design.

## InstrumentPanel / Checkpoint 1G

Open <http://127.0.0.1:5186/#paneles>. The specimen imports actual InstrumentPanel, the real Listen
Settings Section/ToggleRow, StatNumber and StatusDot. It shows a figure with readings, technical
metadata and a live/pause status; a working Settings switch; and a named section without a rule.
All specimen values are fictional and local. Resources/Settings are the first real app adopters.

Panels are open, with a top rule and typography. The old Settings fill/full-border recipe was
removed after spec review and Diego's spacing feedback. The preview checks computed transparency
and absence of side/bottom borders on the actual Section, plus mobile wrapping, status changes,
headings, the switch and overflow. Readings stay outside the polite status region. Compositions
leave space between measurements, explanatory text and controls. The primitive preserves its
parent's vertical spacing; a real Admin browser regression verifies the Resources/Metric Streams
24px gap so removing the old box does not collapse neighbouring sections.
The status slot shares the header's MonoLabel metrics in a flex wrapper, so it does not raise
the title baseline. Desktop/mobile checks compare rule-to-heading offsets; both remain 22px.

At 1G the cumulative browser suite had 28 checks. Two cases attach advisory `checkpoint-1g.png` images
under the ignored `.artifacts/design-system-preview/` output (desktop and 390px); they are not
canonical baselines. 1F is published with 33 reviewed Linux PNGs and green comparison CI in run
`38860652793`. Its local before/after gallery remains explicitly local. 1G is published as `473604f7`; its 33 Linux images from run `38864631250` are reviewed (seven
expected changes, 26 byte-identical). Full comparison CI passes in run `38865107324`. Preserve all earlier specimens.

## Meter / Checkpoint 1H

Open <http://127.0.0.1:5186/#meters>. Actual Meter/InstrumentPanel specimens show offline counts,
transcoding capacity with a limit tick, a working over-limit toggle, missing data and 1–4px
tracks. All values are fictional. Browser coverage checks desktop, 390px and forced colors;
`checkpoint-1h.png` attachments remain advisory, never committed Linux baselines.

Both apps adopt the real primitive: Offline count/byte readings and Admin Transcode Slots.
Their rows retain useful track width rather than squeezing into the old metric tiles. Missing
quota or native filesystem storage retains the byte readout; an unknown runtime never invents
capacity. Missing values use a labelled group with a described reading; valid meters expose
bounded range values and retain the actual reading in text.

1G is published with reviewed Linux images and green comparison CI. 1H is published as `6a5b3366`, with 35 reviewed Linux PNGs/provenance in `ef5e7f52`;
comparison/full frontend CI passes in run `38869556811`. Preserve earlier checkpoint examples.

1H local verification passes: 31 cumulative preview checks, including desktop/mobile/forced
colors, and real app browser checks (Admin 17, Listen 40 with four existing skips). The full frontend
unit/type/lint/build gates pass; see the handover for counts and unchanged bundle ceilings.
On this host, run full workspace unit suites sequentially with `--maxWorkers=2` and browser suites
with one worker; concurrent unrestricted runs saturated the machine. The mockup remains at :5186.

## Readout / Checkpoint 1I

Open <http://127.0.0.1:5186/#readout>. The actual primitive reserves 32ch while preview/confirm/reset
buttons distinguish visible text from its committed announcement. A second specimen has no
automatic announcement. All data is fictional; previous checkpoint examples remain.

The 33 cumulative browser checks include desktop/mobile width measurements, stable live markup
before confirmation and no horizontal overflow. `checkpoint-1i.png` attachments are advisory.
Listen adopts the EQ header and Admin the synchronization line; committed external modes also
end a pending manual preview. All 3,937 frontend unit tests, types/lints/builds/gates and bundle
budgets pass; spec/quality reviews approve. Full results are in the handover.
Diego approved 1I on 2026-10-16 and authorised publication/Linux captures and ProgressHairline 1.10.
Published `a80f396b`; 36 Linux images from run `38871597394` are reviewed/imported (33 unchanged,
two EQ headers changed, one new editor scene), published in `dd71eb72`. Comparison/full frontend
CI passes in run `38872274120`; preserve this specimen.

## ProgressHairline / Checkpoint 1J

Open <http://127.0.0.1:5186/#progreso>. Actual components show 1/2px traces, confirmed progress
with advance/reset controls and an indeterminate preparation that can be completed/restarted.
The 36% block follows the pinned site's 2.4s easing while onscreen and motion is allowed; it stays
static with reduced motion or unavailable observation. All data is fictional and prior examples remain.

The two new browser checks verify physical thickness/scale, width, overflow, completion/reset and
OS/Crate/intersection motion gates at desktop and 390px. `checkpoint-1j.png` attachments are advisory.
The percentage text aligns with the full track's right edge while keeping Readout's reserve;
the tests measure the actual text boundary at 50% and 75%, including Diego's alignment correction.
Real Tasks and Upload browser checks add four captures for the next approved Linux run. Scanner
progress is unit-tested; its existing component has no production route to capture in this tree.
Uploads show confirmed file bytes only for successful chunks; direct fetch requests remain
indeterminate rather than estimating a percentage. Existing upload requests and task streams remain.

All 3,962 unit tests, 35 cumulative preview checks, Admin 20 and Listen 42 browser checks pass
(four existing Listen skips). All type/lint/build/bundle/tooling gates and spec/quality reviews pass;
full results are in the handover. Capture the pending file queue rather than the tall Upload page
to keep fixed mobile chrome outside the focused progress image.
Diego approved 1J on 2026-10-16 and authorised publication/Linux captures and shared toasts 1.11.
Published `0660fbd2`; 40 Linux images from run `38876594597` are reviewed/imported (35 unchanged,
Tasks changed, four new progress scenes), published in `3f470ec6`. Comparison/full frontend CI
passes in run `38877216337`; preserve this specimen.

## Shared toasts / Checkpoint 1K

Open <http://127.0.0.1:5186/#toasts>. Actual Sonner uses the shared app config inside a locally
positioned stage. Saved, queued and failed examples are manual, use fictional copy and perform
no API requests; retry changes local feedback. These review examples persist until cleared;
production keeps the existing four-second default and per-call overrides.
`Probar pila` adds two examples so collapsed/expanded content can be reviewed; `Limpiar avisos`
dismisses both. Keyboard focus stays visible on cards and actions.

The shared card has a quiet border, panel radius, 380px maximum width, 12/16px padding, sans 14px
message and muted mono 11.5px description. Actions are ghost chips and default icons are absent.
Both real app mounts consume it without richColors, preserving positions and Listen's theme,
native-mode synchronization and mobile offset. `notify` remains Listen's API.

DS §5.10's contextual MonoLabel type words, task links and inline-first feedback remain pending
screen migrations. This is the configuration checkpoint. Browser checks cover the showcase at
desktop/390px and real Admin-save/Listen-Upload outcomes, including late Sonner colour/focus resets
and collapsed-stack visibility. All 3,971 units, 37 cumulative preview checks, Admin 21 and Listen
42 browser checks pass (four existing Listen skips); type/lint/build/budget/tooling gates and
spec/quality reviews pass.
Advisory PNGs are not canonical baselines. Three toast scenes are reviewed/imported from Linux run
`38880022435`, source `7b46021d`: all 43 PNGs/original manifest, including 40 unchanged images.
Diego approved 1K on 2026-10-16 and authorised commit/push, Linux captures and cleanup Task 1.12.
Published `7b46021d`, Linux references `181ca4d4`; comparison/full frontend CI `38880774591` passes.
Final verification and review results live in the
handover. Preserve this specimen.

## Unused shared components / Checkpoint 1L

Open <http://127.0.0.1:5186/#limpieza>. This checkpoint records a cleanup rather than a screen
redesign. Four shared components with zero production consumers are retired: OpsPageHero, OpsPanel,
OpsStatTile and ShowCard. Their app-local counterparts and the shared show types remain active.
Current InstrumentPanel, StatNumber and HairlineList render the inventory; retired components are
not imported into the showcase. Every earlier approved specimen remains available.

Desktop/390px checks verify the four entries, named panels/headings and no overflow. They caught
an ignored panel title prop; the showcase now uses the real label/heading API. Spec/quality reviews
pass. Preview 39 / Admin 21 / Listen 42 browser checks, types/lints/builds/budgets and design gates
pass. Unit verification and its focused stale-policy rerun are recorded precisely in the handover.
The 43 reviewed Linux PNGs/manifest stay unchanged. Diego approved 1L on 2026-10-16 and authorised
commit/push, Linux captures and continuation to Task 1.13. Preserve this specimen.
Published `2c90a6f2`; Linux recording `38883592145` confirms all 43 PNGs byte-identical to 1K.
The original manifest is imported; comparison CI is pending.

## Shared identity / Checkpoint 1M (local review)

Open <http://127.0.0.1:5186/#identidad>. Listen and Admin share the same identity and primitives;
only domain components/workflows differ. The sample uses real Settings controls and the real
functional preference migration against isolated memory. “Cargar preferencias antiguas” restores
reduced motion, disabled effects and compact density without changing the palette or writing to
localStorage/API. All previous approved specimens remain. 1M is uncommitted pending Diego's review.

1L is published as `2c90a6f2`; its 43 Linux PNGs are byte-identical to 1K. The original manifest
is imported in `bf1fa793`; comparison/full CI passes in `38885478542`.

1M verification: 41 cumulative preview browser checks pass, plus final desktop/390px advisory
section captures with actual controls. `checkpoint-1m-{desktop,mobile}.png` in ignored `.artifacts/`
records the complete section. Appearance passes 41 Chromium and 41 WebKit cases; WebKit tests use
macOS keyboard navigation and actual CSS capability checks without dropping outline assertions.
Spec/quality reviews approve. Native device QA and new Linux production captures remain pending.

Diego approved 1M on 2026-10-16 and authorised publication/Linux recording and continuation
with Task 1b.1. The next overlay/menu checkpoint will extend the same preview.

### Checkpoint 1M — publication and Linux capture verification

Published and pushed as `21873d24997ca53ca3218c891a8d70fae296cc78`. Linux recording
[38888497469](https://github.com/thecrateapp/crate/actions/runs/38888497469) passes. Artifact
`12040079621` has verified SHA256 `4fdf97def687772a3830bb34671a79d944fc6530f498470b7743edef38940731`.
The original manifest identifies that production SHA, Linux x64 and the pinned Playwright
`v1.63.0-noble` image. Of 33 PNGs, 31 are byte-identical; only desktop/mobile Settings change
to the approved three functional preferences. Both changed images are reviewed and imported.
The ten obsolete skin/light captures were explicitly retired in the production commit.
Capture/provenance commit `297daaa1` is pushed. Full Frontend Tests and Linux visual comparison
pass in [38889352392](https://github.com/thecrateapp/crate/actions/runs/38889352392).
Next assigned task: 1b.1 / Checkpoint 1N, shared overlays/menus and one ConfirmDialog; preserve
its visual review/publication stop.

## Checkpoint 1N — Shared overlays, local review

Open `http://127.0.0.1:5186/#capas`. The examples use real shared AppModal, nested ConfirmDialog,
Sheet, DropdownMenu, Popover and Tooltip. Confirmations accept the exact sample word VACIAR;
all changes stay in local sample state, with no API/localStorage writes. Prior specimens stay.

The close is one shared base in all four dialog/sheet routes: 40 px control, 24 px icon,
transparent hover and common keyboard focus. It sits 16 px from top/right and never overlaps
long titles. The sample input uses FormField with an 8 px label gap. Full forms remain 1b.2.

Focused tests cover keyboard/pending/typed/stacked focus, desktop/390 px close geometry,
identical size/hover, menus, long Sheet titles and absence of horizontal overflow/external
writes. Advisory section and open modal/confirm captures use `checkpoint-1n-*.png` in ignored
`.artifacts/`; canonical Linux images remain the 33 approved 1M references. SPEC and QUALITY
reviews pass. The later 1N–1P publication cut supersedes this local-only stop; new Linux
recording remains pending.

During development run focused tests only. Full validation runs once when development/the
phase closes, per Diego's 2026-10-16 instruction.

## Checkpoint 1O — Form foundations, local review

Open <http://127.0.0.1:5186/#formularios>. The sample uses actual shared Input, Textarea,
Select, Switch, Checkbox, SearchInput, FormField, SegmentedControl and AdminSelect. Edit the
collection name and blur for validation, try the debounced search and immediate clear,
keyboard selection, mixed checkbox and disabled/read-only fields. All values stay in sample
state; no library, API or localStorage writes. The section stacks its heading on mobile.

Admin's local AdminSelect now re-exports the shared implementation, preserving its callers.
Both variants expose a stable accessible name; search supports IME composition and resets
on close. Typed confirmations use the same FormField label recipe. SPEC/QUALITY pass.

Only the two `shared forms` preview cases run for this checkpoint's browser verification;
advisory images live in ignored `.artifacts/checkpoint-1o-{desktop,mobile}.png`. The approved
Linux references stay unchanged. 1N and 1O are included in the later 1N–1P publication cut;
the current status and verification record are in the main handover.

## Checkpoint 1P — Short choices and shared field spacing

Open <http://127.0.0.1:5186/#seleccion>. Actual CrateForm, Jam playback options and Player
view mode use the shared chips, isolated Spanish translations and sample state. Try keyboard
selection, the Auto DJ permanence behavior, the Crate form lock and external submit button.
Admin's specimen exercises the same shared radio group. No API/localStorage writes occur.

All vertically stacked labels have 8 px before their control through `.crate-form-field`.
This is applied throughout both apps, including existing forms; horizontal rows retain their
layout with an 8 px vertical gap when wrapping. The preview keeps earlier specimens and
checks actual label/control geometry at 1440/390 px, not just class names. Advisory images
use ignored `checkpoint-1p-{desktop,mobile}.png`; canonical Linux references are unchanged.

Diego authorised closing 1N–1P through commit/push and transfer to a Linux Codex agent.
Continue from Task 1b.3 / checkpoint 1Q using
`docs/plans/2026-10-16-crate-v3-linux-handover.md`. Preserve future review stops and focused tests.

The combined checkpoint commit is `feat(ui): unify v3 overlays, controls and field spacing`.
Final focused verification passes: six desktop/mobile browser cases for 1M/1O/1P, Shared 22,
Listen 38 and Admin 74 cases in affected files, four typechecks, scoped lint, both app builds
and bundle gates, preview build, drift/layers and Listen i18n. Batches overlap earlier records;
these are not additive full-suite totals. No full suites or new Linux recording ran in this cut.
The main handover records remaining canonical/native QA and Admin's narrow bundle headroom.

## Text tabs / Checkpoint 1Q — local Linux review

Open <http://127.0.0.1:5186/#pestanas>. Both samples use actual shared Radix Tabs and the
separate app-local URL hooks. Try arrows/Home/End, direct and unknown links, previous/next,
and browser back/forward. Admin uses `tab`; Listen's `listenTab` is a second isolated sample
parameter. Unknown values display Resumen while the unknown URL remains visible. Each
horizontal list scrolls on mobile; disabled tabs are skipped and active panels are named.
All earlier specimens remain; these samples make no API/localStorage writes.

Run only `npm run design-system:preview:test -- tabs-checkpoint.spec.ts --workers=1` for this
block's browser checks. They cover actual typography, 2px accent underline, 44px targets,
keyboard/ARIA, URL/history, 8px label/readout geometry and responsive heading/overflow.
The attached `checkpoint-1q-{1440,390}.png` files are ignored local advisory images, never
canonical baselines. Linux 1N–1P recording/comparison, native QA and phase-close full validation
remain pending. Preserve all 33 canonical 1M PNGs and original manifest. Stop at Diego's review
before 1b.4, commit or push; final scoped results are in the main handover.

Diego approved 1Q on 2026-10-16 and authorised commit/push and continuation to 1b.4.
This supersedes the local-only stop above. Keep this specimen and the preview active;
stop for the next visual review at checkpoint 1R. Baselines/native/phase-close QA remain separate.

## Shared states / Checkpoint 1R — local review

Open <http://127.0.0.1:5186/#estados>. Real LoadingState, EmptyState, ErrorState, Card/Grid/Table
Skeletons, StatusDot and ProgressHairline show static reserved layouts, the delayed 120px route
indicator, errors and Retry/Back. Manual sample modes cover loading/building/ready/stale/error/
empty/offline. The same readings remain in loading/ready, last data survives retry/error/offline,
and disabled refresh explains why. Loading/empty have no header status. There are no API or
storage writes and every earlier checkpoint remains.

The page error marker sits beside its eyebrow/code, as Diego approved, with a clean display
title. Media examples compare placeholder geometry against actual shared EntityCard shells,
including capped artist circles and album padding. Library also reserves the mobile sort row;
Home/Radio use real rail columns and user rows reserve their avatar/text shape. Complex legacy
page layouts and remaining direct CrateLoader users retain their page-phase work.

Run `npm run design-system:preview:test -- states-checkpoint.spec.ts --workers=1` for this
checkpoint. Browser checks cover 1440/390 px, live labels, keyboard Retry, retained readings,
actual card/row geometry, 8px field gaps, indicator delay/cancellation, reduced motion, no overflow
or writes and the approved marker placement. Advisory `checkpoint-1r-{1440,390}.png` images
are ignored local review material. Preserve all canonical 33 PNGs and the original 1M manifest.
Stop at 1R for Diego's review; no commit/push or advance to 1b.5 is implied by marker approval.

Diego approved complete 1R on 2026-10-16; published as `093dcb1f`. This supersedes the
local-only stop above. The next stop is 1S, before another publication or 1b.6.

## Track rows and media / Checkpoint 1S — local review

Open <http://127.0.0.1:5186/#pistas>. Real TrackList, TrackRowContent/PlaybackControl,
MediaGrid, EntityCard, MediaCover, PlayButton and table recipes use fictional data/actions.
The active Listen play preserves its halo/layers/advancing ring. The actual PlayerSeekBar
retains its luminous trail, with a 2 px comfortable / 1 px compact stroke and 40/44 px interaction
area. Both follow the same local demonstration clock; no audio, library request or saved setting.
Try play/pause, seeking by pointer/keyboard, density, like and menus. Earlier specimens remain.

The Admin specimen demonstrates the actual shared table recipe with sample actions; it does
not mount the management controller or invent a player. Production TrackTable retains its real
permissions, mutations, download/lyrics/retry and analysis popovers. Columns drop at 1000/760 px.
Narrow row containers preserve title and controls before hiding optional metadata. Artist circles
and native artwork behavior remain. Existing numeric/analysis data and initials fill missing art.

Scoped browser checks:

```bash
npm run design-system:preview:test -- tracks-checkpoint.spec.ts states-checkpoint.spec.ts --workers=1
```

They cover 1440/390 px, narrow 300/360 px rows, coarse 1024 px menus, typography, real 8 px form gaps,
1–2 px seek/2 px ring, active bar, keyboard/scrub/advance/pause/motion/effects, sticky/numeric table,
no overflow or API/storage writes. Advisory PNGs stay ignored beneath `.artifacts/design-system-preview/`.
Preserve all 33 canonical 1M PNGs and manifest. Final checks/budgets and unresolved pin/native QA are
in the main handover. Stop at 1S for Diego; no 1S commit/push or 1b.6 is authorised yet.

1S review follow-up: the seek head and beam now share the same motion timing. Two browser
regressions sample their rendered positions throughout forward/backward seeks, pointer drag and
live demonstration ticks at 1440/390 px; both head variants remain within 0.75 px of the beam end.
Reduced motion removes movement transitions from both. Keep this correction local for 1S review.

Latest 1S review correction supersedes the equal-timing fix above: natural uninterrupted dragging
still separated the independently animated head and beam. `PlayerProgressBeam` now owns one moving
edge in both real player consumers. The point is 4 px idle / 6 px engaged, the trail envelope 8 px,
and the core stays 1–2 px. The two regressions now sample real rAF frames during continuous forward,
reverse and repeated drags, seeks and live ticks without pausing or changing animation clocks.

## Admin status colour / Checkpoint 1T — local review

Diego approved 1S on 2026-10-16; it is published as `124b36a8`. That supersedes the local-only
1S stops above. The next stop is **1T**, before commit/push or Task 1b.7.

Open <http://127.0.0.1:5186/#estado-admin>. Real Admin OpsStatTile, SeverityMeter and IssueList
show active, waiting, failure and neutral severity/risk/log readings. The shared StatusDot state
control and ConfirmDialog are interactive; the trigger is neutral and only its confirmation is
destructive. The sample action updates fictional local text. It makes no API requests and writes
no preferences. Existing specimens, including the approved Listen play/ring and seek beam, remain.

Focused browser checks use `status-colour-checkpoint.spec.ts` with `--workers=1`, at desktop and
390 px touch widths: real colour values, words and neutral segments, keyboard selection, focus
return/cancel/confirm, actual 8 px field gap, overflow and no API/storage writes. Their captures
are advisory ignored artifacts. Do not regenerate the 33 canonical 1M captures or dispatch full
CI while iterating. Canonical Linux recording/comparison, real-data Admin geometry, native/AT QA
and the unavailable `app/web@258bbaee` fidelity comparison remain pending.

## Skip navigation / Checkpoint 1U — local review

Diego approved 1T on 2026-10-17; it is published as `5308c391`. This supersedes its local-only
stop above. Task1b.7 is local at <http://127.0.0.1:5186/#saltar-contenido>; stop at **1U** before
commit/push or 1b.8. All earlier specimens remain.

The shared SkipLink appears in both isolated sample documents. Use Mostrar enlace, or enter
with Tab, then Enter to focus main and Tab to reach its first action. The outer demo button
waits for the document/link to be ready. Listen's label comes from the real catalogs; actual
Shell order and focus are covered separately by app tests. The isolated entry avoids nested
main landmarks and mounts no production API-dependent chrome.

`skip-link-checkpoint.spec.ts --workers=1` covers desktop/390 px layouts, first Tab, Enter,
subsequent Tab, pointer activation, URL query/hash preservation, forced colours/reduced motion,
44 px target, no overflow/API errors and both embedded examples. Its PNGs are advisory ignored
artifacts. The preview static build includes `index.html` and `skip-link-demo.html`. Native/AT,
cross-engine checks and canonical Linux CI capture/import/comparison remain pending; do not
regenerate 1M baselines or dispatch full CI during iteration.

## Admin icon inventory / Checkpoint 1V — local review

Diego approved 1U, published as `afed5a3c` on 2026-10-17. This supersedes its local-only stop above.
Open <http://127.0.0.1:5186/#iconos-admin>. Task 1b.8 requires this inventory review before deletion;
1V changes no production icon rendering or shared contract. The proposed first later group is
Sidebar/CommandPalette/Shell, after Diego's inventory review.

The real shared Button/StatusDot/StatNumber/Input specimens use local fictional callbacks. Search
142 source files (90 with indexed references; 72 have glyph imports), expand per-file categories
and inspect 25 compact/shared/content proposals. Static categories overlap and conditional routes
are not counts of visible icons. Zero permanent action-glyph exceptions are proposed. The full
report/generator and limitations are in `docs/plans/2026-10-17-crate-v3-admin-icon-inventory.md`.

Focused serial tooling tests cover the scanner and report freshness;
`admin-icon-checkpoint.spec.ts --workers=1` covers desktop/390 px interactions, actual 8 px field spacing, 44 px controls, keyboard,
overflow, URL preservation and no API errors. Local PNGs remain advisory. Canonical 1M captures,
CI/native/AT and pinned-site fidelity limits remain as documented. Keep all previous specimens,
the two-entry static build and :5186 active. Stop at 1V before commit/push or migration.

## Admin navigation / Checkpoint 1W — local review

1V is approved/published as `cd5bf5e7`. Open <http://127.0.0.1:5186/#navegacion-admin>.
The isolated `admin-navigation-demo.html` mounts the real Admin Shell/Sidebar/CommandPalette.
The preview-only Vite resolver supplies local API/ops data and disables live notification effects;
production Vite and app contracts are unchanged. Auth uses the actual context with fictional
values. Routes, collapse, role preview, logout result and command actions are sample interactions.

Diego confirmed that UX glyphs stay (back/forward, collapse/expand, menu, close, search, etc.).
Destination/command/result glyphs are retired. Compact labels remain readable at 144px (expanded
240px); mobile drawer keeps full labels and its own close. Role Select/SearchBar remain pending
nested surfaces. Nine approved UX callsites are guarded; branded art/photos remain content.

The static build now contains three entries: the main mockup, skip-link sample and Admin
navigation sample. Strict types check the main preview under Listen aliases and the Admin demo
under Admin aliases separately. Focused browser tests cover 1440/768/390px, history, palette,
drawer/help focus, 44px controls, layout, no live API and previous 1U/1V entries. Real production
Admin entry is also checked with existing API fixtures and one Playwright worker. Local images
are advisory; no canonical 1M baselines or full CI/suites are regenerated. Stop for Diego at 1W
before publication/next group, keeping :5186 active. Listen/Desktop sources remain untouched.

## Admin shell solid surface — 2026-10-21

The isolated [`review-admin-shell.html`](http://127.0.0.1:5186/review-admin-shell.html) and
Storybook `Reviews/Admin/Shell` mount the same `AdminNavigationReview` scene with the real Admin
Shell, Sidebar and CommandPalette. This small follow-up removes the translucent blur from both
fixed headers and uses the solid app surface. Account details, logout and permission preview now
live in a circular avatar menu beside global search on desktop and in the mobile header; the
sidebar is dedicated to navigation. The earlier 1W navigation specimen remains intact. The browser
check verifies the menu and its placement at desktop/mobile widths alongside the solid headers.

## Admin reusable controls / Checkpoint 1X — local review

1W is approved/published as `52eaa6a5`. Open <http://127.0.0.1:5186/#controles-admin>.
The fourth build entry, `admin-controls-demo.html`, mounts actual SearchBar/AIButton,
LLMStatusProvider and shared AdminSelect. It reuses the preview-only Admin API adapter;
queries `costa`, `vacio` and `espera` show results, empty and held-loading states. Complete
held searches with the sample button. AI availability/loading and Select keyboard actions
are local samples; no backend or real operation is needed.

The source policy now checks the new controls and the AdminSelect reexport, removing the
1W nested deferrals. Retain functional search/clear/busy/selection UX, shared close/menu/rating/
image-edit glyphs and real artwork. Retire redundant result/recent/empty/AI action decoration.
The source Select reproduces Diego's wide-trigger/narrow-menu case: its viewport and selected
marker now fit the actual outer menu. Search suggestions use the shared portalled dropdown
layer and an actual anchor; they remain above the AI action and preserve input focus and clicks.
No z-index token or app-specific foundation was added.

Run the new `admin-controls-checkpoint.spec.ts` and affected `admin-navigation-checkpoint.spec.ts`
serially (`--workers=1`), plus the affected 1O cases in `preview.spec.ts --grep 'checkpoint 1O keeps fields'`.
Shared Select/AdminSelect/AppPopover/floating-layers and scoped Admin/Listen tests cover the
shared follow-ups. Canonical 1M captures remain untouched; these screenshots are advisory.
Keep :5186 alive and stop at 1X for Diego before commit/push or another migration group.

1X's single independent review also covers Tab/Shift+Tab access across the portal, last-result
exit to the next page control and Escape returning to the field without Shell's blur shortcut
stealing focus. Keep these regressions in both preview and actual Admin scoped browser runs.

## Checkpoint 1Y — reusable operational surfaces

1X is approved/published as `b628a438`. Open <http://127.0.0.1:5186/#superficies-admin> for real
Admin-local OpsPageHero/OpsPanel/OpsStatTile with fictional data, idle/busy refresh and disclosure.
Their decorative icon prop is retired across all 125 page uses; page-specific actions/rows remain
later groups. Slot UX glyphs keep their function and metric labels/readings use `.crate-form-field`
for real 8px spacing. The existing 1T samples adopt the same contract and stay visible.

Run `admin-ops-checkpoint.spec.ts` and the affected `status-colour-checkpoint.spec.ts` serially
(`--workers=1`), plus the scoped surface/policy and existing consumer Vitest cases. Actual Admin
`ops-surfaces.spec.ts` covers Tasks/SystemHealth at three widths; `instrument-panel.spec.ts`
checks the affected panel spacing. These checks do not regenerate the canonical 1M PNGs/manifest.
Keep the preview alive and stop at 1Y before commit/push or another migration group.

## Admin page headers — Dashboard surface alignment

The shared `OpsPageHero` and remaining legacy page-header wrappers now use an open layout
matching Dashboard: no outer border, background surface, shadow or card padding. Content panels
and data cards retain their own surfaces. Storybook `Reviews/Admin/A2 Operational surfaces` and
`review-admin-operations.html` show the actual Admin components; the browser test checks the
System Health and Stack headers alongside their solid operational cards.

## Checkpoint 1Z — Logs and Stack

1Y is approved/published as `ea6ebdc8`. Open <http://127.0.0.1:5186/#operaciones-admin>.
The fifth isolated build entry, `admin-operations-demo.html`, mounts the actual Logs/Stack pages
and Admin CSS. Switch pages and ready/loading/empty/offline samples. Service actions are held
locally until “Completar acción de muestra”; there is no backend, real mutation or API/SSE network.
Only this entry replaces EventSource. The shared preview API delegates only its new operation
paths; old navigation/control examples remain mounted and tested. All earlier checkpoints stay.

Refresh/restart and summary glyphs retire. Named service actions preserve functional start/stop,
busy, disclosure and external-navigation UX; Logs retains search/loading/live pause/resume.
Read-only service fields use the shared 8px recipe. Page/service actions and searches are 44px;
Service state uses the same shared selector as Log level (32px fine pointer / 44px coarse pointer).
Run `admin-operations-checkpoint.spec.ts`, then affected `admin-controls-checkpoint.spec.ts` and
`admin-ops-checkpoint.spec.ts`, serial `--workers=1`. Scoped actual Admin coverage is
`tests/admin-e2e/operations-icons.spec.ts`, using intercepted fixtures. Do not update canonical
1M PNGs/manifest locally. Keep :5186 active and stop at 1Z before publication or another group.

1Z summary-row follow-up: Logs/Stack header counts/statuses use uniform static CrateChip tags,
with shared warning tone for incidents. They do not inherit interactive pill touch sizing. The
four `summary badge geometry` cases check fine/coarse geometry parity and live/frozen state.
Advisory proof: `.artifacts/review/checkpoint-1z-summary.png`. Stop remains 1Z, unpublished.

## Analysis / Checkpoint 1AA

1Z is approved and published as `2efb4754`. Review the next bounded Admin page group at
<http://127.0.0.1:5186/#analisis-admin>, or open its `admin-analysis-demo.html` iframe in a tab.
This sixth entry mounts actual Analysis and local components with fictional snapshot/action
adapters; only that page's API/context imports are redirected by the preview config. No backend,
SSE traffic or real queue submission. All earlier checkpoints remain on the persistent page.

Inspect ready/loading/empty/PCM/missing/unavailable states and all eight text actions. Use
“Completar acción de muestra” to resolve an action and observe busy/recovery. Old delayed action
refreshes are isolated from later sample selections. Initial/action spinners remain functional;
header summaries use consistent static tags and all 27 label/readout pairs have 8px spacing.

Focused checks:

```bash
npm run design-system:preview:test -- admin-analysis-checkpoint.spec.ts --workers=1
npm run --workspace=app/ui test -- src/pages/Analysis.test.tsx src/admin-icon-policy.test.ts src/components/admin/ops-surfaces.test.tsx --maxWorkers=1
npx playwright test --config playwright.admin.config.ts tests/admin-e2e/analysis-icons.spec.ts --workers=1
```

Stop at 1AA for Diego; do not publish or begin the next group yet. Canonical/native/full phase
QA remains pending; these tests do not regenerate any baseline.

1AA follow-up: Operator notes is removed; Recent outputs fills the width and shows three named
result cards (audio features, Bliss, audio fingerprint). Fingerprint fixture Bruma demonstrates
its recorded date and Chromaprint source; PCM fallback mode changes that result's source too.
Empty mode clears all three results. The actual worker/API projection is implemented alongside
the optional Admin type; older snapshots display the empty fingerprint card. No raw hash is shown.
The wider unified recent/readout work remains for later tasks; 1AA is still local for review.

`review-1bd-community.html` reuses the actual Community scene from Storybook. Its four tabs cover
People/search, public profiles, followers/following and desktop profile cards, including local
read/error/retry, own/other, pending follow and empty/long content. No production requests or
mutations. The historical mockup remains the reference and receives no new specimens.

`review-1bd-action-labels.html` is the small standalone scene for Diego's approved View All
caption/glowing-dot and uppercase context-menu options. It imports the same ActionLabelsReview
as Storybook, with actual shared components and local callbacks. Normal/long options, disabled
and danger states, disclosure navigation and touch sheets remain reviewable. No new samples
were added to the historical mockup.

Its current amendment also covers MonoLabel link foreground feedback and the actual desktop
player-source caption. `review-1bc-artist.html` retains the focused real hero/biography scene:
Show more and More/Less share SectionActionButton and align with their preceding text.

`review-1bd-sharing-imports.html` imports the exact SharingImportsReview used by Storybook.
Five local tabs cover ShareSheet modes/style/busy/unavailable, Bandcamp reads/canonical album tiles/
56px rows/menu, native file picking and actual drag/drop, confirmed/unknown upload progress,
remote-import states/confirmation and contribution export/withdrawal. The Upload dropzone uses
the actual decorative CrateLogo and canonical picker action. Nothing uploads or changes an
account/library from the scene. Historical mockup unchanged; each host scans the actual view
sources for their utility classes.

Diego’s Upload amendment removes the entire What happens next section; do not reintroduce
processing/enrichment/attribution instructions into this end-user view or its stories.

### Contributions and Bandcamp navigation amendment

Collection now has six sections: Artists, Crates, Playlists, Albums, Liked and Contributions.
Bandcamp is removed from both sidebar children and Collection tabs; /bandcamp is the single
canonical view, reachable through the existing Settings connection link while its future main
navigation placement is undecided. Old /library?tab=bandcamp and /collection/bandcamp URLs
replace-redirect to it, preserving unrelated query/hash/state. The obsolete LibraryBandcampTab
controller/purchases composition is removed, so it cannot diverge into a second live screen.

Contributions use LibraryContributionCard: actual EntityCard in the default MediaGrid, matching
Albums. The adapter reuses AlbumCard artwork/model/playback helpers and the lazy AlbumCardMenu;
Export and Remove contribution are specific menu entries, with withdrawal still confirmed.
Source metadata stays below title/artist as actual uppercase MonoLabel, without a chip or border:
Upload uses subtle gray with a 12px Solar upload icon; Bandcamp uses accent with its 12px brand
mark. Icons are decorative and inherit the caption color. Missing local album IDs keep navigation, playback and
export unavailable while allowing withdrawal. The current review uses the actual card view and
pure contribution action builder with local callbacks; it never starts real playback.

Upload receipts/toasts and withdrawal notices use end-user copy without task IDs. Receipts
show file counts; withdrawal identifies the album and does not claim the background operation
has already completed. Failed withdrawal keeps its confirmation open with a friendly error.
All seven catalogs cover the messages; internal task IDs remain in response types only.

## Offline surfaces — 1BD

OfflineLibraryView preserves verified-only playback and the small clock leaves. Saved duration
and quality reach the actual TrackRowContent/QualityBadge; missing fields stay empty, names
retain case, and media fallbacks remain48px. Offline cover sidecars share the audio profile cache and native asset index. Canonical cover
paths survive reload; CrateImage resolves local leases before remote responsive sources.
Embedding images into the original audio remains a separate export contract.
OfflineSection owns context, quota and sync/clear authority. OfflineDownloadsView shows existing
snapshot states through localized StatusDot, actual EntityRow/MonoLabel and count-based
ProgressHairline. Unknown totals remain indeterminate; Total size means the manifest size, not
bytes transferred. Unsupported/readOnly/busy/empty gates disable management. No fictitious
per-item cancel/retry actions or raw filesystem errors. English Listen/Offline and Reviews/1BD/
Offline reuse the exact scene as review-1bd-offline.html; no scene API/audio/storage writes.

Offline artwork amendment: the same1BD scene now includes real MediaCover images and missing-art
fallbacks. Runtime tests separately verify profile-scoped persistence, reload and CrateImage with
network disabled; the review scene itself still performs no API/storage/audio operations.
Artwork is decoded before publication on web/native; persisted corruption is evicted for repair
on the next sync. Notifications invalidate only the affected profile/asset, not unrelated leases.
Meter readings stay on one line. Its own container query stacks the caption below20rem so
localized captions, rails and readings remain aligned at narrow widths, without caller CSS fixes.

### Settings leading rule amendment —1BD

Settings Section forwards InstrumentPanel's existing optional `ruled` prop (default true).
Settings composes its first visible section with `ruled={false}` under each tab; internal
section dividers remain. When Connect is release-gated off, OpenSubsonic becomes the unruled
first section. Do not hide these rules with CSS selectors or change InstrumentPanel's default.
The Storybook/standalone Settings scene uses the same props and preserves separators inside
Account and Connections. Browser checks measure the border in all five tabs and both Connect
feature states at375/1200px.

### 1BE · Lyrics and Info

`review-1be-player-reading.html` and `Reviews/1BE/Lyrics and Info` reuse the same scene and the
actual Listen presentation views. Synced/plain lyrics, drawer/fullscreen placement, seek,
loading/retry/empty and complete/partial/zero/long track information are available through shared
fixture controls. Source quality uses the complete QualityBadge; metadata uses canonical
MonoLabel, StatNumber, Meter and InstrumentPanel. Source dynamics appear once. Lyrics keep the
flat surface and center active lines inside their own scrolling panel. Artwork remains96/112px.
The scene uses local media/actions only: no production API, audio or preference writes.

The `delivery` case shows AAC playback separately from the original hi-res file, using the same
QualityBadge renderer. Production Info receives the exact player reading through a local context,
without another playback-resolution request. Section captions are accent and flush with content;
Mood uses GenrePill with real percentages and no genre navigation. The mobile fullscreen renderer
also uses the common Lyrics content and retry states.

### 1BE · Output and devices

`review-1be-player-output.html` reuses PlayerOutputReview and the actual Listen Panel/Picker.
English Storybook: `Listen/Player/Output and Devices`, `Reviews/1BE/Output and Devices`.
Local, Cast, Connect, native, unavailable, loading, retryable/partial failure, empty, pending
and long-name cases use local data/actions. No discovery or real output changes. The actual
volume control matches the seek rail at2px and retains44px interaction, wheel and keyboard.
Keyboard/focus,8px captions and narrow/short viewports are checked in both hosts. Physical
routing remains native/device QA; this cut does not add the H3 Devices page.

Volume amendment: hover opens, click mutes/restores;2.5s outside idle closes, drag/focus hold.
Touch has separate mute inside the slider. Arrow keys open it. Centering avoids competing
transforms; head/trail/fill share one edge; glyph glow follows level and respects Effects.
Wheel over the icon or popover adjusts volume without scrolling the page, including at endpoints.
Normal steps are3%, Shift steps1%; scrolling outside the volume surfaces remains unchanged.

### 1BE · Visualizer and analysis

`review-1be-player-visualizer.html` shares PlayerVisualizerReview with Storybook
`Listen/Player/Visualizer and Analysis` and `Reviews/1BE/Visualizer and Analysis`.
The actual settings panel/mode switch cover saved/adaptive/waiting/zero/long/CD/cover/capability
states. Config callbacks use the same effective-settings calculation as production, without
persisting preferences or creating audio. Canonical FormField8px/MonoLabel/Slider/Switch/Readout
replace local labels/ranges. Renderer lifecycle tests cover static motion/Effects, hidden, resume,
no analyser and cleanup; real audio/WebGL rendering remains in Listen. The unused ribbon is retired.

The production VisualizerSettingsPopover is also mounted inside a short clipped player region;
its actual scrolling bounds preserve access to the final slider. Adapted values have localized
saved/effective aria-valuetext. Static frames repaint changed settings/reset/track/palette once,
settle without interpolation, and ignore unchanged/stopped/running invalidations.

### 1BE · Equalizer refinement

`http://127.0.0.1:5186/review-1be-player-eq.html` shares `PlayerEqReview` with
Storybook `Reviews/1BE/Equalizer` and imports the actual panel/anchored surface.
The compact panel retains720px desktop bounds. Title/power/close share one row;
Smart/Genre/Adaptive occupy three stable positions beneath it. All ten bands remain visible,
with12px mono gain readings and no horizontal scroll. Below30rem of instrument width the
single numeric row rounds gains; touch/focus reveals the exact signed gain. Audio/curve/ARIA
precision remains0.5dB. Visible wrapping preset pills replace the Select; mobile bounds their
vertical group, preserving keyboard access to every preset. One information slot between the bands and presets covers Smart source details (including
the genre name), Genre resolution, audio-analysis features and manual presets. Every state uses
the same accent-tinted information band with uppercase MonoLabel typography. Manual choices read PRESET: JAZZ; Smart and Genre taxonomy curves both read GENRE TAXONOMY: JAZZ. Inherited-source details remain in the tooltip. Only the applied
source is reported; inventory badges and the duplicate footer readout are removed. Save/reset
remain last; technical server notices are omitted. Local library identity takes precedence for
genre resolution when a catalog track also belongs to the instance.
OFF bypasses audio, shows flat and retains gains for ON, without removing access. Local
callbacks only; scenarios cover manual/Smart/off/loading/missing/older-server/long/short parent.
This2026-10-21 mobile iteration supersedes the14px horizontally scrolling trial.

EQ amendments: enabled bands can be edited directly from Smart/Adaptive/Genre, using the displayed curve as the starting point and retaining the other gains. The first edit becomes Custom and persists manual mode. Pointer gestures retain their initial scale through panel reflow. OFF bypasses audio while keeping the player-bar access and panel available for ON; capability gates remain separate.

### 1BE · Home signals and stable track rows

`http://127.0.0.1:5186/review-1be-home-signals.html` and Storybook
`Listen/Home signals` share `HomeSignalsReview`. Radar, its next-up list and show-prep
cards now compose actual Card, MonoLabel, HairlineRow, countdown/date and action
components. Crate DNA uses Card/StatNumber and the existing StatsMiniTape instrument.
Artwork, live data and audio remain app adapters. A single event has no empty next-up
panel; absent summaries stay absent. Replay row conversion preserves supplied source
quality and analysis without inventing missing values or requesting details per row.

Diego's Caspian album rows are the column reference: quality, BPM/key, duration, like,
menu. Every slot remains reserved when empty. Both densities keep12px horizontal inset;
compact changes vertical spacing only. Responsive visibility remains container-based.
Sidebar destinations and Collection children use actual uppercase MonoLabel and
foreground-only accent hover/focus, preserving44px targets and pinned Collection.

The standalone review includes ready, single-event, empty/no-signals and released
fixtures, long labels, missing metadata and both densities. Actual callbacks run locally;
there are no production requests, audio playback or saved preference writes.

Current action experiment: [Primary and tooltips](http://127.0.0.1:5186/review-1be-primary-hints.html), matching Reviews/1BE/Primary and tooltips in Storybook. Actual Button/HeroActionBar primary styles and custom hints, with local fixture actions only. Awaiting review; no commit.

Current web closure checkpoint: [Listen web closure](http://127.0.0.1:5186/review-1be-web-closure.html),
matching Reviews/1BE/Listen web closure in Storybook. Playback/Actions/Feedback/Navigation
compose actual components with local callbacks. Coverage distinguishes 25 route groups,
11 read-only live observations and14 source/automated inspections; native and production-write
limits stay explicit. See `../crate-ui-showcase/LISTEN_WEB_CLOSURE.md`. Approved by Diego for commit and push.

## Admin A1b — solid operations surfaces

Open <http://127.0.0.1:5186/review-admin-operations.html> or Storybook
`Reviews/Admin/Operations`. Both mount the actual Admin operational-surface checkpoint. Hero and
stat tiles use the Dashboard-aligned open header and opaque shared panel tokens without decorative
shadow or blur; the fixture actions remain local. `admin-operations-checkpoint.spec.ts` verifies
the header and surface styles at desktop and mobile widths. This review does not change operations
data or page actions.

## Admin A2c — operational freshness and recovery

Open <http://127.0.0.1:5186/review-admin-operations.html> or Storybook
`Reviews/Admin/A2 operational surfaces` → `FreshnessAndRecovery`. Tasks, Logs, Stack and System
Health distinguish snapshot age from stream status. Refresh failures preserve the last successful
snapshot and expose Retry; the preview includes current, stale, reconnecting and recovered states.

## Admin — Tasks and Playback Delivery

Open <http://127.0.0.1:5186/review-admin-tasks.html> or Storybook
`Reviews/Admin/Tasks and Playback Delivery`. The review keeps queue lanes and the Resource
Governor together under Worker runtime, groups task lifecycle into three views, and shows the
dedicated Playback Delivery page. It uses the actual QueueLanes, GovernorGauges, Ops surfaces and
PlaybackDelivery page content with local sample data only. Run
`admin-task-playback-review.spec.ts` in either the preview or Storybook Playwright suite.

## Admin A2d — Library Health recovery

Open <http://127.0.0.1:5186/review-admin-health-recovery.html> or Storybook
`Reviews/Admin/Health recovery`. Both use the same review scene. The full local Library Health
page is available at <http://127.0.0.1:5186/admin-health-demo.html>; choose “Error al actualizar”,
run and complete a sample scan to verify that an unavailable refresh preserves the loaded issues
and that Retry recovers them. All preview actions use fictional data and remain local.

## Admin A3a — Browse and Genres

Open <http://127.0.0.1:5186/review-admin-catalog.html> or Storybook
`Reviews/Admin/A3 Catalog`. Both routes mount the real Browse and Genres pages with local
catalog fixtures. Browse groups artist filters with the current result view, distinguishes an
empty catalog from a failed request and offers retry; Genres retains its page identity on an
initial load error and gives filtered-empty results a direct clear-search action. Preview data is
fictional and no API calls or library mutations are made.

## Admin A3b — Artist and Album recovery

Open <http://127.0.0.1:5186/review-admin-entity-recovery.html> or Storybook
`Reviews/Admin/A3 Entity Recovery`. The scene demonstrates the shared page-level error and
not-found states used by the Artist and Album routes, including retry and return-to-Browse actions.
Artist and Album keep their domain-specific identity order. The overlapping two-segment routes are
resolved explicitly: a numeric first segment loads the legacy Artist ID and redirects to its
canonical slug; two text slugs load Album. This fixes the previously shadowed artist deep link.

## Admin A3c — Discover and Insights/Analysis

Open <http://127.0.0.1:5186/admin-discovery-demo.html> to exercise Discovery's independent
feeds and local actions, or <http://127.0.0.1:5186/admin-insights-demo.html> to see Insights keep
its last successful snapshot when refresh fails. The Storybook scenes are `Reviews/Admin/A3
Discovery` → `PartialFeedFailure` and `Reviews/Admin/A3 Insights` → `RetainedSnapshot`.

In the partial Discovery scenario, catalogue coverage and acquisition opportunities are unavailable
while release radar and momentum feeds remain visible. The page distinguishes that condition from
an empty catalog and offers a retry in the affected panel. The full-workspace failure remains
separate. Insights shows stale-data status with the previous chart data retained; Analysis reports a
failed refresh without implying a healthy response. All preview mutations use fictional data and
local callbacks.

## Admin A4a — Acquisition search workspace

Open <http://127.0.0.1:5186/admin-acquisition-demo.html> or Storybook
`Reviews/Admin/A4 Acquisition` → `SearchWorkspace`. Both mount the real Admin Acquisition page with
local Tidal/Soulseek results. Search is a full-width task panel; its query, provider results and
Tidal-only quality setting now read as one flow. Provider output uses proper single-selection tabs,
and the empty and short-query states explain what can be searched. The preview fixtures never call
the API or queue a real download. Upload and queue workflows remain unchanged in this first A4
subcut.

## Admin A5c — Settings and Translations

Open <http://127.0.0.1:5186/review-admin-settings-translations.html> or Storybook
`Reviews/Admin/A5 Settings and Translations`. Both mount the real Settings and Listen Translations
pages with local fixtures. Settings sections use one responsive, URL-backed tab strip and can
recover from an unavailable settings snapshot. Translation locale health uses aligned status rows
with compact draft, published-bundle and request counts; its tabs stay on one scrollable line on
small screens. Switch pages and sample states in the preview controls. All API-like actions and
data stay local to the specimen.

## Admin A5d — Federation

Open <http://127.0.0.1:5186/review-admin-federation.html> or Storybook
`Reviews/Admin/A5 Federation`. Both mount the real Federation page with a local node, trusted and
pending peers, a sample import, streaming activity, risk data and audit events. Use the controls to
review loading, empty, unavailable and read-only states. Peer and policy actions are simulated in
memory; no requests reach the API or another node.

Observability checkpoint: [Collection integrity](http://127.0.0.1:5186/review-observability-integrity.html).
The actual System Health page has six fixture states: observed, Redis unavailable,
empty, partial, stale and legacy. The scene is shared with Storybook and issues no
backend requests. See `docs/technical/evidence/observability/pr1a-checkpoint-2.md`.

## Admin — AI action candidates (pending Diego's choice)

Open <http://127.0.0.1:5186/review-admin-ai-action.html>. Three candidate treatments for Admin AI
triggers (A spectrum rim, B glyph backplate, C edge spectrum strip) on the actual shared
ActionButton (`icon-lg`) and Button (`lg`) with the Solar Bot glyph, following
`docs/plans/2026-12-03-admin-ai-action-effect-handoff.md`. Each candidate shows idle, hover/focus,
inferring and disabled states in the artist header, a dense genre-tag row and the text AIButton,
beside ordinary actions, plus a live context where AI actions simulate a 3 s inference. The effect
is review-only CSS in `../crate-ui-showcase/reviews/admin-ai-action-review.css`; no production
component changes until a direction is approved. The page has a review-local reduced-motion switch.
D1 (the glyph at rest, a thinking orb while inferring) is approved and renders the real Admin
`AiThinkingOrb` wrapper around the `@yogesharc/thinking-orbs` package (switched from the earlier
`thinking-orbs` on 2026-12-19, which also retired the D2 page-local `CrateOrb` prototype and the
root `thinking-orbs` devDependency). The orb draws in `currentColor`, so there is no Crate tint.

## Admin — AI action orb matrix

Open <http://127.0.0.1:5186/review-admin-ai-action-orbs.html> (Storybook: `Reviews/Admin/AI action
orbs`). Every AI action kind with its orb state and variant, idle and running at 20 px inside the
shared lg Button, running at 64 px for long waits, and the reduced-motion frame, plus the action ids
each kind covers. The rows come from `app/ui/src/lib/ai-actions.ts` (the single source of truth;
a pairing change is one line there) and the orbs are the real `AiThinkingOrb`, so the page cannot
drift from Admin. `scenes.refine` and `labels.refine` are marked "backend pending" until their
registry entries land. The page has a review-local reduced-motion switch and issues no backend
requests. Browser checks: `admin-ai-action-orbs-review.spec.ts`, both hosts at 390/1440 px; the PNG
baselines come from CI only.
