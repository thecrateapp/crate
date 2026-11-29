# Admin Dashboard: system overview

2026-11-28. Design approved section by section by Diego in conversation; this document is the
written spec for review before the implementation plan.

## Goal

Opening the admin Dashboard must answer, at a glance, **"is everything working, and if not,
what is wrong and where do I fix it?"**, with a secondary strip showing the pulse of usage.

Success criteria:

- One sentence states the overall verdict, its scope (how many subsystems were checked, how
  many have no signal) and when it was last checked.
- Every current, unsilenced problem appears with what is happening, what it affects, since
  when, and a link to the page where it is resolved.
- Every subsystem appears in a fixed map with a state word and one figure. A subsystem with no
  data shows "No signal", never "OK".
- A known problem can be silenced so the Dashboard does not stay amber permanently, and comes
  back if it gets worse.
- No signal is computed in the HTTP request or in the browser.

## Relation to the 2026-10-18 Dashboard analysis

`docs/plans/2026-10-18-crate-v3-dashboard-simplification-analysis.md` stays the baseline:
verdict sentence with scope, missing data as an explicit state, only current problems with a
next step, saturation is not a problem, no density. This design deliberately departs from it in
two points, confirmed by Diego on 2026-11-28:

1. It adds a **subsystem map**. To respect "no KPI mosaic", the map is a list of thin rows
   (dot, state word, name, one figure), not cards.
2. It adds a **usage pulse** (listeners, streams, plays, imports). It sits last, as one line,
   and never raises problems in v1.

## Findings that shape the design

- `crate.alerting.evaluate_health()` already computes threshold breaches (API max latency,
  5xx rate, queue depth, disk usage, RAM) with thresholds overridable through the
  `alert_threshold_*` settings. The worker stores it every 120 s as ops runtime state
  `health`. Only MCP reads it today.
- Backup alerts (`backup_alerts`), analysis status (`analysis_status`), federation health,
  eventing dead letters and outbox age, `active_users_5m` and `streams_3m` already exist and
  are cheap to read. None of them reaches the Dashboard.
- `live.systems.postgres` and `live.systems.watcher` are hard-coded `True` in `worker.py`.
  The current Dashboard renders them as service signals. They are not probes.
- Gaps (no signal exists): enrichment backlog, stuck or failed acquisitions (Tidal, Soulseek),
  failed-task count in the admin API, Postgres database size and server-side connections,
  direct liveness of the read plane and media worker (only via Docker health).

## States and verdict

Subsystem and problem states: `ok`, `warning`, `critical`, `no_signal`.

- The overall verdict is the worst severity among **unsilenced** problems. Subsystems in
  `no_signal` are reported in the scope ("11 checked, 1 without signal") and are never folded
  into "working".
- A subsystem's state is the worst severity among its unsilenced problems. With all of them
  silenced, it shows its real severity with a "silenced" qualifier.
- Problem identity is a stable key `subsystem:code[:object]`, for example
  `storage:disk:/music` or `backups:late:offsite`. Each problem carries `since` (first time
  seen), carried over between evaluations while the key stays present.

## Subsystem map and checks

| Subsystem | Critical | Warning | Source | Cadence |
|---|---|---|---|---|
| Services | `api`, `postgres`, `redis`, `worker` or `projector` container stopped in two consecutive evaluations | any other container stopped in two consecutive evaluations, or unhealthy | stack snapshot (Docker); `no_signal` when Docker is unreachable. A single sighting of a stopped container (a deploy recreating it) is not a problem. | 60 s |
| Workers and queues | `worker_live` not updated for more than 3 min | queue depth over the existing threshold (50); oldest pending task over 30 min; more than 10 failed tasks in the last hour | `worker_live`, `evaluate_health`, new failed-task and oldest-pending queries | 60 s |
| Events | event Redis disconnected | dead letters > 0; outbox oldest pending > 5 min; consumer lag higher in each of the last 5 evaluations | `eventing` section of the ops snapshot | 60 s |
| API | 5xx rate over the existing threshold (5 %) | max latency over the existing threshold (3 s) | `evaluate_health` | 60 s |
| Errors | critical issues open in the Error Inbox | new or regressed issues in 24 h still untriaged | Error Inbox summary | 60 s |
| Storage | any watched filesystem at the critical threshold (85 %) | warning threshold (75 %) or projected full in under 14 days | `evaluate_health`, `storage_health` | 60 s |
| Backups | open `danger` backup alert | open `warning` backup alert | persisted `backup_alerts` | 60 s |
| Playback | — | failed stream variants > 0; prepares stuck (`pending_stale`) | playback delivery aggregate | 5 min |
| Library and analysis | — | analysis failures; analysis backlog not moving (pending > 0, no progress for 1 h, daemon not active). The library health issue count is shown as the figure only | `analysis_status`, `health_counts` | 5 min |
| Federation | — | peers unhealthy; key health problems | federation health; subsystem hidden when no peers exist | 60 s |
| Acquisition | — | staged imports pending for more than 7 days | `imports_pending` and import queue age; Tidal and Soulseek are out of scope in v1 | 60 s |

Figure per subsystem (example values; exact copy is settled in the plan): Services `14/14`,
Workers `2 running · 14 waiting`, Events `0 dead letters`, API `max 420 ms`, Errors
`0 critical`, Storage `disk 62 %`, Backups `last copy 6 h ago`, Playback `98 % ready`,
Library `analysis 97 %`, Federation `3/3 healthy`, Acquisition `4 pending`.

An input older than three times its cadence makes the subsystem `no_signal` with the reason
"stale input". The last value is never presented as current.

### Usage pulse

Listeners now (`active_users_5m`), active streams (`streams_3m`), plays today against the
average for the same weekday over the previous four weeks, and imports in the last 24 h.
Informational only; computed every 5 min.

## Backend

### Modules

Respecting the rule that SQLAlchemy lives only in `crate/db/`:

- `app/crate/ops_overview/`: pure logic with no I/O.
  - `checks/<subsystem>.py`: `check(signals, now) -> SubsystemResult` per subsystem.
  - `evaluate.py`: runs the checks, carries `since` over from the previous overview, applies
    silences and computes the verdict. An exception in one check turns that subsystem into
    `no_signal` with reason "evaluation error" and is logged; the other checks still run.
  - `silences.py`: `apply_silences(overview, silences, now)`, also used by the API.
  - `collect.py`: builds the `Signals` input from ops runtime states and `crate.db.queries`.
- `app/crate/db/queries/ops_overview.py`: failed tasks in the last hour, oldest pending task,
  plays today and same-weekday average, imports in the last 24 h. Each uses an indexed range
  and runs only in the worker.
- `app/crate/db/repositories/ops_problem_silences.py` and an Alembic migration for:

```
ops_problem_silences
  problem_key        text primary key
  silenced_severity  text not null            -- warning | critical
  until              timestamptz null         -- null = until the problem changes
  created_by         integer references users
  created_at         timestamptz not null
```

### Silence rules

A silence stops applying when:

- `until` has passed (the row is deleted on the next evaluation);
- the problem's severity rises above `silenced_severity` (the row is kept; the problem shows
  again, marked "escalated after silence");
- `until` is null and the problem disappears (the row is deleted).

### Flow

1. The worker service loop runs `collect → evaluate` every 60 s; the 5-minute checks reuse
   their previous result between runs. The result is stored with
   `set_ops_runtime_state("system_overview", ...)`.
2. When the content hash (verdict, problems, figures) changes, the loop invalidates the
   `ops/dashboard` UI snapshot (same mechanism as `api/cache_events.py`), so the projector
   rebuilds it and `ops-stream` pushes it. Unchanged evaluations do not force a rebuild.
3. `build_ops_snapshot_payload` adds `overview`, read from that runtime state.
4. **Watching the watcher**: when building the snapshot (projector process), if the overview's
   `evaluated_at` is older than 3 minutes, a critical problem `workers:overview_stalled` is
   injected: "Health evaluation has not run for X (worker service loop)". This prevents a dead
   worker from freezing the Dashboard on green.

### Payload

```
overview: {
  evaluated_at, verdict: ok|warning|critical,
  scope: { checked, no_signal },
  subsystems: [{ id, label, state, silenced, figure, href, reason? }],
  problems:  [{ key, subsystem, severity, title, detail, href, since,
                silenced: { until, by } | null, escalated }],
  pulse: { listeners_now, streams_now, plays_today, plays_typical, imports_24h,
           evaluated_at }
}
```

`problems` is sorted by severity, then age. Silenced problems are included with `silenced`
set, so the UI can list them under "N silenced".

### API

- `POST /api/admin/ops/problems/{key}/silence` with
  `{ "duration": "24h" | "7d" | "until_change" }`.
- `DELETE /api/admin/ops/problems/{key}/silence`.
- Both require `ops.runtime.manage`. Reading stays on the existing ops-snapshot capabilities.
- The endpoint writes the row, re-applies silences to the last stored overview (no signal
  collection) and invalidates the snapshot, so the change is visible immediately. Unknown keys
  return 404.

### Hard-coded probes

`systems.postgres` and `systems.watcher` are removed from the worker or replaced by values that
are actually measured. Current readers to update in the same change: `agent_observability.py`,
`db/admin_tasks_surface.py`, `api/schemas/analytics.py`, `db/ops_runtime_views.py`,
`db/ops_snapshot_activity.py`, `app/ui/src/pages/Tasks.tsx`, `OpsSnapshotContext.tsx` and
`dashboard-model.ts`.

## Page

Order, top to bottom:

1. **Header**: title and verdict sentence with scope and last check ("Working · 11 subsystems
   checked · 40 s ago"; "2 problems · 1 critical"; "No recent data · last check 6 min ago").
   The Refresh and Maintenance header actions stay.
2. **Problems** (only when there are unsilenced or silenced problems): thin rows with severity
   dot and word, title, detail (what happens, what it affects), `since`, a link to the owning
   page and a "Silence" menu (24 hours, 7 days, until it clears), shown only with
   `ops.runtime.manage`. Up to 5 rows, then "and N more". A collapsed "N silenced" line lists
   silenced problems with "Unsilence". When nothing is wrong, the header carries the verdict
   and this block is absent.
3. **Subsystems**: thin rows in 2–3 columns on wide screens and one column on narrow ones.
   Each row links to its page, subject to that page's capability.
4. **Work in progress**: the current block, trimmed to 3 rows plus totals and "All tasks".
5. **Pulse**: one line of mono figures.

Rules:

- No icons; dots plus state words (V3 Admin rule). Colour accompanies the word, never replaces
  it. Tokens: `state-danger-*`, `state-warning-*`, `accent-action-hi` for OK and `text-muted`
  for no signal.
- Stale snapshot or stream error: the existing freshness logic stays; the header says "No
  recent data" and every dot is muted.
- Silence failures show a `sonner` error toast; no optimistic update.
- Removed: the fake PostgreSQL/watcher/Redis signal line and the "Needs attention" block
  (replaced by Problems). The Maintenance modal stays unchanged.
- Admin-only components live in `app/ui/src/components/admin/overview/`; nothing moves to
  `@crate/ui` because Listen does not use them.
- If Diego's V3 mockup (localhost:5186) has a Dashboard screen, it overrides the layout above.
  It was not reachable while this spec was written; check it before implementing the page.

## Testing

- **pytest, pure logic**: per-check tables (below, at and above each threshold; missing and
  stale input; an exception in a check), verdict and scope, `since` carry-over, and silence
  rules (expiry, escalation, until-change disappearing).
- **pytest with `pg_db`**: the new queries, the silences repository and migration, the silence
  endpoints (including 403 without `ops.runtime.manage` and 404 for unknown keys), `overview`
  in the ops snapshot, and the `workers:overview_stalled` injection.
- **Vitest and Testing Library**: the page model (verdict sentence, problem ordering, "and N
  more", no signal, stale), rendering of each state, the silence menu hidden without the
  capability, and absence of the old fake signals. `Dashboard.test.tsx` and the Tasks tests are
  updated for the removed probes.
- Full validation (`make dev-test`) once, at the end.

## Rollout

One pull request. The migration only adds a table. Until the worker writes the first overview,
the page shows every subsystem as "No signal" and does not break.

## Out of scope for v1

- Push or email notifications driven by the verdict (the payload is designed to allow it).
- Thresholds editable from the UI. The existing `alert_threshold_*` settings keep working; new
  thresholds are constants.
- Signals that do not exist today: Tidal and Soulseek state, enrichment backlog, Postgres size
  and connections, direct read plane and media worker liveness.
- History or charts of the verdict over time.
