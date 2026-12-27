---
title: Observability
summary: What Crate observes about itself, where each reading appears (System Health, the Stack map, Product, Grafana, alerts and MCP), how readings are collected and what they never contain.
section: operations
audience: [operator, developer]
status: canonical
order: 121
verified: 2026-11-17
sources:
  [
    app/crate/metrics.py,
    app/crate/observability/metric_catalog_data.py,
    app/crate/observability/live_activity.py,
    app/crate/observability/prometheus_adapter.py,
    app/crate/observability/prometheus.py,
    app/crate/observability/playback_qoe.py,
    app/crate/observability/recommendations.py,
    app/crate/observability/summary.py,
    app/crate/api/admin_metrics.py,
    app/crate/api/playback_telemetry.py,
    app/crate/recommendation_policy.py,
    app/crate/stack_inventory.py,
    app/listen/src/lib/playback-qoe-store.ts,
    app/ui/src/components/admin/StackMap.tsx,
    app/ui/src/components/admin/stack-map-topology.ts,
    app/ui/src/components/system-health/PlaybackHealth.tsx,
    app/crate/error_inbox/priority.py,
    app/crate/error_inbox/digest.py,
    app/crate/error_inbox/sentry_client.py,
    app/crate/error_inbox/autofix.py,
    app/crate/error_inbox/github_client.py,
    app/crate/error_inbox/factory_client.py,
    app/crate/worker_handlers/error_inbox.py,
    app/crate/error_inbox/evaluation.py,
    tools/error-inbox-eval/run_eval.py,
    app/ui/src/pages/Errors.tsx,
    app/ui/src/pages/ErrorDetail.tsx,
    app/ui/src/components/errors/ConnectionPanel.tsx,
    app/ui/src/components/errors/FixSettingsForm.tsx,
    app/ui/src/components/errors/LaunchFix.tsx,
    .github/workflows/error-autofix.yml,
    app/ui/src/components/system-health/ErrorsTile.tsx,
    deploy/observability/recording-rules.yml,
    deploy/observability/compose.app-metrics.yaml,
    deploy/operator/prometheus.py,
    deploy/operator/config.operator.example.json,
  ]
---

# Observability

Crate records how it behaves while it runs and shows those readings in Admin. With
the optional monitoring stack it also exports them to Prometheus, where Grafana
draws them next to the host, the containers and the databases, and where Crate
Operator can alert on them. This page explains what is observed and where you see
it. [Monitoring](monitoring.md) covers deploying the monitoring stack, and the
[metrics reference](metrics-reference.md) lists every metric.

## Where to look

| Question                                                   | Where                      | Needs monitoring  |
| ---------------------------------------------------------- | -------------------------- | ----------------- |
| Are API routes fast? Are streams and workers keeping up?   | Admin, System Health       | No                |
| Is playback starting and staying smooth for listeners?     | Admin, System Health       | No                |
| What runs where, and what is it doing right now?           | Admin, Stack               | Partly            |
| Which errors happened, and which matter most?              | Admin, Errors              | No (needs Sentry) |
| How many people listen, and how does the library grow?     | Admin, Product             | No                |
| What did the host, a container or a database do last week? | Grafana                    | Yes               |
| How did the application behave over the last 90 days?      | Grafana                    | Yes               |
| Should someone be woken up?                                | Crate Operator in Telegram | Yes               |
| What does an agent see?                                    | Crate MCP                  | No                |

## How readings are collected

The API, the workers, the projector and the media worker record each observation
with a metric name from a fixed catalogue. Every label accepts a known set of
values; anything else is stored as `other`, so a reading can never carry a free
string such as a file path or a track title. Observations are aggregated per
minute in Redis and written to PostgreSQL, where they are kept for eight days.
When Redis restarts, evicts data or loses a buffer, the gap is recorded next to
the data.

Admin reads that history. Each figure says whether it is available, partial
(collection recorded a gap inside the window), stale (the collector has not
checked in for more than ten minutes), empty (the source reported and nothing
happened) or unavailable (the source did not report). A missing value is shown as
missing, never as zero: System Health leaves a gap in the chart.

With monitoring enabled, every application container also exposes its readings on
an internal port, `9200`, that is never published on the host. Prometheus scrapes
them over the `app-metrics` network, which only Prometheus and those services join.

## System Health

System Health is the application's own view: API latency, volume, errors and slow
requests per route; streaming responses and transcodes; Home compute time; queue
depth, wait and task duration; resource governor deferrals; storage use. It reads
the PostgreSQL history for windows from 15 minutes to 7 days and needs no
monitoring stack.

### Playback health

Listen reports playback quality to `POST /api/playback/qoe`:

- **Intents:** one per play request.
- **Results:** started, cancelled (for example, the browser refused autoplay) or
  failed, with a cause: network, decode, unavailable, timeout or other.
- **Active time:** how long playback actually ran.
- **Startup, stalls and recoveries:** time to first audio, buffering and retries.

System Health turns the last 15 minutes into start success, the share of
playback time spent stalled, mean startup time and failed starts. Below 20 play attempts it hides
the ratios and says the sample is too small. It names caveats instead of hiding
them: older clients that only send the earlier format, events lost on the device,
events accepted while Redis could not deduplicate them, and rate-limited events.

Telemetry has its own safeguards. Listen keeps at most 96 events in memory for up
to 10 minutes, sends them in batches of 12 and paces itself with a token bucket.
A failed send is retried with the same event IDs, and the server drops an event
it already accepted in the last 24 hours. The server allows 120 events a minute
per client session and 600 per user, so two devices of one listener do not
throttle each other. Logging out or switching server clears the buffer, and
nothing is written to disk.

### Recommendation signals

Radio and Music Paths record what they produced without changing what they
choose:

- **Radio batches:** whether a batch was generated, replayed or recovered, how
  full it was, how long it took, how many tracks had similarity vectors and which
  relaxation step supplied each track.
- **Music Paths plans:** complete, partial, empty or unresolved, with fill,
  planning time and warning codes.
- **Queue continuation:** when the queue runs out during radio or Infinite,
  Listen reports whether more tracks arrived, the source was exhausted or the
  listener stopped, and how long they waited.
- **Early skips:** an hourly task measures how often radio and path tracks are
  skipped in their first 30 seconds over the last 24 hours, per surface and rules
  revision. No reading is published when there were no plays.

These metrics stay in the PostgreSQL history; they are not exported to
Prometheus.

## The Stack map

Admin's Stack page draws the server as a map: the host, the application
deployment and the monitoring deployment, with every container in its tier and
the connections between them. The inventory comes from Docker through the API's
read-only socket access, and the host takes its name from the Docker daemon
unless `CRATE_HOST_NAME` is set. A container Crate has no description for still
appears, under its Compose service name and image.

While the page is open, the projector samples live readings off the request
path and streams them to the map:

- **Requests per minute** per client: Listen on web, Android, iOS and desktop,
  Admin and Subsonic.
- **Tasks per queue** and projected domain events.
- **Devices listening now.**
- **CPU and memory** per service and for the host, read from Prometheus every 30
  seconds. These need the monitoring stack and the projector's Prometheus overlay.
- **Requests through Edge** per application router, from Traefik's metrics
  entrypoint.

The readings carry counts only, never identities, and the sampler stops when
nobody has the page open. A service without a reading shows nothing rather than
zero. The map has a 2D view and an optional 3D view that draws each deployment as
a dome; 3D needs WebGL2 and at least 880 pixels of width, falls back to 2D
otherwise, and drops camera moves and particles when reduced motion is on.

## Product KPIs

Admin's Product page shows daily figures for the whole instance: accounts and
listeners, plays and listening time, library growth, acquisition outcomes,
engagement, federation and streaming. A maintenance task computes them every hour
into a daily table; the page never scans raw history. Breakdown segments backed by
fewer than three listeners are hidden. [Product KPIs](product-kpis.md) defines
every figure.

## Errors

### What Sentry does in Crate

Every runtime reports its errors to Sentry, one project per runtime, so a failure
stays attributable to the process that raised it:

| Runtime                         | Sentry project        | Configuration                                                |
| ------------------------------- | --------------------- | ------------------------------------------------------------ |
| FastAPI                         | `crate-api`           | `SENTRY_API_DSN` in `.env`                                   |
| Python workers and projector    | `crate-workers`       | `SENTRY_WORKERS_DSN` plus a per-process `SENTRY_SERVICE` tag |
| Go readplane                    | `crate-readplane`     | `SENTRY_READPLANE_DSN` in `.env`                             |
| Rust media worker               | `crate-media-worker`  | `SENTRY_MEDIA_WORKER_DSN` in `.env`                          |
| Admin                           | `crate-admin`         | `SENTRY_ADMIN_DSN` GitHub Actions Variable                   |
| Listen web, Capacitor and Tauri | `crate-listen`        | `SENTRY_LISTEN_DSN` GitHub Actions Variable                  |
| Cast receiver                   | `crate-cast-receiver` | `SENTRY_CAST_RECEIVER_DSN` GitHub Actions Variable           |
| Documentation site              | `crate-docs`          | `SENTRY_DOCS_DSN` GitHub Actions Variable                    |

- The SDKs keep default PII collection off and redact credentials, cookies, query
  strings and user contact fields before an event leaves the process.
- Handled API 5xx responses, terminal task failures, projector failures and
  media-worker job failures are captured explicitly, because they do not
  necessarily raise an uncaught exception.
- Every deployable build reports the Git SHA as `SENTRY_RELEASE`. Trusted CI
  builds upload source maps and native symbols with the `SENTRY_AUTH_TOKEN`
  Actions secret; that token never reaches a runtime image.
- Local frontend builds send nothing unless `VITE_SENTRY_DSN` is exported.

[Development setup](00b-development-setup.md#sentry-observability) covers the DSNs
and the build-time upload in detail.

### The inbox

Admin's **Errors** page (`/errors`, in the System section between Logs and Stack)
shows Sentry issues without opening Sentry. It reads only PostgreSQL: no Admin
request calls Sentry, so a slow or unavailable Sentry never slows the page down.

- **Order.** Each issue gets a deterministic Crate score from its level, its
  state (new, regressed, escalating), the service, users and events in the last
  24 hours and Sentry's own priority. Issues scoring 70 or more form the
  **critical lane**, listed first. The score never depends on a model being
  configured.
- **Duplicates.** Issues with the same exception type and innermost application
  frame share a group key and collapse into one row with their combined counts;
  the row expands to the individual issues.
- **Filters.** Lane (all, critical or **pending review**: issues whose fix pull
  request is open), status, service, classification and release, kept in the page
  address so a filtered view can be shared. Issues with an open fix pull request
  carry a _Pending review_ badge, and the header counts them.
- **Detail.** Each issue shows its counts, first and last seen, releases, the
  exception chain, the application frames with the source lines Sentry stored for
  the failing release (innermost first, the failing line marked), allowlisted
  tags and recent breadcrumbs.
- **Actions.** _Resolve in next release_, _Ignore until escalating_ and _Reopen_
  change the issue in Sentry first and then in Crate. Each runs as a worker task;
  the buttons wait until it finishes. _Open in Sentry_ links to the issue.
  _Investigate_ asks the AI model for a cause and a next step
  ([AI triage and investigation](#ai-triage-and-investigation)). _Launch fix_ asks
  a fixer to try a fix; the **Fix** panel then follows its pull request, with
  _Open PR_, _Approve & merge_ and _Discard_
  ([Reviewing a fix](#reviewing-a-fix)).
- **Triage and investigation.** The detail shows the AI triage and investigation of
  the latest event: classification, severity, confidence, summary, hypothesis,
  next step, the suspected frames (also marked in the stack trace) and the model
  and time. They are opinions; nothing in them changes the issue.
- **System Health** shows a tile with open, critical, new and regressed issues in
  the last 24 hours and the top three of the critical lane. It comes in the
  existing dashboard response; when the summary cannot be built the tile says it
  is unavailable rather than showing zeros.

The page says plainly when error tracking is not configured, when the first sync
has not run yet, when Sentry rejected the token and when Sentry could not be
reached. In the last case it keeps showing the issues of the last good sync.

### The sync

A worker task, `sync_error_issues`, reads Sentry every 5 minutes. The scheduler
creates it only when error tracking is configured, so an installation without
Sentry runs nothing.

- It lists unresolved issues of the **error** category only, 100 per page and at
  most 5 pages per pass. A truncated pass is recorded and the page says so.
- It downloads the latest event of at most 25 issues per pass, highest score
  first, and keeps a sanitized **digest** of it, never the raw event. The event's
  release becomes the issue's **last release**.
- Sentry's issues listing carries no releases, so the **first release** comes from
  the issue detail (Retrieve an Issue), which also refreshes the last release. It
  is read once per open issue whose latest event has a release: at most 25 per
  pass, highest score first, so issues without a first release fill in over the
  next passes. An issue whose detail has no first release is not read again while
  it stays listed. A listing never clears a release Crate already has.
- Issues still open in Crate that no longer appear in the listing are checked one
  by one, so issues resolved or ignored in Sentry close in Crate too. These checks
  and the release lookups share 50 issue reads per pass; the lookups go first.
- Resolved and ignored issues are forgotten 30 days after they close.
- The result of each pass (status, error code, counts, truncation) is stored in
  the runtime state the page and the tile read.

The digest is what the issue detail shows. It keeps up to 3 chained exceptions,
the last 20 application frames with the source lines Sentry already sends (no
local variables), the tags `service`, `environment`, `release`, `runtime`,
`transaction`, `route`, `task_type`, `browser.name`, `os.name` and
`device.family`, and the last 10 breadcrumbs with their message cut to 160
characters. Paths under `/music/` become `/music/<path>`, query strings are
removed, and e-mail and IP addresses are stripped. It stays under 24 KB:
breadcrumbs go first, then source lines.

### Permissions

| Capability           | Grants                                                                                        |
| -------------------- | --------------------------------------------------------------------------------------------- |
| `ops.errors.view`    | The Errors page, the issue detail and the Errors entry in navigation                          |
| `ops.errors.manage`  | Resolve, Ignore, Reopen, Investigate, Triage backlog, Launch fix, Approve & merge and Discard |
| `ops.runtime.manage` | The connection drawer: Sentry, AI triage and Launch fix settings                              |

System Health stays open to `ops.health.view`; its tile links to the inbox only
for people who can open it.

### Connecting Sentry

The **Sentry connection** button in the Errors page header opens a side drawer
(only for `ops.runtime.manage`) with the connection status and a form that asks
for:

- **Base URL**: `https://sentry.io` by default; `us.sentry.io`, `de.sentry.io` or a
  self-hosted HTTPS address also work. With a regional host the token scope check
  still goes to `sentry.io`, the only cloud host that serves the API root.
- **Organization**: the organization slug.
- **Projects** and **environments**: comma-separated; empty means every project
  the token can see and every environment.
- **Token**: the token of a Sentry internal integration (Settings > Developer
  Settings > Custom Integrations; create it under **Tokens**, not the client
  secret) with Organization, Project and Issue & Event read access, which gives
  `org:read`, `project:read` and `event:read`. Issue & Event write access
  (`event:write`) lets Crate resolve and ignore; without it the inbox works
  read-only and hides the status actions. The token is stored encrypted, is never
  shown again and is only replaced when a new one is typed.

_Test connection_ enqueues a worker task that checks the token's scopes and
records whether Crate can read and write; the panel shows the result and when it
was checked.

### AI triage and investigation

Two governed AI actions read the sanitized digest, never the raw event, the title,
the culprit or the Sentry link: `ops.error.triage` classifies an issue (bug,
infrastructure, external dependency, client environment or noise), rates its
severity and may name a duplicate among similar issues; `ops.error.investigate`
also proposes a cause and one concrete next step. Each needs a model bound in AI
models; without one the buttons say so and the inbox works as before.
[AI actions](ai-agents.md#error-inbox-actions) covers what leaves the server and
how the output is validated. Results go to `error_issue_triage`, one per issue,
kind and digest. A triage with severity `critical` and confidence of at least 0.6
puts the issue in the critical lane.

Triage is queued three ways, always as `triage_error_issue` tasks on the `ai`
lane, never inside an Admin request:

- **Automatically**, at the end of each sync, when the connection drawer's **AI
  triage** switch is on. It is off by default and should stay off until the
  triage quality has been checked against the reference set. A pass queues the
  open issues whose latest event has no triage and that are new, regressed or
  escalating, or whose event changed since an earlier triage or automatic attempt;
  highest Crate score first.
  - **Daily limit** (`triage.daily_max`, 30 by default, 0 to 500): at most that
    many issues queued in 24 hours. The sync records what it queued in its state
    (`triage`: `queued`, `queued_24h`, `cap_reached`, `unavailable` when the action
    has no usable model, `off`).
  - Each digest is queued once (`error_issues.auto_triage_hash`, migration 146),
    and an issue at most once a day, so a failed triage or an event that keeps
    changing never loops. A failure is retried only by a person.
- **Triage backlog**, a button on the Errors page that names how many issues it
  will queue: every open issue whose latest event has no triage, highest score
  first, at most 100 per press. It answers at once with the number queued; results
  appear in the list as each task finishes.
- **Investigate**, in the issue detail: one `investigate_error_issue` task for the
  latest event. It reads how the issue's events spread over releases and over the
  allowlisted tags from Sentry (documented Retrieve Tag Details calls, at most
  20 s), then calls the model. The button waits for the task and shows the result
  or the reason it failed. An event already investigated is not investigated
  again; a new event can be.

A person's press after a failure is a new attempt; automatic triage never resends
a digest. When the bound profile's input limit is too small for the digest, the
task fails before anything is sent and says how many input tokens the call needed
and what the profile allows. The digest is never trimmed to fit. When the model's
answer is cut off at the profile's output limit (reasoning models spend part of it
thinking), the task fails with `AI_OUTPUT_LIMIT`, names that limit and saves
nothing.

#### Evaluating the triage before turning it on

The **AI triage** switch stays off until the triage has been measured against the
79 issues labelled by hand when the Sentry backlog was first triaged
(`docs/technical/evidence/observability/sentry-triage-2026-11.md`). The
maintainer runs `tools/error-inbox-eval/run_eval.py` with the model bound to
**Triage error issue**:

1. `plan`, a dry run: which reference issues still have a stored digest in the
   inbox, which ones the task will read from Sentry because the inbox no longer
   holds them, how many calls the evaluation makes and their token bound. Issues
   whose latest event was never downloaded are listed as skipped.
2. `run --execute`, after typing the number of calls: one `evaluate_error_triage`
   task on the `ai_bulk` lane first reads the issues the inbox does not hold from
   Sentry and builds their digests in memory, then triages each issue exactly as
   the inbox would, with duplicate candidates from both, but saves nothing, so the
   Errors page does not change. Issues Sentry deleted or whose events expired are
   reported as skipped.
3. The report, `docs/technical/evidence/observability/error-triage-eval-<date>.md`,
   gives per model
   the agreement on classification and severity, the critical and high-severity
   issues taken for noise, the confident critical answers on issues that are not
   critical (each would raise the critical lane and the alert below), duplicate
   agreement, invalid outputs, answers cut off at the output limit and tokens.

With at least 80% agreement on classification and no critical issue taken for
noise, the maintainer chooses the model and decides whether to turn automatic
triage on (gate EG2). [AI agents](ai-agents.md#error-inbox-actions) describes what
the evaluation sends and how it stays inside the AI lanes.

### Launch fix

_Launch fix_ hands one issue to a fixer through the executor `fix.executor`
names. The default is `github_actions`, the autofix workflow of the Crate
repository, `.github/workflows/error-autofix.yml`: an agent there tries to
reproduce the error with a failing test, fixes it and opens a **draft** pull
request with `Fixes <SHORT-ID>`. The other is `factory`, the Crate Software
Factory, reached over the tailnet, which does the same behind two human gates of
its own; [Error fix executors](error-fix-executors.md) is the contract every fixer
follows and describes the factory's.
Crate merges only when a person approves ([Reviewing a fix](#reviewing-a-fix)), and
neither a model nor the triage can launch a fix: only a person can.

1. Someone with `ops.errors.manage` presses **Launch fix** in the issue detail. A
   confirmation warns that the repository is public: the short id and the optional
   note (at most 500 characters) will be visible to anyone in the workflow run.
2. The API checks that Launch fix is configured, that the workflow accepts the
   short id (`^CRATE-[A-Z0-9-]+-[0-9A-Z]+$`, at most 64 characters) and that no
   fix was launched for the issue in the last 24 hours. It then queues
   `dispatch_error_fix` (fast queue, 30 s, no retries) and answers `202`. It never
   calls GitHub itself.
3. The task claims the issue (`fix_requested_at`, `fix_requested_by`) and opens a
   **fix run**, so a second launch within 24 hours, or while a run is open, is
   refused even if two tasks race (`ERROR_FIX_IN_PROGRESS`). It sends one
   `workflow_dispatch` with only two inputs, `sentry_issue` and `note`, and writes
   an `error_issue.fix.dispatch` entry to the audit log with ids and settings,
   never the note or event text. If GitHub refuses, the claim is released, the run
   fails with GitHub's code and the task fails with a typed code (`GITHUB_AUTH`,
   `GITHUB_FORBIDDEN`, `GITHUB_NOT_FOUND`, `GITHUB_VALIDATION`, ...).
4. The detail shows the **Fix** panel with the run and, once it exists, its pull
   request. Viewers without `ops.errors.manage` see the state and the links, not
   the buttons.

The workflow reads the event from Sentry with its own read-only secret; Crate's
Sentry token and the issue digest never reach GitHub. The workflow does nothing
unless the repository variable `AUTOFIX_ENABLED` is `true`, so a dispatch before
then starts a run that ends at once.

With the factory, step 3 sends the short id, the note and the sanitized bug
payload to the factory's bug API instead (typed failures `FACTORY_AUTH`,
`FACTORY_CONFLICT`, `FACTORY_VALIDATION`, ...), and the factory opens its pull
request only after a person accepts the bug's spec and grants its publication.

The **Launch fix** section of the connection drawer (`ops.runtime.manage`) holds
the settings:

- **Fixer**: the GitHub Actions workflow or the Crate Software Factory.
- **Repository** (`owner/name`), **workflow** (the file name, for the workflow
  only) and **branch** the run starts from: `thecrateapp/crate`,
  `error-autofix.yml` and `main`.
- **GitHub token**: a fine-grained personal access token limited to that
  repository with Actions read and write to launch fixes, plus the read and write
  permissions that tracking and review need
  ([operations](operations.md#launch-fix-token)). Classic tokens (`ghp_`) are
  refused because they cannot be limited that way. It is stored encrypted like the
  Sentry token, never shown again and only replaced when a new one is typed.
- For the factory, its **URL** (the bugs listener on the tailnet), the login of
  its **GitHub App** (`<app>[bot]`), which opens its pull requests, and its
  **token**, write-only like the others.
- **Turn off** removes the settings and deletes the stored tokens. The button
  disappears from every issue.

The button only appears when the settings and the tokens they need are stored.

### Reviewing a fix

`track_error_fixes` follows every open fix run on GitHub every 5 minutes, and only
while Launch fix is configured and a run needs it. It finds the workflow run and
then the pull request (branch `autofix/<short id>-<run id>`, label `autofix`,
`Fixes <SHORT-ID>`), and records its state, whether it is a draft, whether GitHub
can merge it and the combined state of its checks. A run without a pull request
expires after 6 hours with the workflow and after 48 hours with the factory, whose
people may take that long; a run that finished without one failed.

The **Fix** panel of the issue detail shows that state and, for `ops.errors.manage`:

- **Open PR**: the pull request on GitHub.
- **Approve & merge**: only for a pull request opened by the fixer's GitHub App with
  the `autofix` label, on its fix branch, mergeable, and with green checks when it
  is ready for review. It asks for confirmation and runs as a worker task. A draft is
  marked ready for review first, so CI runs on it; Crate then merges the approved
  commit once those checks pass. New commits, a failed check or 3 hours without
  green checks cancel the approval. GitHub's branch protection always applies.
- **Discard**: closes the pull request and deletes its branch, or stops the run when
  there is no pull request yet.

Merged and closed pull requests end the run and Crate deletes the fix branch. Every
approval, merge and discard is in the audit log with the person who asked. The
inbox's **Pending review** lane lists the issues whose fix waits for a person.
[Error fix executors](error-fix-executors.md) has the full state machine and the
rules.

### From fix to release

A fix closes the loop in Sentry without anyone resolving the issue by hand:

1. The pull request that fixes an issue carries `Fixes <SHORT-ID>` in a commit
   message. The autofix workflow writes it; add it yourself to manual fixes.
2. When that commit lands on `main`, Sentry's GitHub integration resolves the issue.
3. Every image build on `main` associates its commits with the Sentry releases of
   the images it built (`crate-<sha>`, or `cast-receiver-<sha>`, in the projects of
   those images; [operations](operations.md#commits-and-deploys)). Sentry then knows
   which release contains the fix.
4. `make deploy` records a deploy to `production` for every release the deployed
   manifest runs, so Sentry knows when each one went live.
5. If the error comes back in a release that already contains the fix, Sentry
   marks the issue as regressed, and the next sync shows it in the inbox as a
   regression.

## Prometheus and Grafana

The monitoring stack, `crate-observability`, runs Prometheus, Grafana and
exporters for the host, containers, PostgreSQL and Redis. With application
metrics enabled it also scrapes 90 application metric families and evaluates 43
recording rules: request, stream, playback, worker, backup, telemetry and
[Crate Brain](crate-brain.md) rates, percentiles and gauges, each with the sample it
came from. No rule turns missing data into zero.

Grafana provisions seven dashboards in the **Crate infrastructure** folder: host and
containers, PostgreSQL and Redis, and for the application an overview, playback,
workers and projector (with the backups' age, size and run duration, see
[Managed backups](admin-backups.md#metrics)), Crate Brain (the catalog service, once
it is running and scraped), and telemetry health, which shows
whether collection itself is working. Grafana only listens on the server's loopback;
`make observability-grafana` opens an SSH tunnel and the browser.

On a home installation the `crate` installer offers the stack as an optional,
unchecked step on Linux, and `crate observability enable|disable|status` turns it
on and off later; [Monitoring](monitoring.md#home-installations) lists the steps.

## Alerts

Crate Operator's supervisor sends alerts to Telegram. Besides the checks it runs
through the Crate MCP, it can read a fixed list of Prometheus recording rules
directly, so an alert still fires when the API or PostgreSQL is down. Each read has
a 2 second timeout and a 64 KB limit, takes its freshness from the recorded
sample and needs a minimum sample before a ratio counts. An empty or stale answer
never opens or resolves an incident.

Rules cover monitoring health, queues and the projector, availability and
playback. They ship disabled. Monitoring first runs a shadow period of 7 to 14
days without alerts; after it, each rule is enabled on its own once its noise and
threshold have been reviewed.

Two availability alerts are not part of that shadow period: a `crate-app` scrape
target that is down, and one that is missing altogether (a service recreated
without the metrics overlay drops off the metrics network, so its target
disappears instead of reading 0). Prometheus evaluates them, and the Admin
overview lists the firing ones under Monitoring, linking to the Stack page. They
send nothing to Telegram.

`errors-critical` alerts when at least one open issue is in the Errors critical
lane, reading the counts `get_error_summary` serves (short ids, services and
scores, never event text). It also ships disabled and is enabled only after its
own shadow period, once the AI triage that can put issues in that lane has been
evaluated; [Crate Operator](crate-operator.md#critical-errors-errors-critical)
lists its thresholds and how to enable it.

## Agents

The Crate MCP serves observability read-only through `get_playback_quality`,
`get_product_kpis` and `get_stack_status`, and Crate Agent and Crate Operator use
the same tools. They read a summary stored by an opt-in maintenance task; a
summary older than 15 minutes reads as stale, and a missing section is
unavailable, never zero.

## What is never collected

- Playback telemetry carries no track, album or artist identifiers, no file paths
  and no credentials. The server rejects a payload that tries to send them.
- Labels are bounded, so free text never becomes part of a metric.
- Live Stack readings are counts. Devices listening now is a number, not a list
  of people.
- Product KPI segments with fewer than three listeners are hidden.
- A missing reading stays missing. Nothing on these surfaces fills a gap with
  zero.
