# app/ui — Admin web app (crate-ui)

Scope: everything under `app/ui/`. Platform rules (DB, workers, deploy, testing policy) live in the root `AGENTS.md`; this file only adds admin-specific guidance. Shared UI rules live in `app/shared/AGENTS.md`.

V3 shares one identity, tokens, primitives, recipes and interaction rules with the other app.
Only domain components/workflows differ; do not add app-specific foundation variants. Bootstrap
uses `@crate/ui/lib/crate-identity` and `@crate/ui/lib/interface-preferences`.

## Visual reviews

Before implementing or reviewing an Admin page's visual changes, follow the reusable
[Admin UI visual review guide and checklist](./ADMIN_UI_REVIEW_CHECKLIST.md). Listen is the
primary visual reference; reuse `@crate/ui` components when available, and add new shared
components there only when both Admin and Listen use them.

## Directory map

```
src/main.tsx, App.tsx      Entry + router. All pages are React.lazy() routes wrapped in ProtectedRoute/CapabilityRoute
src/pages/                 One file per route (32 pages) + pages/federation/ (panel components for Federation.tsx)
src/components/layout/     Shell.tsx (sidebar + Outlet + CommandPalette + keyboard), Sidebar.tsx (navItems + capabilities), SearchBar
src/components/ui/         Admin barrel (index.ts): re-exports @crate/ui shadcn/primitives + admin-local widgets
src/components/<domain>/   album, artist, genres, users, scanner, shows, track, playlists, auth, admin (ops-surfaces.tsx)
src/contexts/              AuthContext (cookie session + capabilities), OpsSnapshotContext (ops-snapshot + ops-stream)
src/hooks/                 use-api, use-sse, use-task-events, use-task-poll, use-notifications, use-llm, use-keyboard
src/lib/                   api.ts (client instance), library-routes.ts / utils.ts (wrap app/shared/web), tasks, sentry
src/test/                  render-with-admin-providers.tsx (MemoryRouter + mocked AuthContext)
index.html                 Shared fixed V3 identity; no material selector
src/index.css              Imports Roboto, @crate/ui tokens, Tailwind; @source "../../shared/ui"
```

## Hard rules

- Data fetching: `useApi<T>(url)` from `@/hooks/use-api` and `api<T>(url, method?, body?)` from `@/lib/api`. Do not import `createApiClient`/`createUseApi` from `app/shared/web` directly; the admin instances wire Sentry (`captureApiError`) and the 401 redirect to `/login?redirect=...`.
- Auth is cookie-based (`/api/auth/me`, `/api/auth/heartbeat` with `app_id: "admin-web"`, `/api/auth/logout`). No bearer tokens, no localStorage tokens. Gate UI by capability via `useAuth().hasCapability(...)` / `hasAnyCapability(...)`, not by role name.
- Every route must be gated: `CapabilityRoute anyOf={[...]}` in `App.tsx`, and the matching `navItems` entry in `Sidebar.tsx` must declare the same `capabilities`.
- Pages are named exports (`export function Tasks()`); `App.tsx` maps them with `lazy(() => import(...).then(m => ({ default: m.X })))`.
- Surfaces share the fixed solid Crate V3 identity with Listen. Do not add material selectors or
  hardcode card backgrounds; use shared token classes (`bg-card`, `border-border`, `text-foreground`).
- Charts: Statistical charts (bar, line, pie, scatter, heatmap, radar) use Nivo with the app's token-resolved theme. Instruments (EQ curve, genre wheel, readouts, rails, lanes, gauges, maps, mood map, heatmap band, ticket, crossfade strip, orbit, topology) are hand-built SVG, HTML/CSS, Canvas 2D or WebGL2, following `docs/plans/2026-10-14-crate-v3-design-system.md` §3.5. No new chart libraries; recharts stays out. Declared exception (Diego, 2026-11-01): the optional 3D stack topology view in `src/components/admin/stack-map-3d/` uses three.js (with `three/examples/jsm` lines, post-processing and BufferGeometryUtils), lazy-loaded as `three-vendor`, with the 2D map as default and fallback; see DS §3.5. Do not use three for other instruments. `@nivo/*` is already in package.json, bundled into the `charts-vendor` chunk by `vite.config.ts`; recharts is not installed in app/ui.
- V3 target: almost all Admin icons are retired, including redundant icons beside labelled
  actions/navigation. Use text, numerals, rules and dots with state words. Only reviewed functional
  exceptions remain, sourced from `lucide-react`; preserve accessible names and keyboard/touch
  behaviour. Diego confirmed on 2026-10-17 that conventional UX glyphs stay: back/forward,
  collapse/expand, menu/close/search, etc. Record actual retained sites in the migrated scope;
  this does not retain redundant glyphs beside page destinations, labelled actions or metrics.
  Diego added on 2026-10-19: conventional basic item actions such as Remove may be icon-only,
  with a descriptive accessible name/title and the shared 44px target. Header actions follow the
  approved compact recipe below; ambiguous domain operations and final confirmations keep text.
  See the reviewed action inventory
  in docs/plans/2026-10-19-crate-v3-admin-action-icons.md; proposals are not blanket migrations.
  Task 1b.8 / DS §1.7 owns the migration, which is not completed globally.
  Toasts: `toast` from `sonner`.
- Page header actions use shared Button `variant="ghost"` / `size="icon-lg"`, shared Tooltip,
  descriptive aria-label/title and aria-hidden glyphs, aligned at the upper right. Keep busy,
  disabled, capability and dynamic action names. Back navigation stays outside the identity
  block; narrow layouts respond to available container width without compressing the title.
  PlaylistEditor is the approved reference (Copy, Eye, ListRestart, Save). Follow
  docs/plans/2026-10-19-crate-v3-admin-header-actions.md and register concrete glyph sites;
  Diego explicitly authorized all18inventoried headers and playlist row actions in local1AQ.
  Other proposals are not a mass-migration instruction or a new backend contract. Use the Admin
  PageHeader composition (now a compatibility adapter to shared ActionGroup/ActionButton). Repeated-row tooltips name only the action (Edit/Delete/Activate/
  Deactivate); accessible labels retain the object. Avoid duplicate Card + row padding.
  Disabled icon actions must still expose their tooltip by pointer/keyboard while their native
  Button remains disabled. Keep that Button node stable across busy/availability changes.
- Categorical form fields use the shared Select even with few choices; Category, Match and Sort
  in playlist creation/editor are the first explicit 1AQ sites. Filters and binary state toggles
  keep their chips. Preserve values/defaults and register reviewed short form Select sites in
  the shared source policy. Do not mass-migrate earlier consumers outside their checkpoints.
- Input and Select share the form recipe: 40px with a fine pointer, 44px with a coarse pointer.
  Preserve equal heights within form rows; do not force individual fields to 44px with local
  overrides. Basic action buttons keep their shared 44px target.
- No emojis in UI text.
- Sidebar destinations and section captions use the shared uppercase MonoLabel. Section captions
  use its accent tone; destinations change foreground to accent on hover without a background fill.
  Keep the active marker, counters, capability gates and 44px navigation targets in all presentations.

## Typography roles

- Bricolage Grotesque is for page titles, section headings and entity titles.
- Roboto is for readable copy, form values, buttons and general interface text. In Admin,
  `font-sans` resolves to the Roboto brand face.
- JetBrains Mono is for MonoLabel and other uppercase labels, compact metadata, numbers and
  tables, dates, technical states and identifiers. Keep its supplied weight at400.
- Keep these roles consistent instead of choosing a face by component or page.

## Snapshot streams and SSE

Admin surfaces are snapshot-backed: REST snapshot for first paint, then an SSE stream pushes full replacement payloads.

| Stream                                 | Consumer                                                                                                          |
| -------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `/api/admin/ops-stream`                | `src/contexts/OpsSnapshotContext.tsx` (single shared connection; Dashboard and ops widgets read `useOpsSnapshot`) |
| `/api/admin/tasks-stream?limit=...`    | `src/pages/Tasks.tsx`, `src/pages/Health.tsx`                                                                     |
| `/api/admin/health-stream`             | `src/pages/Health.tsx`                                                                                            |
| `/api/admin/logs-stream?limit=100`     | `src/pages/Logs.tsx`                                                                                              |
| `/api/admin/stack-stream`              | `src/pages/Stack.tsx`                                                                                             |
| `/api/events`, `/api/events/task/{id}` | `hooks/use-notifications.ts` (via `useSse`), `hooks/use-task-events.ts`, `lib/tasks.ts`                           |

Rules for stream code:

- Effect dependency arrays that open an `EventSource` must contain only connection identity (URL, query, auth/capability booleans). Never include the payload state, timers, or anything the stream itself updates; that reconnects on every message.
- Follow the `OpsSnapshotContext` pattern: `disposed` flag, close + `setTimeout(connect, 5000)` on `onerror`, clear the timer and close in cleanup, `withCredentials: true`.
- Keep mutable bookkeeping (in-flight refresh, last refresh time, reconnect timer) in refs, not state.
- Reuse the existing connection: read ops data from `OpsSnapshotContext` instead of opening another `ops-stream` per component.
- Snapshot endpoints are precomputed by the projector. Do not add `?fresh=1` polling loops; `OpsSnapshotContext.refresh(true)` is already throttled (1.5s) and fired on focus/online.
- `react-hooks/exhaustive-deps` is OFF in `eslint.config.mjs`, so the linter will not catch bad or missing deps. Review dependency arrays by hand.

## Adding a page

1. Create `src/pages/MyPage.tsx` with `export function MyPage()`.
2. Register a lazy import and a `<Route>` inside the Shell route in `src/App.tsx`, wrapped in `CapabilityRoute anyOf={[...]}`.
3. Add a `navItems` entry in `src/components/layout/Sidebar.tsx` with the same capabilities and, if it should be reachable from Cmd+K, the capability-gated page list in `src/components/layout/CommandPalette.tsx` (it is maintained separately from navItems).
4. Fetch with `useApi`; build entity URLs with `@/lib/library-routes` and encode path segments with `encPath` from `@/lib/utils`.
5. Add `src/pages/MyPage.test.tsx` using `renderWithAdminProviders` from `src/test/render-with-admin-providers.tsx`.

## Adding a component

- Admin-only: put it in `src/components/<domain>/`. Generic admin widgets go in `src/components/ui/` and get exported from `src/components/ui/index.ts`.
- Needed by listen too: move it to `@crate/ui` (see `app/shared/AGENTS.md`), then keep a thin admin wrapper only if admin needs to inject behavior (example: `components/auth/OAuthButtons.tsx` wraps `@crate/ui/domain/auth/OAuthButtons` and injects `api`).
- Import shared pieces by subpath: `@crate/ui/shadcn/button`, `@crate/ui/primitives/AppModal`, `@crate/ui/lib/cn`. The `@/` alias maps to `src/`.

## Commands

```bash
npm run --workspace=app/ui dev          # Vite on 5173; proxies /api to API_URL or http://localhost:8585
npm run --workspace=app/ui test         # vitest run (jsdom, src/**/*.test.{ts,tsx})
npm run --workspace=app/ui test:watch
npm run --workspace=app/ui typecheck    # tsc --noEmit
npm run --workspace=app/ui lint         # eslint --max-warnings=0
npm run --workspace=app/ui build        # tsc -b && vite build
```

CI (`.github/workflows/test-frontend.yml`) runs lint, typecheck, test and build for app/ui (lint also runs in the `eslint-ui` pre-commit hook). Coverage thresholds in `vitest.config.ts`: 50% lines/functions/statements, 40% branches.

## Pitfalls

- `src/components/ui/` still holds local copies of `image-lightbox`, `star-rating`, `QrCodeImage`, while equivalents exist in `@crate/ui/composites/*` and `@crate/ui/primitives/*`. AdminSelect and the three skeleton subpaths re-export shared implementations; the dead local ErrorState is removed in Task 1b.4. Route fallbacks use shared LoadingState. Confirmations use `@crate/ui/composites/ConfirmDialog`; its local copy retired in Task 1b.1. Check `@crate/ui` before adding another local variant; do not create a third copy.
- `src/components/shows/ShowCard.tsx` is Admin-local; the unused shared ShowCard was removed in Task 1.12. `@crate/ui/domain/shows/show-types` remains shared and used by Shows.
- Large pages (`Tasks.tsx` ~2200 lines, `Download.tsx` ~2000, `Health.tsx` ~1200) own their own streams. Extract hooks rather than adding more effects inline.
- Do not trigger heavy recomputation from the UI (aggregate counts, snapshot rebuilds). If data is missing, it belongs in a snapshot/projector change on the backend.
- Filesystem-mutating actions (tags, delete, move) must call endpoints that enqueue worker tasks; track progress with `use-task-events` / `use-progress-toast`.

Informative labels use shared `InfoBadge` (Mono12/16,24px,3px8px padding); standalone
numeric counters use its `counter` variant (6px inline inset). FilterChip and SegmentedControl
use12px with32/44px minimums; GenrePill remains the musical-domain component. Shadcn Badge
retains its API with the common informative recipe. No local type/geometry overrides; see
`docs/plans/2026-10-19-crate-v3-ui-labels.md`. This local1AQ rule supersedes earlier16px tags.

## Official icon language — Diego, 2026-10-19

Solar through `@crate/ui/icons` is the official icon set for Admin and Listen. New and newly
reviewed glyph sites use that catalogue. Earlier registered Lucide sites remain bounded until
migration in their owning groups; this is not a claim that all Admin glyphs have migrated.
AI actions show no glyph: since 2026-12-19 they wear the shared idle orb (see AI action orbs
below) and the Solar Bot robot is retired from AI controls. Do not substitute Sparkles or Bot
for AI actions.
Field captions use the shared uppercase recipe; mark non-label captions explicitly with
`data-slot="form-field-label"`. Preserve case in values, badges, filters and helper copy.

## AI action orbs

Diego approved a thinking orb while the model runs (2026-12-03), switched the package to
`@yogesharc/thinking-orbs` and replaced the robot glyph at rest with the package idle orb
(`idle`, `blink`, `AI_IDLE_ORB`) on 2026-12-19. Every AI trigger wears it, at rest and running:
use `AIButton` (it derives the orb from `actionId`) or render
`<AiThinkingOrb actionId=... running={busy} />` inside the control, with `AI_BUSY_CONTROL_STYLE`
on the busy control. No AI control shows a Bot or tag glyph; the policy test enforces it. Only `components/ui/AiThinkingOrb.tsx`
may import the library; `admin-icon-policy.test.ts` enforces that and the per-site coverage.
The single source of truth is `src/lib/ai-actions.ts`: `AI_ACTION_KIND` maps a registered action id
to a kind and `AI_KIND_ORB` maps a kind to its orb state and variant; a test reads
`app/crate/ai/actions.py` so a new action cannot ship without a kind, a permission and an egress
line. Pass `kind` only where one action id backs a different verb. 20 px for controls, 64 px for
the long waits that have room (the biography research and facet inference dialogs). The orb takes no Crate tint (it draws in `currentColor`, white on dark
Admin). The review is `Reviews/Admin/AI action orbs`.
