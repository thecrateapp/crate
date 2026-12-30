# Crate

Self-hosted music platform with enrichment, analysis, streaming, acquisition, federation and a
snapshot-backed read plane. Production manages roughly 1,050 artists, 10,900 albums, 138K tracks and
4 TB of audio.

This file holds the platform-wide rules. Each part of the monorepo has a scoped `AGENTS.md` with
the rules you need when editing it; read the one closest to the files you touch.

| Area                                 | Scoped instructions                   |
| ------------------------------------ | ------------------------------------- |
| FastAPI routers, schemas, middleware | `app/crate/api/AGENTS.md`             |
| Database layer, migrations           | `app/crate/db/AGENTS.md`              |
| Workers, actors, projector, daemons  | `app/crate/worker_handlers/AGENTS.md` |
| Listen app (web, PWA, Capacitor)     | `app/listen/AGENTS.md`                |
| Admin app                            | `app/ui/AGENTS.md`                    |
| `@crate/ui` and shared frontend code | `app/shared/AGENTS.md`                |
| Desktop app (Tauri)                  | `app/listen-desktop/AGENTS.md`        |
| Go read plane                        | `app/readplane/AGENTS.md`             |
| Rust media worker                    | `app/media-worker/AGENTS.md`          |
| `crate` installer (Go)               | `app/installer/AGENTS.md`             |
| Cast receiver                        | `app/cast-receiver/AGENTS.md`         |
| Documentation site                   | `app/docs/AGENTS.md`                  |

## Architecture

```
crate-api                (FastAPI, Python 3.13)  → :8585, /music read-only
crate-readplane          (Go)                    → low-latency snapshot/read routes + SSE relay, FastAPI fallback
crate-worker             (Python + Dramatiq)     → default + fast queues, content + ai + ai_bulk pools, service loop (scheduler, watcher, recovery), /music rw
crate-fast-worker        (Python + Dramatiq)     → extra fast-queue capacity, /music rw
crate-maintenance-worker (Python + Dramatiq)     → repair, sync, enrichment, maintenance queue, /music rw
crate-analysis-worker    (Python + native DSP)   → heavy queue, analysis and bliss daemons, /music read-only
crate-playback-worker    (Python + ffmpeg)       → playback prepare/transcode queue, /music read-only
crate-projector          (Python)                → outbox relay + Redis Streams domain events → warmed ui_snapshots
crate-media-worker       (Rust)                  → album/track ZIP packages with Redis progress/cancel
crate-ui                 (React 19 + Vite)       → admin web app
crate-listen             (React 19 + Vite)       → listening app (web PWA + Capacitor iOS/Android)
crate-listen-desktop     (Tauri 2)               → desktop shell around app/listen
crate-cast-receiver      (Vite, CAF v3)          → Google Cast receiver
crate-site               (Astro)                 → cratemusic.app (app/web)
crate-docs               (React 19 + Vite)       → technical docs
crate-brain              (FastAPI, separate repo) → optional precomputed catalog of artist facets, read-only; its activator is the only writer of the catalog (docs/technical/crate-brain.md)
crate-postgres           (PostgreSQL 15)         → data
crate-redis / redis-durable (Redis 7)            → cache, broker, invalidation replay, metrics, domain-event streams
```

`tools/crate-cli/` is the Rust CLI used for bliss similarity vectors and audio tooling.

## Platform rules

- The API mounts `/music` read-only. Every write to the library (tags, moves, deletes, artwork)
  runs in a worker task. Never write to the library from an API handler.
- All SQLAlchemy and transaction-scope usage lives in `app/crate/db/`. Code outside it calls
  functions from concrete modules (`crate.db.queries.*`, `crate.db.repositories.*`,
  `crate.db.jobs.*`). `from crate.db import ...` is forbidden outside the package and
  `crate/db/__init__.py` is a frozen facade; tests fail on either.
- Use `read_scope()` for reads and `transaction_scope()` for writes, and pass `session=` down so a
  request uses one transaction.
- Performance on hot paths:
  - Never `COUNT`/`SUM`/`AVG` over `library_tracks` during an HTTP request; precompute.
  - Batch lookups with `ANY(:ids)`; no N+1 loops.
  - Consolidate related reads into one CTE query instead of several `read_scope()` calls.
  - Never rebuild snapshots in a request; serve the cached surface and let the projector or a
    deduplicated task refresh it.
  - SSE/WebSocket effect dependencies must not include per-frame values (`currentTime`,
    `isPlaying`); use refs.
- No emojis in UI text.
- A component goes into `@crate/ui` only when both admin and Listen use it.
- V3 uses one visual identity across Listen and Admin: the same tokens, primitives, recipes and
  interaction rules. Only domain components/workflows differ. Do not add app-specific foundation
  variants; converge legacy duplicates through the planned migrations.
- V3 visual source of truth is Diego's approved persistent mockup at localhost:5186, including
  his subsequently confirmed adjustments. Shared components and Storybook must reproduce it.
  Flag doubts, visual deviations or mobile sizing conflicts and resolve them with Diego before
  changing that criterion. Keep the historical app/web@258bbaee pin; do not silently replace it.
- Keep `app/ui` and `app/listen` as separate apps. Their conventions differ: admin uses `sonner`
  and Solar through `@crate/ui/icons`; Listen uses `notify` from `@crate/ui/lib/notify` and the same icon catalogue. Existing registered Admin Lucide sites migrate by reviewed scope; all new glyph work uses Solar.
- Charts: Statistical charts (bar, line, pie, scatter, heatmap, radar) use Nivo with the app's
  token-resolved theme. Instruments (EQ curve, genre wheel, readouts, rails, lanes, gauges, maps,
  mood map, heatmap band, ticket, crossfade strip, orbit, topology) are hand-built SVG, HTML/CSS,
  Canvas 2D or WebGL2, following `docs/plans/2026-10-14-crate-v3-design-system.md` §3.5. No new
  chart libraries; recharts stays out.

## Testing policy

"If you touch it, you test it."

- During development, run only tests scoped to changed behavior and affected consumers.
- Run the full validation once at the end of development or the phase, after implementation
  is stable. Do not repeat full suites during iteration (Diego, 2026-10-16).

- Every refactor, feature or bugfix includes tests covering the changed behaviour.
- Python: at least one `pytest` case per public function changed. Go: table-driven tests.
  TypeScript/React: Vitest + Testing Library.
- Run the relevant suite and confirm it is green before calling a task done.
- If something is genuinely untestable, leave a `TEST_GAP:` comment explaining why.

Backend tests run from `app/` with the repo virtualenv; PostgreSQL-backed tests use the
`pg_db` fixture, which falls back to Testcontainers when no test database is configured:

```bash
cd app && ../.venv/bin/python -m pytest tests/<file>.py -q
docker compose -f docker-compose.dev.yaml exec worker pytest tests/<file>.py -q   # inside the dev stack
make dev-test            # backend, readplane, Rust and frontend checks
```

## Dev environment

```bash
npm install                                  # workspaces: shared/ui, shared/cast, ui, listen, listen-desktop, cast-receiver
make dev                                     # Docker backend + frontend dev servers
npm run --workspace=app/ui dev               # admin, :5173
npm run --workspace=app/listen dev           # Listen, :5174 (API_URL overrides the proxied API)
npm run --workspace=app/shared/ui build      # @crate/ui dist
```

- `app/web` and `app/docs` are not npm workspaces: use `npm ci --prefix app/<name>`.
- Pre-commit hooks (`pre-commit install`) run Ruff, Prettier and ESLint.
- Local test library: `test-music/` (not committed). Dev seed login `admin@cratemusic.app` /
  `admin` works only against the local stack; it is not valid in production.

## Release and deploy

1. Merge to `main`. "Build & Push Docker Images" publishes immutable images and a release
   manifest for the merge SHA.
2. Tag releases on the merge commit with an annotated tag (`vX.Y.Z`). Tag workflows build the
   Desktop, Android and iOS artifacts and create the GitHub release. macOS desktop builds are
   ad-hoc signed; there are no Apple signing secrets.
3. Deploy that SHA:

   ```bash
   make deploy-preflight VERSION=<full-main-sha>
   make deploy VERSION=<full-main-sha>      # image-first, health checks, automatic rollback
   ```

Never `rsync --delete` the project root: the server keeps `media/` and `data/` that do not
exist locally.

## Server

- SSH: `crate@95.216.3.27`, path `/home/crate/crate`
- Domains: `listen.lespedants.org` (Listen), `admin.lespedants.org` (admin),
  `api.lespedants.org` (API; `/rest` is the Open Subsonic layer), `cratemusic.app` (site)

## Skills and references

- Shared visual components have a mandatory live entry in `tools/crate-ui-showcase/`.
  Every addition or change updates its registry entry and relevant contract/story in the same
  change. Complete legacy pending coverage before changing that component; do not refresh
  pending hashes alone. Run `npm run design-system:showcase:check`. See its README and scoped AGENTS.

- Engineering-blog figures: `.agents/skills/crate-blog-figures/SKILL.md` (shared figure kit,
  contract and recipe; spec in `docs/technical/engineering-blog.md`).
- Long-form technical docs: `docs/technical/` (rendered by `app/docs`).
- Backend patterns: `.claude/skills/python-backend.md`.
- Frontend: `.agents/skills/react-best-practices/AGENTS.md`,
  `.agents/skills/composition-patterns/AGENTS.md`,
  `.agents/skills/react-view-transitions/AGENTS.md`,
  `.agents/skills/web-design-guidelines/`.

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

When the user types `/graphify`, use the installed graphify skill or instructions before doing anything else.

Rules:

- When graphify-out/graph.json exists, run `graphify query "<question>"` before your first grep, search or source-file read for a codebase question, and put this rule in every subagent prompt that explores code. Read raw files only for lines the graph or an earlier read already located. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- Dirty graphify-out/ files are expected after hooks or incremental updates; dirty graph files are not a reason to skip graphify. Only skip graphify if the task is about stale or incorrect graph output, or the user explicitly says not to use it.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- Do not run `graphify update .` after every edit: it reclusters the whole graph (~90 s). The git hooks (`graphify hook install`) rebuild it in the background after each commit, checkout, merge and rebase.
- A committed graphify-out/graph.json is rewritten whole on every build, so a large diff to it in a pull request is expected. Do not flag it as churn or suggest skipping the graph rebuild or its hooks.
