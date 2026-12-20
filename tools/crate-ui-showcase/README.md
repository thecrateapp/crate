# Crate UI — Design System

Stack Map: `Reviews/Admin/Stack Map` shares its scene and actual Admin component
with [the standalone review](http://127.0.0.1:5186/review-stack-map.html). It uses
local sample topology and exposes keyboard/pointer selection, related-service
navigation, resource readings and explicit stale/unavailable states.

Local Storybook: http://127.0.0.1:6006/?path=/docs/system-introduction--docs

Use Node 22 from the repository root:

```sh
npm run design-system:storybook
npm run design-system:showcase:check
npm run design-system:storybook:typecheck
npm run design-system:storybook:test -- --workers=1
npm run design-system:storybook:build
```

The historical preview remains at 5186. Preserve its checkpoints and canonical captures.

Each review step now has a small standalone page with only the components and states under
review. Cover the full approved checkpoint scope. Do not grow the historical main mockup.
Current: http://127.0.0.1:5186/review-1ax-layers.html and Storybook `Reviews/1AX/Layers`.
Both import `reviews/LayersReview.tsx`; earlier actions/forms/labels review URLs stay available. No copied
markup, local component repairs or Storybook runtime in the standalone page. Component entries
and their documentation still require updates in the same change.

## Mandatory entry maintenance

`catalogue.json` is the versioned registry. Every shared visual module, token, font and icon
belongs to an entry. Internal modules may share their family's entry. Stories and MDX import
actual components and live outside shared production entry folders.

When adding or changing a component:

1. Add or complete its `documented` entry, source anchors, story and MDX. Pending entries preserve
   only initial coverage debt; new components cannot be pending.
2. Update the contract or scenario demonstrating the change and its tests. No compensating CSS.
3. Run `npm run design-system:showcase:refresh -- ID`, then check the catalogue.
4. Include source, entry and affected docs/stories in the same change.

The local guard compares against HEAD. CI receives `--base REF` with the PR base SHA or previous
push SHA and fetches its history. A missing revision fails. Documented entries cannot revert to
pending. Schema checks validate rendered metadata, Storybook ids and `.stories.tsx`/`.mdx` paths.
The pre-commit hook reads the Git index: an unstaged repair cannot mask stale staged source.
The shared policy test and existing frontend workflow enforce the same rules; no separate full
pipeline is added. Semantic accuracy and visual approval still require human review.

Documented, adopted and validated are separate statuses. Inventory entries explicitly identify
pending coverage and known issues. HairlineRow's first reconciliation moves its inset/alignment
into the shared component and removes the historical mockup CSS that masked the defect.

## Identity and isolation

The approved persistent mockup at 5186, including Diego's later confirmed adjustments, is the
visual source of truth. Shared components and this catalogue implement that reference. Raise
doubts, visual deviations or mobile sizing conflicts with Diego before selecting a different
presentation. Keep the historical app/web@258bbaee pin; do not silently replace it.

The catalogue, examples and contracts are in English. Manager and docs use Storybook's supported
theme API, mapped from `CRATE_IDENTITY_VARIABLES`: the same Crate surfaces, borders, cyan accents,
IBM Plex Sans and JetBrains Mono. Owned documentation headings use Bricolage Grotesque. Font files are
self-hosted. The native Storybook controls and navigation remain functional; there is no custom
skin selector or CSS targeting internal manager selectors.

The official `Unstyled` doc block isolates actual component markup from Storybook Markdown
styles. Scene CSS only handles layout and owned documentation content; it never repairs shared
component internals. Tailwind scans shared sources and stories, including future component classes.

Storybook 10.6.2, React/Vite, docs and a11y are root devDependencies. No shared exports, peers or
app runtime dependencies change. Static output: `.artifacts/crate-ui-storybook`.

## Focused validation

```sh
npm run --workspace=app/shared/ui test -- showcase-policy.test.ts showcase-staged.test.ts --maxWorkers=1
```

Playwright uses the scoped config above with one worker. Git-index and historical comparisons
use disposable temporary repositories; only the historical fixture creates commits there.
Tests never stage or commit files in the working checkout. No full suites/CI per entry; this
scope does not certify assistive technology, native runtimes or canonical visual comparison.

## Initial coverage and debt

Entries use a single primary functional category, independent of code folders. The same category
appears in the inventory and the component's Storybook title. Forms, Feedback, Data Display,
Navigation, Actions, Overlays, Media and Layout hold canonical components; Compatibility holds
legacy adapters. Foundations remains in System. Category definitions live in Maintenance.
Pending entries are categorized too; a category does not imply validated documentation.

93 entries link 120 sources: 45 documented entries and 48 pending by family. Adoption and visual
review remain explicitly separate; these are not counts of certified consumers. SegmentedControl
demonstrates real-prop controls, radio mode and tabs with persistent linked panels. HairlineRow
owns its inset/alignment and supports wrapping
unbroken titles. Its Listen consumer remains in place; Admin adoption and the other row families
are still pending.

## Form family — local 1AR

All form primitives have live entries: FormField, Input, Textarea, SearchInput, Select, AdminSelect, Checkbox, Switch, RadioGroup, SegmentedControl, FilterChip and the general native Slider. `Patterns/Forms` composes the real components. New specimens belong only in Storybook; the persistent mockup stays a reference. Use FormField stacked for ordinary controls, inline for a checkbox/switch caption. Input retains native number/date/time/file variants. Page-wide adoption and player/EQ controls remain separate.

## Action family — local 1AS

Button is the text-action foundation; ActionGroup/ActionButton/ActionLink compose the approved header/row recipe. IconButton retains compact round/glow controls; ActionIconButton/ActionIconLink have explicit Compatibility entries. See each live contract and Reviews/1AS/Actions. Specialized play/AI/navigation semantics remain separate.

## Surface family — local 1AT

Card represents a solid standalone object; InstrumentPanel is an unfilled ruled section.
Separator supplies the horizontal/vertical rule. Card icon variants share the object surface.
Admin OpsPanel and Listen Settings Section delegate to InstrumentPanel; hero/stat/media families
remain separate. See the live contracts and Reviews/1AT/Surfaces.

Review captions use FormField kind="group", its named sample and real 8 px grid gap. Equivalent
controls use the same canonical component/size/variant. Explicit compatibility or size galleries
retain their separate contracts. Browser checks measure these relationships in both hosts;
passing intrinsic component checks alone does not validate composition.

## Header family — local 1AU

PageHeader and PageHeaderLayout own ordinary identity/metadata and container-aware artwork/action
positioning. SectionHeader owns rail headings/counts. PageHero preserves media/artist/editorial/card
roles, with compact titles and an explicit content-height mode for CrateHero. HeroActionBar keeps
playback/menu composition; BackLink preserves text and native router/button behavior with real
coarse targets. See five live entries and Reviews/1AU/Headers. Slot gaps live in shared components,
including action/metadata fragments. Native Album/safe-area overrides and broader page adoption
remain separate; this group does not certify them.

## Image and identity family — local 1AV

Avatar/EntityAvatar, MediaCover/PlaylistArtwork and CrateLogo/BandcampLogo now have six live
English contracts. Existing functional categories are preserved: Data Display, Media and
Foundations. One scene powers Reviews/1AV/Images and review-1av-images.html; captions use
FormField8px and equivalent artwork controls share their geometry. Listen AlbumCardArtwork
adopts the shared cover frame while ArtworkSurface/CrateImage retains authenticated recovery
and responsive assets. UserAvatar and PlaylistArtwork retain their real app adapters. This is
initial adoption; other image consumers/native/live/AT QA remain separate.

## Collection family — local 1AW

EntityRow/Card/PrimaryAction, TrackList, MediaGrid and MediaRail have live English contracts.
Listen uses its real local TrackRowView/Content/PlaybackControl in both hosts. Native actions,
active/selection, full titles,0/1/many, profiles and loaded/reserved grids remain distinct roles.
MediaCover owns the48px minimum; legacy managed/raw thumbnails use the same `crate-media-thumbnail`
recipe until their page adoption. Person avatars and internal collage tiles are separate roles.
V2 track identity stays white18px play glyph in a24px visual slot over artwork48px, active ring40px with effects/progress.

## Listen Shell, search and collection — local1AY

Reviews/1AY/Shell and review-1ay-shell.html share the actual Listen frame/navigation,
collection tabs/sort/liked presentation and search form/result/state views. No API/provider
writes are introduced by the fixture; live Listen5174 validates authenticated artwork separately.
Collection counts use InfoBadge beside each tab, including0. FilterBar has an end alignment for
stacked fields; Select owns a stable12rem default width. Tabs owns a single moving cyan indicator
with spring-snappy450ms and reduced-motion fallbacks. Their live entries document these amendments.
Player internals remain1AZ. Catalogue coverage and consumer adoption remain separate.

## Listen player — local 1AZ

Listen/Player documents the actual app-local frame, transport/seek, volume, quality, panels,
identity, queue, static lyric rows/clock, resume and sleep form. Reviews/1AZ/Player and
review-1az-player.html compose the same sources. Fixture callbacks never contact production or
change saved player preferences; no synthetic analyser/loudness samples. Production controllers,
engines, authority, authenticated images and native effects stay in Listen. Shared catalogue
coverage is unchanged; this is not a fictitious second consumer or completion of pending PlayButton.

## Listen album/access — local 1BA

Listen/Album and access documents the actual app-local AlbumHeroFrame/AlbumActionsView,
AlbumSelectionToolbar, ReleaseCountdown, RemoteImportView, AuthFrame/CredentialsForm,
ServerSetupView/AuthCallbackView and OfflineLibraryView. Reviews/1BA/Album and access and
5186review-1ba-album-access.html share one scene. Shared catalogue entries remain authoritative
for forms, headers, actions, media, states and rows; no invented Admin consumers. Controllers
retain native artwork measurements, route helpers, auth, imports and verified offline storage.

1BA review amendments: Listen/QualityBadge documents the actual soundwave/tier adapter used by
hero, rows and player; TrackMetadata demonstrates reserved responsive columns and missing values.
ShowGenres uses the real expanded show view and UpcomingMonthGroupView with its canonical8px
caption-to-first-item gap. Supplied genre profiles retain percentages, including 0%; names alone
never acquire synthetic percentages. The expanded show composition is Diego's reference for the
next Listen migrations. Production Top Tracks depth/rate requires the prepared backend change
to be deployed; the live preview still reads the existing production API.

ArtistAvatars compares real EntityAvatar xs24px/inline28px with a48px MediaCover. Album bylines
and player identity retain V2 geometry; standalone artist/album/track thumbnails retain48px.
The Avatar, EntityAvatar and MediaCover contracts document the exception. The expanded show
view imports its ticket CSS directly, so the isolated story uses production styling.

1BA TrackInteractions compares HairlineRow with actual TrackRowView/TrackRowContent selected,
current, idle and disabled states. Only enabled fine-pointer track hover illuminates the row.
CollectionNavigation mounts the real SidebarNavigationView: parent and child items both44px,
with the existing indent and current-route semantics. SuggestedTab in Listen now adopts the
actual TrackList/TrackRow controller, covered by its focused consumer tests; preview scenes do
not authenticate, fetch recommendations or start production playback.

Reviews/1BA/Player motion and navigation and5186review-1ba-player-motion.html reuse the actual
SpinningDiscFrame, play control, motion hook, mode actions and route-aware Collection navigation.
Listen/Player adds DiscMotion and DisplayModes entries. A local4Hz clock, coarse correction,
seek, buffering and deliberate120ms interface load exercise continuous compositor rotation;
pause/hidden/reduced motion retain the pose. The RAF fallback and jog continuity have focused
consumer tests. Mode actions use44px ActionButton radios without a frame: selected accent,
other glyphs white, keyboard/tooltip semantics and the existing mobile capability gate.
Expanded Collection is pinned open on Collection routes; collapsed/mobile dismissal remains.
These app-local entries do not create shared exports or change pending catalogue coverage.

Latest1BA amendment: Reviews/1BA/Artist and player refinements and5186review-1ba-artist-player.html
reuse ArtistAlbumGroupFrame with the V2 comfortable grid, AppModal/ArtistBioProfile at full body
width, the real ExtendedPlayerHeaderBar without an added caption and PlayerLyricsSurface without
a colored background. Listen/Album and access, Listen/Player, MediaGrid and AppModal expose the
same examples. EQ access is separate from the persisted enable preference; actual effects/panels
stay in Listen. Browser cases cover375/1200/1920px in both hosts, plus affected modal consumers.

### 1BB Home and Library — first batch

`Reviews/1BB/Home and Library` and `review-1bb-home-library.html` share HomeLibraryReview.
Listen/Home and Library documents actual app-local HeroActions, LibrarySection,
LibraryContributionRow/ContributionWithdrawDialog, LibraryBandcampHeader and CrateIndexGrid.
Read-state controls and local callbacks cover ready/loading/error/retry/empty, missing export
capability and confirmation/pending/cancel. Grid slots document geometry, not a replacement 3D
CrateCard. Details/editors/coverflow/collaborators remain next; see the scope matrix in the plan.
MonoLabel/ContextualMetrics documents Diego's counts/captions amendment. Only mono-label's
documented catalogue entry is refreshed; no pending baseline is regenerated.

The "Your map" group mirrors Home's FacetMapSection (`home.facetMap.*`): the All, Genres, Scenes
and Labels chips (only the kinds present), twelve tiles on All, view all, and the Full, Genres only
and Empty data control (one kind shows no chip row; empty renders nothing). The real section needs
Listen's `@/` alias, which neither review host resolves, so the scene mounts the same views
(GenreTileView, FacetBackdropView, MediaRail, SegmentedControl) through the shared
`reviews/FacetTileReview.tsx` mirror of FacetTile, with fixture photos and local callbacks. The
removed HomeGreeting (298c8f97b) is no longer part of the scene. Three scenes are near ones
(`reason: "near"`, scenes next to what the user plays): their kicker reads "Near what you play"
instead of "Scene", mirroring `facetMapKickerKey`.

### 1BB Collection details and editors — second batch

The first Home/Library batch was approved and published as `0f8cf24f`.
`Reviews/1BB/Collection details`, `Listen/Collection details and editors` and the small
`review-1bb-collection-details.html` now share CollectionDetailsReview. The historical mockup
is unchanged. This batch remains local for review.

| Family          | Actual production presentation and consumers                                                                                 | Review coverage                                                                                                                   |
| --------------- | ---------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| Playlist detail | PlaylistHeroView, PlaylistTrackFilterBar, TrackList/TrackRow; Playlist/CuratedPlaylist/HomePlaylist retain their controllers | Ordinary/curated/generated identity, MonoLabel counts, canonical search/clear, playback fixture and read states                   |
| HomeSection     | Existing PageHeader, card/row/grid compositions retained; route read retry added                                             | Recommended-track section context and common read states; actual route retry covered in consumer tests                            |
| Crate detail    | CrateHeroFrame/CrateCoverFlowView, CrateAlbumListView/Item; public ranked preview EntityRow and authenticated AlbumCard rows | Public vs authenticated identity/action semantics, actual section count and V2 coverflow sizes, empty state                       |
| Create/edit     | CollectionEditorDialog; PlaylistIdentityView/TrackSearch/ComposerTrackList and CrateForm                                     | Native form submit, editable identity, uploads, canonical labels/Selects, add/remove, create/edit, owner fields and pending close |
| Crate albums    | CollectionEditorItemRow/CrateAlbumPickerView; controllers keep managed images, debounce, payloads and rollback               | Picker/add state and ordered pointer/keyboard handles; actual app DND/rollback suites remain authoritative                        |
| Collaboration   | CollectionMembersDialog/MemberRow, CollaboratorSearchView                                                                    | Owner/self restrictions, mixed-case profile identity, remove/add, collaborator leave/cancel/confirm                               |

Only the existing shared EntityRow receives the additive `titleContent` slot. Its catalogue,
story and docs are updated; no shared component or foundation variant is added. Listen domain
frames stay local. Drag handles deliberately use canonical ghost/icon-lg Button with a native
title so Escape cancels DND rather than being intercepted by a Tooltip.

Diego's follow-up restores pointer illumination for crate album lists and collection playlist
rows. CrateAlbumListItem owns its list surface and PlaylistListRowView owns its offline-aware
feedback, using the same accent tint as TrackRow. Generic EntityRow and all other no-hover
families retain their contract. Scenes use these actual domain views, not local hover repairs.

Fixture actions never call the API, audio engine or persisted preferences. Full card artwork,
Home instruments, native/AT certification and real production writes are not claimed here.

Second-batch checks: initial consumer pack114/17files; final affected follow-up102/9files,
including native DND7, public/authenticated crate pages, picker, create/edit and playlist hover.
Shared57/6files, Listen policy31/7files and Desktop50/7files pass. Four browser cases pass at
375/1200px × both hosts: real 8 px field gaps,40px Input/Select,44px actions,48px row artwork,
V2 coverflow304/400px, both hover families, native submit, picker/move/remove, owner restrictions,
create/edit/pending/confirm/read states and no overflow/API requests. All5typechecks (Listen,
Desktop, Admin, shared UI, Storybook), changed lint,3builds and catalogue pass. Initial Listen
JS202302Bgzip/24assets stays below307200B. One fresh independent review's composition mismatch
was reproduced and corrected; no rereview loop. No native/AT or live-write certification.
Evidence: `.artifacts/review/1bb-details-*` and `1bb-collection-details.png`.

### 1BB amendment — domain catalog search and playlist artwork

`Listen/Search/CatalogSearch` documents the actual Listen-local controlled search view.
Its `kinds` accepts tracks, albums, artists or any subset; the existing controllers retain
query/debounce, API calls, permissions and mutation authority. Playlist track search and the
crate album picker adopt it. TopBarSearch retains its specialized combobox/recents behavior
and is not migrated in this amendment. This adds no shared component or invented Admin consumer.

`listen-catalog-search--all-kinds` and `review-1bb-catalog-search.html` share CatalogSearchReview,
with all three types, individual/subset stories, real field/row components, 48px artwork,
loading/error/retry/empty states and local add/remove callbacks. Existing results remain mounted
while refreshing. The review uses the actual playlist composer view and conversion helper.

Playlist search, newly selected tracks, reopened editable tracks and collage artwork now retain
the album identity supplied by the API. Canonical global/local/entity routes and managed
CrateImage handle artwork; missing identity retains the fallback rather than inventing a route
from names. No per-row metadata requests or new catalog endpoint parameters are introduced.

Checks: 24 targeted tests across 7 files, 32 consumer/policy tests across 6 files and 28 shared
policy tests across 3 files pass. Eight browser cases cover both search and collection details
at 375/1200px in Storybook and the standalone host: subsets, artwork preservation, read states,
8px field gaps, 44px actions and no overflow/API requests. Listen, Desktop and Storybook types,
changed-file lint and all three builds pass. Initial Listen JS is 202335B gzip across 24 assets,
below 307200B; catalogue remains 53 documented/93 entries/120 sources. RED-to-GREEN coverage
includes missing artwork identity, selected-row artwork and composer collage artwork.

Read-only production search also verified that Meds loads the same album cover in results,
the local selected row and collage. The unsaved draft was canceled; no production playlist
was changed. Evidence: `.artifacts/review/1bb-search-*`, including
`1bb-search-real-covers.png`. All three preview services remain active; the second 1BB batch
and this amendment remain uncommitted for review.

### 1BC Explore and browse — first batch

The complete second1BB collection/editor/search batch was approved and published as `728af01c`.
`Listen/Explore and browse`, `Reviews/1BC/Explore and browse` and `review-1bc-explore.html`
reuse ExploreBrowseReview and the actual Listen-local ExploreFeatureCard, ExploreDecades,
ExploreMoodChoices, GenreTileView, FacetHeroView, BrowseDetailFrame and BrowseReadState.
No new shared component/foundation variant or catalogue hash is required for these adapters.

| Surface            | Production adoption                                                                                                                                                                | Review and consumer contract                                                                                                                         |
| ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| Explore landing    | Feature destinations use solid Card; decade navigation uses FilterChip action; moods use Button/MonoLabel                                                                          | Local navigation/play request and pending completion, zero mood counts; actual controllers retain transports and playback                            |
| Genre room/related | One GenreTileView composes Card, EntityPrimaryAction and MonoLabel; GenreTile retains managed fallback, long press and action menu                                                 | Actual presentation with/missing artwork, relation context, long names and separate action; actual menu/fallback consumer tests remain authoritative |
| Genre detail       | FacetHeroView keeps PageHero background, original gradient and approved offset; genre counts use MonoLabel                                                                         | Actual hero/actions with local callbacks, zero counts, unchanged image authority; existing artist/album/show card grids are retained                 |
| Decade/category    | BrowseDetailFrame composes PageHeader/BackLink/MonoLabel; real pages keep their ArtistCard/PlaylistCard grids                                                                      | Read states/zero counts/identity casing and Back; no simulated data fetches                                                                          |
| Route/read state   | Exclusive browse selections preserve unrelated query values/hash; initial failures retry rather than masquerading as empty/not-found; cached content survives revalidation failure | Route-level tests and shared fixture callbacks, genuine404 remains distinct                                                                          |

The Scene and label rooms group mirrors Explore's FacetRooms: Scenes and Labels sections of room
tiles (cover, 2 to 4 photo mosaic, and tiles with no artists, no count and no backdrop) that open
`/scenes/{slug}` and `/labels/{slug}`; the Empty read state hides both sections, heading included.
It uses the same FacetTileReview mirror as the Home review.

This batch covers R02 only. Artist, upcoming/show/release, Radio/Paths and future wheel/maps stay
in their later1BC/H3 batches. The historical mockup is unchanged; no API/audio/preference writes
come from fixture actions. Three preview services remain active. This new1BC batch stops for
review before commit. Focused validation evidence is recorded in `.artifacts/review/1bc-*`.

Final1BC review adds the actual `useGenreTileArtwork` lifecycle to the scene: invalid local
image, next candidate, exhausted fallback and refreshed candidate. Production and review reuse
the same hook. The independent review's layering defect is corrected in GenreTileView itself:
background image/scrim stay below text inside the isolated solid Card; whole-tile navigation and
independent menu remain intact. Not-found Back now keeps the same URL context contract.

Validation: 53 scoped Listen tests/8files,31Desktop tests/3files,28shared policy tests/3files;
4browser cases at375/1200px × both hosts. Listen/Desktop/Storybook types, changed lint,3builds,
bundle202372Bgzip/24assets under307200 and unchanged catalogue pass. Live Explore/punk genre
inspected readonly with real data. No actual playback/writes/native/AT or new canonical snapshots
claimed. Evidence screenshot: `.artifacts/review/1bc-explore-review.png`. Stop1BC first batch
for Diego.

### 1BC amendment — desktop menus in Chrome

Runtime diagnosis captured the reported desktop browser at2560px with a fine hover pointer,
no coarse pointer, no native runtime, but `maxTouchPoints=10`. The previous detector treated
capacity as touch dominance and forced the action sheet. ContextMenu now respects the canonical
fine-pointer/hover capability before classifying reported touch points. Its controller and
renderer share the same detector. Narrow/coarse/mobile/Capacitor policy and positioning remain.
Temporary Vite-only diagnostics were removed and the served HTML/config verified clean.

The existing ContextMenu entry is now documented at `Components/Actions/ContextMenu`, including
native keyboard/submenu/focus, media header, disabled/destructive actions and desktop/sheet
contracts. This completes its pending entry before modifying the shared source; it does not
invent an Admin consumer (Admin's current MusicContextMenu uses the separate shadcn family).
`Reviews/1BC/Context menus` and `review-1bc-menus.html` share the actual controlled component,
useItemActionMenu and target/controller, without API/audio writes or scene CSS repairs.

Regression evidence: two genuine RED rendering/controller assertions for the observed10-point
fine-pointer environment become GREEN. Shared menu pack74/6files, Listen consumers26/4files
and showcase/preview policy23/2files pass. Eight browser cases cover normal desktop, the exact
reported-touch desktop, phone and coarse tablet in both hosts; they exercise positioning,
disabled actions, submenu keyboard/action, Escape/focus restore and no API/overflow/errors.
Listen/Desktop/Admin/shared/Storybook types, changed shared lint, builds and bundle pass.
Initial Listen JS202350Bgzip/24assets stays below307200; catalogue54documented/93entries/120sources.
Logs: `.artifacts/review/1bc-menu-*`; screenshot `1bc-desktop-menu.png`. New1BC remains uncommitted.

### 1BC Artist — second batch

Base Explore/browse and Chrome menus published as `a89bac48`. Artist detail continues H2:
ArtistHeroView + ArtistHeroActionsView, canonical read states with cached content preserved,
ArtistBioProfile/Text/Frame/Presentation catalogue entries, original V2 discography/community
card geometry, solid show preparation Card and actual setlist modal/HairlineRow readout. The
shared components have real Listen and Admin consumers; artist page/show-prep/controllers stay
Listen-local. Upcoming show cards/instruments, Radio and Paths remain separate next batches.

### 1BC · Upcoming and shows (third cut)

`Listen/Upcoming and shows` and `Reviews/1BC/Upcoming and shows` use the same production views
as `review-1bc-upcoming-shows.html`. The historical mockup stays unchanged.

| Listen-local composition                    | Actual adoption and contract                                                                                                                                                             |
| ------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ShowsPageView                               | Radar personal/genre reads, real summary values including zero, canonical filters/search, featured/coming-up/recent sections and loading/error/retry/empty/cached states.                |
| UpcomingEventRowView / UpcomingEventArtwork | Compact show and release identity, existing 88px media role through MediaCover, solid object surface and independent native navigation/toggle/action regions.                            |
| UpcomingDateStamp                           | Same local month / 24px display day / weekday in both row kinds; MonoLabel captions, semantic full date, no fabricated or impossible date.                                               |
| UpcomingReleaseRowView                      | Real release navigation and informative state/countdown below identity; unavailable album access remains absent. Existing menu builder and managed artwork stay in ReleaseRow.           |
| UpcomingShowCardView                        | Row/preview/feature ticket reused by Radar and Artist; responsive content measurement, canonical 44px actions, unchanged ticket/perforation/type scale and specialized setlist playback. |
| UpcomingMonthGroupView                      | Actual month caption/separator and 8px gap before the first event. Month language follows the consumer locale.                                                                           |

These domain compositions have no Admin consumer and therefore remain in Listen, using existing
shared foundations. No shared catalogue status/hash or baseline changes are needed for this cut.
The fixture covers filter/search/expansion/menu/attendance/featured transitions, pending controls,
long content, image fallbacks, zero/missing profile values and all read states. Its callbacks are
local and never call the API, audio or persisted preferences.

Radar's legacy payload supplies genre names without percentages. Actual expanded tickets lazily
read the existing artist resource via useApi's cache only when needed; closed rows and complete
profiles skip the read. Matching identities and genre names/slugs preserve source/zero values;
failed or unavailable reads retain names without invented percentages. Artist's existing rich
profile continues to skip that read. This fixes the reported Fontaines D.C. Radar case.

Order is chronological across shows and releases; stable event IDs retain expansion/attendance
when a search changes list positions. Radio, Paths and new map/setlist instruments remain pending.

`Listen/Artist`, `Reviews/1BC/Artist` and `review-1bc-artist.html` share the actual pure production
views. Managed image/menu/enrichment/API/player authority stays in adapters. Grid specimens
inject EntityCard, the existing base used by managed cards; they do not invent an app data flow.
The historical mockup is unchanged. Profile examples cover missing data versus real 0, members,
full-width paragraphs, dates, genres with percentages including 0%, local callbacks and dialogs.

Diego's confirmed secondary-caption standard now applies throughout the current code:

| Owner                   | Current adoption                                                                                                                                                     |
| ----------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| HeroActionBar           | Generated Radio/Setlist/Download/Edit/etc. secondary captions and More, across Artist/Album/Crate/Playlist/CuratedPlaylist/HomePlaylist/Genre and any other consumer |
| ArtistHeroActionsView   | Injected Follow/Following and Share; keeps the original action order                                                                                                 |
| AlbumActionsView        | Add/Added and Share captions                                                                                                                                         |
| Crate actions           | Follow/pending caption                                                                                                                                               |
| BandcampSecondaryAction | Both actionable and owned secondary presentations; normal Bandcamp text button keeps its role                                                                        |

The scan covered JSX vertical action patterns and shared hero recipe consumers in Listen,
Admin and shared UI. No separate matching vertical secondary-action family was found in Admin;
its conventional text buttons and icon-only tooltips keep their own roles. Navigation captions,
file-drop instructions, metadata and primary Play/Shuffle are not secondary action captions.
Use actual MonoLabel and inherit parent color. No Button foundation typography change.

The final review adds independent injected artwork without a URL, actual More/Bandcamp action and
owned specimens, and long-name interaction. BandcampSecondaryActionView is the production pure
view; the transport and purchase/import authority remains in BandcampSupportButton. The artist
scene imports the actual Listen viewport/safe-area metrics for mobile modal sizing.

Validation at the Artist review stop: Listen101/15files, shared35/5, Admin38/3, Desktop28/3,
policy27/3, browser4/4 (both hosts375/1200), plus13affected Artist consumer checks after the
image-source fix. Types, changed Listen lint and three individual builds pass; initial JS
202395gzip bytes remains below307200. Catalogue58documented/93entries/120sources. One fresh
review's artwork injection regression is fixed RED→GREEN, including photoContent without URL.
Fixture backgrounds are decoded images; cache versioning remains in the app adapter.
Evidence: `.artifacts/review/1bc-artist-*`, screenshot `1bc-artist-review.png`. Three services
remain active; this Artist cut stops without commit for Diego.

The real page integration also verifies successful attendance mutations refetch the authoritative
Radar snapshot, updating its summary and featured selection in both directions. Genre reads
opt into reporting cached HTTP failures so an authoritative404 hides stale events and counts;
transient failures keep cached content. The default behavior of useApi stays unchanged for
other callers. Genre profiles skip initial revalidation on reopen while normal invalidation
and explicit refresh remain available.

### 1BC Radio and Paths

`Listen/Radio and Paths`, `Reviews/1BC/Radio and Paths` and
`review-1bc-radio-paths.html` share actual Listen-local page/seed/station/endpoint/detail and
cover journey views. Shared foundations are reused without internal scene repairs. Search now
supports the genre domain alongside artist/album/track; each caller still limits its kinds.
Diego's final Paths amendment replaces the coverflow with one large cover and a pixelate-blur
transition, plus a keyboard-accessible 48 px thumbnail strip. A track change or explicit play
moves the stage; keyboard inspection alone does not play or move it. The WebGL2 renderer loads
lazily and only animates during transitions; hidden/reduced motion swaps instantly and failed
textures/unsupported WebGL use the HTML/CSS fallback. Managed artwork, a bounded bitmap cache,
complete track rows, real IDs, radio debounce/start and path create/save/regenerate/delete remain.
Fixture callbacks are local; no API/audio/preferences are changed. See the approved
Paths cover transition design. Settings and this Paths amendment are approved for a joint commit.

## Listen Settings — first 1BD cut

`listen-settings` inventories the real Listen-local field/page/Interface/Language/Playback,
account profile/password/linked accounts and Connect devices views. Review scene
`reviews-1bd-settings--complete` and `review-1bd-settings.html` reuse those components directly.
Five canonical Settings tabs cover Preferences, Playback, Account, Connections and Offline, in the same order and composition as production. Fixtures isolate runtime capabilities,
disabled actions, long values, read/loading/error/empty/cached states and feature-off omission.
All callbacks stay local: no preference persistence, credentials, audio or API writes. The
production adapters retain those boundaries, and device revoke still requires confirmation.
MonoLabel adds subtle/accent tones and InstrumentPanel forwards label.tone; both existing shared entries are updated and refreshed. Settings section captions opt into accent while field labels remain subtle. Interface fields use a container-based1/2/3-column grid.
Other Settings integrations and social/import/sharing remain subsequent 1BD cuts.

Settings Select options expose explanations before selection, including accessible descriptions,
while the trigger keeps a concise fixed-width value. Current-language/last-seen prose and device
platform values preserve case; only captions use MonoLabel. Shared default-tone regression checks
include a real Admin InstrumentPanel consumer.

The approved 1BD navigation amendment groups Interface/Language/show location in Preferences,
player/sleep timer in Playback, profile/access/quick links in Account, Connect/external services/
native servers in Connections, and downloads/storage in Offline. Production uses `?tab=` with
back/forward and unknown-value fallback; inactive panels remain mounted and hidden to preserve
form drafts and operation ownership. The existing Tabs strip scrolls horizontally on mobile;
selected URL/history tabs are revealed without a vertical page jump. No new shared foundation
or local tab skin. The isolated scene reuses the real page frame and OfflineSettingsView; location,
external integrations and quick links awaiting visual reconciliation are explicitly annotated,
not duplicated controls. Offline storage/quota/actions remain in the production adapter.

Account now separates Profile, Listening preferences, Connected accounts and Security using the
actual AccountSettingsView in production and both hosts. Email is the first readonly Input
(copyable, not disabled); ordinary fields use two columns where they fit, and Bio spans the row.
ConnectedAccounts uses existing OAuth brand glyphs, compact EntityRow, StatusDot and nearby ghost
Button actions inside a bounded list. Provider API IDs, busy state and link/unlink ownership stay
unchanged. `reviews-1bd-settings--account` and `review-1bd-settings.html?tab=account` open this view.

SettingsPanelActivity is Listen-local lifecycle context, not a new shared foundation: inactive
panels keep drafts/controllers but close Select/sleep menus and credential/device confirmations.
The tab strip also reveals the selection after container/orientation changes. Browser history
with an open credential confirmation and dropdown has dedicated regression coverage. No live
production settings or credentials are changed by review callbacks.

Diego's final Account amendment removes the Listening timezone field and the manual device-zone
button from production and both review hosts. The unused field/view/test are removed. Existing
app-shell TimezoneAutodetect retains its initial detection/persistence behavior; Settings no
longer exposes an automatic value as an editable preference. Pulse remains under Listening
preferences. The automatic timezone tests and Account-absence regression cover this boundary.

## Listen Settings — remaining 1BD compositions

`listen-settings-integrations` inventories ShowsLocationView, OpenSubsonicSettingsView,
ScrobbleSettingsView, BandcampSettingsView, OfflineSettingsView and ServersSettingsView. `reviews-1bd-settings-remaining--complete` and
`review-1bd-settings-remaining.html` share the exact same scene; the earlier full Settings
scene also consumes these real views, replacing its pending annotations. The new review has
Location, Connections, Offline and Servers tabs and explicit local controls for read,
busy, native, connected, long-value, empty, unsupported and quota-less cases.

FormField owns uppercase captions and8px gaps; SelectRow owns stable scalar choices; Input,
Textarea and Button retain canonical geometry. City lookup composes AppPopover/AppMenuButton
with combobox keyboard/IME semantics. Provider/server lists reuse EntityRow and StatusDot.
Offline uses actual meter semantics including0/0 and quota absence, with canonical text actions.
Bandcamp artwork rendering remains injected from the production managed-image adapter.

Read failures in location, scrobbling and Bandcamp expose retry rather than claiming default,
disconnected or zero-count data. API payloads, key reveal/copy/confirm, OAuth/native completion,
server-session removal order, offline storage and navigation remain in existing adapters.
Server view props contain display descriptors only. Fixture actions do not read or write APIs,
preferences, credentials or audio. The automatic timezone is not reintroduced. Social, imports,
sharing and the later1BE families remain outside this Settings cut. Stop for review before commit.

The final review pass preserves verified Bandcamp identity/Disconnect when only totals fail;
a separate totals retry cannot relink the account. Native cancellation and provider disconnect
use the existing busy gate. Manual IP detection retains notifications. City suggestions ignore
obsolete responses, respect focus/Escape dismissal and visibly identify the keyboard choice.
Connected usernames preserve case outside StatusDot. These cases have adapter/view/browser tests.

Diego’s Account amendment removes the redundant Quick links region from production and both
review hosts. LinksSection, its unused LinksSettingsView and fixture are removed. The normal
user-menu sign-out remains available; Account ends with Security. The server story retains its
stable id and is now displayed as Servers. Account regression tests check the reduced composition.

### Listen Community — 1BD

`Listen/Community` and `Reviews/1BD/Community` document the actual directory, public profile,
connections and desktop profile-card views. The same scene is available at
`http://127.0.0.1:5186/review-1bd-community.html`. Search/identity and public library/network
slots retain app controller authority; the fixture supplies only static imagery/data and local
callbacks. Names/bios retain case; technical captions use MonoLabel. Read failure never means
verified empty/zero, and directory search discards obsolete replies. Own-profile/busy follow,
ready/loading/error, empty/zero, long content and both connection modes are reviewable.
No shared foundation changes; catalogue fingerprints remain intact. Run `community-review.spec.ts`
with one worker for both hosts at375/1200px,8px field gaps, control geometry and no API/storage
side effects. Production follow, public collection access and authenticated artwork remain
covered by Listen adapter tests; live QA stays read-only.

### Approved action-label amendment — 1BD

`Reviews/1BD/Action labels` and `review-1bd-action-labels.html` share one small scene using actual
SectionHeader and ContextMenu components. Diego approved both changes: View All uses the same
accent MonoLabel and glowing decorative dot in section buttons, profile links and search;
context-menu action/disclosure options use uppercase MonoLabel while preserving state colors
and media-name case. SectionHeader/SectionActionLabel own the caption/marker composition.
Component entries, docs and targeted fingerprints are current. `action-labels.spec.ts` covers
both hosts375/1200, touch targets, option wrapping/full-label titles, keyboard navigation and
local-only callbacks; `context-menu-input.spec.ts` retains desktop/touch detection coverage.

The same review includes enabled/disabled MonoLabel link feedback and the actual player-bar
Playing from caption (source names retain their case/navigation). Listen/Player/SourceLabel
documents its desktop visibility and session restoration. The existing Artist review and
ArtistBioProfile entries cover Show more and More/Less through shared SectionActionButton:
accent MonoLabel/dot,44px target and text alignment without an inset. Both expansion states
remain functional; no fixture API/audio or preference writes.

### Listen Sharing and imports — 1BD

`Listen/Sharing and imports` and `Reviews/1BD/Sharing and imports` use the actual ShareSheetView,
BandcampPageView/item/actions, UploadView, RemoteImportView and existing contribution rows and
withdrawal confirmation. The same tabbed scene is `review-1bd-sharing-imports.html` on5186.
Native sharing, canvas/fonts, clipboard, authentication, import permissions, task/SSE/idempotency,
upload/chunk protocol, export and withdrawal remain in production adapters. Fixtures call only
local callbacks: no API, native share, clipboard, storage or audio side effects.

Bandcamp tiles reuse the actual album EntityCard, including the upper-left cover menu, normal
artwork inset and uncompressed identity. Purchases lead in the larger region as an album-card grid;
Radar follows as56px EntityRow items, retaining Open on Bandcamp and permission-guarded import.
Purchases remain first on narrow screens; Wishlist keeps its grid. Failed reads offer retry rather than
fake zero totals. Unknown byte/download progress stays indeterminate. Upload has a real file
drop target with decorative CrateLogo, centered canonical file-picker Button and format hint;
its hidden native Input remains the picker transport. Drop stages files until explicit import,
text/empty drops preserve the selection, and in-flight uploads reject replacement. All seven
locales include the picker action. No new shared file-control variant or mockup specimens.

`sharing-imports.spec.ts` covers both hosts375/1200px, real drop events, known/unknown progress,
modal focus return, item menus,8px field gaps, overflow and no API/storage writes. MonoLabel's
entry also demonstrates foreground-only hover/focus on enabled native EntityRow action buttons;
regular filled Buttons and disabled/read-only captions retain their roles.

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

## Listen web closure checkpoint

Reviews/1BE/Listen web closure and the matching 5186 review share WebClosureReview.
System/Listen web closure provides the same Coverage evidence without a second scene.
See [scope, evidence and follow-up](./LISTEN_WEB_CLOSURE.md). Active Listen contracts are
documented; the remaining 15 global entries retain their explicit Admin/gated/unreferenced
classification. Native-device certification remains separate.

Observability checkpoint: [Collection integrity](http://127.0.0.1:5186/review-observability-integrity.html).
The actual System Health page has six fixture states: observed, Redis unavailable,
empty, partial, stale and legacy. The scene is shared with Storybook and issues no
backend requests. See `docs/technical/evidence/observability/pr1a-checkpoint-2.md`.

### Admin AI action orbs

`Reviews/Admin/AI action orbs` and `review-admin-ai-action-orbs.html` share
AdminAiActionOrbsReview. The scene renders the real Admin `AiThinkingOrb` and the state/variant
map in `app/ui/src/lib/ai-actions.ts` for every AI action kind: idle (the shared idle orb, idle/blink) and
running at 20 px inside the shared lg Button, running at 64 px, and the frozen reduced-motion
frame, with the action ids each kind covers. Admin-local, so no catalogue entry or hash is
needed. Browser checks: `admin-ai-action-orbs-review.spec.ts`, both hosts. Baselines come from CI.

### 1BF Facet pages

`Reviews/1BF/Facet pages` and `review-1bf-facet-pages.html` share FacetPageReview. The scene
renders the actual Listen-local FacetHeroView, FacetBackdropView, GenreTileView and
`buildFacetPageModel` from scene and label fixtures shaped like `GET /api/scenes/{slug}` and
`GET /api/labels/{slug}`, plus the shared FacetPillRow, HeroActionBar, MediaGrid and EntityCard.
Like the 1BC adapters, these components are Listen-local: no catalogue entry or hash is needed.

| Surface        | Production adoption                                                                                             | Review contract                                                                                                                                 |
| -------------- | --------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| Hero           | FacetHeroView with the scene or label eyebrow, place/country/years subtitle and only the artist count as meta   | One primary Play (facet radio); Share visible on desktop, inside the menu sheet on mobile; Copy link                                            |
| Artwork        | FacetBackdrop wraps FacetBackdropView with CrateImage and artist photo URLs                                     | Admin cover, adaptive mosaic of 1 to 4 fixture images (Artists control), or none; the view is the same, only image loading differs              |
| Pills, context | FacetPillRow; GenreTileView tiles with kicker, name, artist count and a dimmed FacetBackdrop (`variant="tile"`) | Fixture tiles: a cover, a 3- and 4-photo mosaic, and a tile with no artists (no count, no backdrop); Sparse hides pills, context and top albums |
| Members        | FacetPage uses ArtistCard and AlbumCard                                                                         | The review uses EntityCard: the real cards need the player provider and `/api` artwork                                                          |

The FacetPage layout itself is mirrored in the scene, not imported: it depends on `@/` modules that
neither review host resolves for Listen. The Listening control shows the phase 3 states: Played
(the real FacetListeningLine, "12 plays and 3 of 23 artists heard in the last 90 days" and "10 new
to you", plus the mirrored All, Heard and New to you filter with its visible "Filters: all time"
note), All heard (no "new to you" clause and no New to you chip) and No plays (no line, no filter,
no note). The summary fixture is shaped like `GET /api/me/facets/{kind}/{slug}/summary`. Fixture
actions report to the event line; no API, audio, share sheet or clipboard calls.
Browser checks: `facet-pages-review.spec.ts`, both hosts at 375/1200 px.
