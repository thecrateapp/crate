# Admin system overview Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the admin Dashboard into an at-a-glance system overview: verdict, current problems with silencing, a fixed subsystem map, work in progress and a usage pulse.

**Architecture:** A pure evaluator (`app/crate/ops_overview/`) runs in the worker service loop every 60 s. It reads signals that already exist, applies silences and stores the result as ops runtime state `system_overview`, emitting an `ops` domain event in the same transaction. The projector rebuilds the `ops/dashboard` snapshot, which now carries an `overview` section (with a stall check), and `ops-stream` pushes it to the rewritten Dashboard.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy 2 `text()`, Alembic, pytest; React 19, Vitest, Testing Library, Playwright (admin-e2e); HAProxy Docker proxy.

**Spec:** `docs/plans/2026-11-28-admin-system-overview-design.md`

## Global Constraints

- SQLAlchemy, scopes and `text()` only inside `app/crate/db/`; callers import concrete functions; never `from crate.db import ...`; never add exports to `crate/db/__init__.py`; `queries/` is read-only.
- No signal is computed in an HTTP request or in the browser; the API only reads the stored overview.
- States: `ok`, `warning`, `critical`, `no_signal`. `no_signal` never counts as OK.
- Silence durations: `24h`, `7d`, `until_change`. Silence endpoints require `ops.runtime.manage`.
- Admin UI copy is English, with no emojis and no icons in the new blocks (dots plus state words; colour accompanies the word). Tokens: `state-danger-*`, `state-warning-*`, `accent-action-hi` (OK), `text-muted` (no signal).
- New Admin components are Admin-only (`app/ui/src/components/admin/overview/`); nothing moves to `@crate/ui`, and the shared `StatusDot` is not changed.
- Tests: run only scoped tests per task; full `make dev-test` once, in the last task.
- Python from the worktree: `cd app && /home/diego/Code/Ninja/crate/.venv/bin/python -m pytest tests/<file>.py -q` (written `pytest tests/<file>.py -q` below). Frontend: run `npm install` once at the worktree root before the first frontend task.
- Commits: conventional (`feat(ops): ...`, `test(ui): ...`), one per task.

### Deviations from the spec (decided while planning)

1. **Services via a read-only Docker listener** (Diego, 2026-11-29, option 2): only `crate-api` reaches Docker today, so the proxy gets a second GET-only frontend on `:2376` and a `docker-ro` network joined only by `crate-worker`.
2. **The `ops` event is emitted on every evaluation**, not only on content change. Nothing else refreshes the ops snapshot periodically, so skipping unchanged evaluations would let a quiet, healthy system show "No recent data".
3. **The pulse uses the last 24 h** (`user_play_events.created_at`, BRIN-indexed) against the same 24 h window one to four weeks earlier, instead of "today", which would need per-user time zones and lagging rollups.
4. **Storage** takes severity from `evaluate_health` disk breaches (configurable thresholds) and the percentage and days-until-full from `collect_storage_health()`, because the stored health snapshot has no metrics.

## Review Focus

1. Containers behind a compose profile that is not enabled (`crate-agent`, `crate-backup-offsite`) are absent from Docker; they must not be reported as stopped. Test in Task 5.
2. Problem keys contain `:` and ids (`backups:copy_late:3f2a…`); the silence endpoints must accept them in the path. Test in Task 9.
3. A problem that disappears and comes back must restart its `since`, not inherit the old one. Test in Task 4.
4. A snapshot without `overview` (cached before deploy, or the worker never ran) must render the not-reported state without crashing. Test in Task 10.
5. `evaluate_health` with availability `partial` still carries real breaches; API and Storage must evaluate them, not fall to `no_signal`. Test in Task 5.

---

### Task 1: Read-only Docker listener for the worker

**Files:**

- Modify: `deploy/docker-proxy/haproxy.cfg`
- Modify: `docker-compose.yaml`, `docker-compose.home.yaml` (`crate-docker-proxy` networks; `crate-worker` networks, `DOCKER_HOST`, `depends_on`; top-level network `docker-ro` with `internal: true`)
- Test: `app/tests/test_docker_proxy_compose.py`

**Interfaces:**

- Produces: inside `crate-worker`, `DOCKER_HOST=tcp://crate-docker-proxy:2376`, which `crate.docker_ctl` already honours. The listener allows `GET /_ping`, `GET /info` and `GET /containers/json` (optionally `/v1.NN/`-prefixed, with query string) and denies everything else.

- [ ] **Step 1: Write the failing tests** in `test_docker_proxy_compose.py`:
  - `test_worker_reaches_docker_only_through_the_read_only_listener(name)`, parametrized over `COMPOSE_FILES`: `crate-worker` has `DOCKER_HOST == "tcp://crate-docker-proxy:2376"`, is on `docker-ro`, is **not** on `docker-api`, and mounts no Docker socket.
  - `test_read_only_listener_allows_only_inventory_reads(method, path, expected)` with `("GET","/containers/json?all=true",True)`, `("GET","/v1.47/info",True)`, `("GET","/_ping",True)`, `("GET","/containers/abc/logs",False)`, `("GET","/containers/abc/json",False)`, `("POST","/containers/crate-worker/restart",False)`, evaluated against the `docker_ro` frontend rules parsed from `haproxy.cfg` with the same helper the existing filter tests use.
  - Scope `test_filter_has_one_read_rule_and_one_action_rule` to the `docker_api` frontend.
- [ ] **Step 2:** Run `pytest tests/test_docker_proxy_compose.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** Add `frontend docker_ro` with `bind :2376`, a single `http-request allow if { method GET } { path -m reg ^/(v1\.[0-9]{1,3}/)?(_ping|info|containers/json)$ }`, then `http-request deny` and `default_backend docker`. In both compose files: the proxy joins `docker-ro`; `crate-worker` joins `docker-ro` and gets `DOCKER_HOST=tcp://crate-docker-proxy:2376` and `depends_on: crate-docker-proxy`.
- [ ] **Step 4:** Re-run the same command. Expected: PASS, including `test_resolved_compose_keeps_the_socket_with_traefik_and_the_proxy`.
- [ ] **Step 5: Commit** `feat(deploy): read-only Docker listener for the worker`.

### Task 2: Migration 172, silences repository and failed-task index

**Files:**

- Create: `app/crate/db/migrations/versions/172_ops_problem_silences.py`
- Create: `app/crate/db/repositories/ops_problem_silences.py`
- Modify: `app/tests/test_crate_schema_definition.py` (`get_heads() == ["172"]`)
- Test: `app/tests/test_ops_problem_silences.py`

**Interfaces:**

- Produces (all with `*, session=None`; `optional_scope` for writes, `read_scope` for reads):
  - `list_problem_silences() -> list[dict]` with keys `problem_key, silenced_severity, until (datetime | None), created_by (int | None), created_at`.
  - `upsert_problem_silence(problem_key: str, *, silenced_severity: str, until: datetime | None, created_by: int | None) -> None`.
  - `delete_problem_silences(problem_keys: Sequence[str]) -> int`, using `= ANY(:keys)`.

- [ ] **Step 1: Write the failing tests** (with the `pg_db` fixture):
  - Upsert then list returns one row with the given values.
  - A second upsert of the same key replaces `until` and the severity.
  - `delete_problem_silences(["a","b"])` returns the number of rows deleted.
  - A migration source test asserts `CREATE TABLE IF NOT EXISTS ops_problem_silences`, `CHECK (silenced_severity IN ('warning','critical'))` and `REFERENCES users(id) ON DELETE SET NULL`, and that `CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_tasks_failed_updated ON tasks (updated_at) WHERE status = 'failed'` runs inside `autocommit_block()`. The downgrade drops both.
- [ ] **Step 2:** Run `pytest tests/test_ops_problem_silences.py tests/test_crate_schema_definition.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the migration (`revision = "172"`, `down_revision = "171"`) with these columns: `problem_key TEXT PRIMARY KEY`, `silenced_severity TEXT NOT NULL`, `until TIMESTAMPTZ NULL`, `created_by INTEGER NULL`, `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`. Implement the repository, with `__all__`.
- [ ] **Step 4:** Re-run. Expected: PASS. Then run `pytest tests/test_db_access_boundaries.py tests/test_runtime_boundaries.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(db): ops problem silences table`.

### Task 3: Overview read queries

**Files:**

- Create: `app/crate/db/queries/ops_overview.py`
- Test: `app/tests/test_ops_overview_queries.py`

**Interfaces:**

- Produces (read-only, `_impl` pattern, `*, session=None`):
  - `count_failed_tasks_since(since: datetime) -> int`: `tasks.status = 'failed' AND updated_at >= :since`.
  - `count_play_events_between(start: datetime, end: datetime) -> int`: `user_play_events.created_at >= :start AND created_at < :end`.
  - `count_imported_since(since: datetime) -> int`: `import_queue_items.status = 'imported' AND updated_at >= :since`.
  - `oldest_pending_import_at() -> datetime | None`: `MIN(discovered_at)` where `status = 'pending'`.

- [ ] **Step 1: Write the failing tests** (with `pg_db`):
  - Two failed tasks (30 min and 2 h old) and one completed task give `count_failed_tasks_since(now - 1h) == 1`.
  - Play events at `now-1h`, `now-25h` and `now-7d-1h`: the last-24 h window counts 1 and `[now-8d, now-7d)` counts 1.
  - Imported and pending import rows give the expected count and the oldest `discovered_at`.
  - Empty tables return `0` or `None`.
- [ ] **Step 2:** Run `pytest tests/test_ops_overview_queries.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the four functions, with `__all__`.
- [ ] **Step 4:** Re-run. Expected: PASS.
- [ ] **Step 5: Commit** `feat(db): overview signal queries`.

### Task 4: Evaluator core: model, verdict, silences

**Files:**

- Create: `app/crate/ops_overview/__init__.py` (empty), `model.py`, `evaluate.py`, `silences.py`
- Test: `app/tests/test_ops_overview_evaluate.py`, `app/tests/test_ops_overview_silences.py`

**Interfaces:**

- Produces in `model.py` (frozen dataclasses):
  - `Problem(key: str, subsystem: str, severity: Literal["warning","critical"], title: str, detail: str, href: str)`
  - `SubsystemResult(id: str, label: str, href: str, figure: str | None, problems: tuple[Problem, ...] = (), no_signal_reason: str | None = None, hidden: bool = False)`
  - `Silence(problem_key: str, silenced_severity: str, until: datetime | None, created_by: int | None)`
  - `SEVERITY_RANK = {"ok": 0, "warning": 1, "critical": 2}`
  - `is_stale(updated_at: datetime | str | None, cadence_seconds: int, now: datetime) -> bool`: true when the value is missing or older than `3 * cadence_seconds`.
  - `safe_check(fn: Callable[[], SubsystemResult], *, id: str, label: str, href: str) -> SubsystemResult`: on an exception it logs and returns `no_signal_reason="evaluation error"`.
- Produces in `silences.py`: `apply_silences(problems: Sequence[Problem], silences: Sequence[Silence], now: datetime) -> tuple[list[dict], list[str]]`.
  - It returns the problem dicts, each carrying `silenced: {"until", "by"} | None` and `escalated: bool`, plus the keys to delete.
  - Keys to delete are expired silences, and silences with `until=None` whose problem is absent.
  - A silence whose `until` has passed never applies.
  - An escalated silence (problem rank above the silenced rank) does not apply and is kept.
- Produces in `evaluate.py`: `evaluate(results: Sequence[SubsystemResult], *, previous: Mapping[str, Any] | None, silences: Sequence[Silence], pulse: Mapping[str, Any] | None, now: datetime, history: Mapping[str, Any] | None = None) -> tuple[dict, list[str]]`.
  - The payload follows the spec's `overview` shape, plus `history`.
  - `since` is carried over from `previous["problems"]` by key; a key absent from `previous` gets `now`.
  - Problems are sorted by severity rank descending, then `since` ascending.
  - A subsystem's `state` is `"no_signal"` when `no_signal_reason` is set; otherwise its worst unsilenced severity, or `"ok"` when it has no unsilenced problems. `silenced` is true when it has problems and every one of them is silenced.
  - `verdict` is the worst unsilenced severity across all problems (`"ok"` if there are none).
  - `scope = {"checked": <visible subsystems not in no_signal>, "no_signal": <count>}`.
  - Hidden subsystems are left out of `subsystems`.

- [ ] **Step 1: Write the failing tests:**
  - Verdict takes the worst: one warning and one critical give `verdict == "critical"`. With everything silenced, `verdict == "ok"` and that subsystem has `state == "warning"` and `silenced is True`.
  - Scope counts: 2 OK and 1 `no_signal` give `{"checked": 2, "no_signal": 1}`.
  - A hidden subsystem is excluded.
  - Ordering: critical before warning, and older `since` first.
  - **Review Focus 3**, `test_since_restarts_when_a_problem_returns`: a key present in `previous` keeps its `since`; a key absent from `previous` gets `now`.
  - `safe_check` with a raising function gives `no_signal_reason == "evaluation error"`.
  - Silences:
    - `until` in the future applies.
    - `until` in the past does not apply and is returned for deletion.
    - A `warning` silence on a problem that is now `critical` gives `escalated is True` and `silenced is None`, and is not deleted.
    - `until_change` with the problem absent is deleted.
    - `until_change` with the problem present applies.
- [ ] **Step 2:** Run `pytest tests/test_ops_overview_evaluate.py tests/test_ops_overview_silences.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the three modules, with no I/O and no `crate.db` imports.
- [ ] **Step 4:** Re-run. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ops): overview evaluator core`.

### Task 5: Infrastructure checks (services, workers, events, API, storage)

**Files:**

- Create: `app/crate/ops_overview/signals.py`, and under `app/crate/ops_overview/checks/`: `__init__.py`, `services.py`, `workers.py`, `events.py`, `api.py`, `storage.py`
- Test: `app/tests/test_ops_overview_checks_infra.py`

**Interfaces:**

- Produces `signals.Signals`, a frozen dataclass whose fields are all optional and default to `None`: `health`, `worker_live`, `eventing`, `stack` (the payload of `get_cached_stack_surface`, or `None` when Docker fails), `storage` (from `collect_storage_health()`), `failed_tasks_1h: int | None`, `error_summary`, `backup_alerts`, `playback`, `analysis_status`, `issue_counts` (from `crate.db.health.get_issue_counts()`), `federation`, `key_health`, `imports_pending: int | None`, `oldest_pending_import_at: datetime | None`, and `events_lag_history: tuple[int, ...] = ()`.
- Each check is `check(signals: Signals, now: datetime) -> SubsystemResult`, with the ids, labels, hrefs and rules below. `{age}` is a compact duration ("3 min", "2 h", "4 d"). Rules are written as key → severity, then title / detail.

| id / label / href                         | Rules                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    | Figure                                    |
| ----------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------- |
| `services` / Services / `/stack`          | `stack is None` → no_signal, reason "Docker unreachable". The core set is `{"crate-api","crate-postgres","crate-redis","crate-redis-durable","crate-worker","crate-projector"}`. For each entry in `inventory.services`: `runtime_state != "running"` → `services:stopped:<service>`, critical if core and warning otherwise, title "{service} is not running", detail "Features that depend on it fail." (core) or "Its feature is unavailable." (others). `health == "unhealthy"` → `services:unhealthy:<service>` warning: "{service} reports unhealthy" / "Its Docker healthcheck is failing." Only services present in the inventory are evaluated. | `"{running}/{total} running"`             |
| `workers` / Workers and queues / `/tasks` | `worker_live` missing or its `updated_at` older than 180 s → `workers:heartbeat` critical: "Worker has not reported for {age}" / "Background work is not running." Health breach `"Worker queue depth"` → `workers:queue_depth` warning: "{value} tasks waiting" / "Above the threshold of {threshold}." `queue_breakdown.oldest_pending[pool].created_at` older than 30 min → `workers:oldest_pending:<pool>` warning: "Oldest {pool} task waiting for {age}" / "Tasks in this queue are not being picked up." `failed_tasks_1h > 10` → `workers:failed_1h` warning: "{n} tasks failed in the last hour" / "Check Tasks for the failing type."          | `"{running} running · {pending} waiting"` |
| `events` / Events / `/system`             | `eventing` missing → no_signal. `domain_events.redis_connected is False` → `events:redis` critical: "Event bus disconnected" / "Snapshots and live updates stop refreshing." `domain_events.dead_letter + outbox.dead_letter > 0` → `events:dead_letter` warning: "{n} events in dead letter" / "These events were not projected." `outbox.oldest_pending_seconds > 300` → `events:outbox_age` warning: "Outbox backlog of {age}" / "Domain events are not being relayed." `events_lag_history` with 5 strictly increasing values → `events:lag_growing` warning: "Event consumer falling behind" / "Lag grew in each of the last 5 checks."             | `"{dead} dead letters"`                   |
| `api` / API / `/system`                   | `health` missing, availability `unavailable` or `stale`, or `is_stale(updated_at, 120, now)` → no_signal. Breach `"API error rate"` → `api:error_rate` critical: "API error rate at {value} %" / "Requests are failing." Breach `"API max latency"` → `api:latency` warning: "API max latency {value} ms" / "Above the threshold of {threshold} ms."                                                                                                                                                                                                                                                                                                     | `"Within thresholds"` or `"{n} breaches"` |
| `storage` / Storage / `/system`           | Same `health` freshness rule → no_signal. Breach names matching `^(\w+) disk (warning\|critical\|emergency)$` → `storage:disk:<label>`, critical for critical or emergency and warning otherwise: "{Label} disk at {percent} %" / "Free space: {free_gb} GB." A label without a breach whose `days_until_full < 14` → `storage:filling:<label>` warning: "{Label} disk full in about {days} days" / "At the current growth rate."                                                                                                                                                                                                                        | highest label: `"{label} {percent} %"`    |

- [ ] **Step 1: Write the failing tests**, one per rule and boundary:
  - Services: a stopped core service and a stopped non-core service; an unhealthy service; `stack None` gives no_signal.
  - **Review Focus 1**, `test_absent_profile_services_are_not_reported`: an inventory without `crate-agent` produces no problem.
  - Workers: heartbeat at 179 s gives no problem and at 181 s critical; oldest pending at 29 min and at 31 min; failed tasks at 10 and at 11.
  - Events: the dead-letter sum; outbox at 300 s and at 301 s; lag `(1,2,3,4,5)` warns while `(1,2,2,4,5)` does not.
  - API: each breach maps to its problem.
  - **Review Focus 5**, `test_partial_health_still_reports_breaches`: availability `partial` with an `"API error rate"` breach gives critical.
  - Storage: `"Music disk emergency"` gives critical with key `storage:disk:music`; `days_until_full` at 13 and at 14.
- [ ] **Step 2:** Run `pytest tests/test_ops_overview_checks_infra.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `signals.py` and the five checks.
- [ ] **Step 4:** Re-run. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ops): infrastructure overview checks`.

### Task 6: Domain checks (errors, backups, playback, library, federation, acquisition)

**Files:**

- Create, under `app/crate/ops_overview/checks/`: `errors.py`, `backups.py`, `playback.py`, `library.py`, `federation.py`, `acquisition.py`
- Test: `app/tests/test_ops_overview_checks_domain.py`

**Interfaces:**

- Consumes: `Signals`, `SubsystemResult`, `Problem` and `is_stale` (Tasks 4–5).

| id / label / href                              | Rules                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           | Figure                                                                                                                                          |
| ---------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| `errors` / Errors / `/errors`                  | Summary missing → no_signal. `configured is False` → no_signal, reason "Error Inbox not configured". `critical_open > 0` → `errors:critical` critical: "{n} critical errors open" / "Open the Error Inbox to triage." `untriaged > 0` and `new_24h + regressed_24h > 0` → `errors:untriaged` warning: "{new} new and {regressed} regressed errors in 24 h" / "Not triaged yet."                                                                                                                                                                 | `"{open} open · {critical_open} critical"`                                                                                                      |
| `backups` / Backups / `/backups`               | State missing or `is_stale(updated_at, 300, now)` → no_signal. Each `open[]` entry → `backups:{entry.key}`, with `level` danger mapped to critical and warning to warning; title is `entry.title` and detail is `entry.text`.                                                                                                                                                                                                                                                                                                                   | `"No open alerts"` or `"{open_count} open alerts"`                                                                                              |
| `playback` / Playback / `/playback`            | Missing → no_signal. `stats.failed > 0` → `playback:failed` warning: "{n} stream variants failed" / "Those tracks fall back to direct streaming." `stats.pending_stale > 0` → `playback:stuck` warning: "{n} prepares stuck" / "Playback preparation is not progressing."                                                                                                                                                                                                                                                                       | `"{coverage_percent} % ready"`                                                                                                                  |
| `library` / Library and analysis / `/analysis` | `analysis_status` missing or `is_stale(updated_at, 120, now)` → no_signal. `analysis_failed > 0` → `library:analysis_failed` warning: "{n} tracks failed analysis" / "See Analysis for the affected tracks." `bliss_failed > 0` → `library:bliss_failed` warning: "{n} tracks failed Bliss analysis" / the same detail. `analysis_pending > 0`, `analysis_active == 0` and `last_analyzed.updated_at` older than 1 h → `library:analysis_stalled` warning: "Analysis backlog not moving" / "{pending} tracks pending; last analyzed {age} ago." | `"analysis {pct} % · {issues} open issues"` (`analysis_done / total`; `issues` = sum of `issue_counts` values); figure `None` when `total == 0` |
| `federation` / Federation / `/federation`      | `federation` missing → no_signal. `state` in `{"unconfigured_singleton","disabled","healthy_singleton"}` → `hidden=True`. `state` in `{"degraded","unavailable"}` → `federation:peers` warning: "{unhealthy} of {peer_count} peers unhealthy" / "Federated catalog and streams may be incomplete." `key_health.status == "degraded"` → `federation:keys` warning: "Federation keys degraded" / `key_health.reason`.                                                                                                                             | `"{healthy}/{peer_count} healthy"`                                                                                                              |
| `acquisition` / Acquisition / `/imports`       | `imports_pending is None` → no_signal. `oldest_pending_import_at` older than 7 days → `acquisition:stale_imports` warning: "{n} staged imports waiting, oldest {age}" / "Review them in Staged Imports."                                                                                                                                                                                                                                                                                                                                        | `"{n} pending"`                                                                                                                                 |

- [ ] **Step 1: Write the failing tests** for each rule and boundary:
  - Acquisition: 7 days minus and plus 1 min. Library stall: 1 h minus and plus 1 min.
  - Backups: danger and warning mapping, using a real-shaped `copy_late:<id>` key.
  - Federation: each hidden state.
  - Errors: Error Inbox not configured.
- [ ] **Step 2:** Run `pytest tests/test_ops_overview_checks_domain.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the six checks.
- [ ] **Step 4:** Re-run. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ops): domain overview checks`.

### Task 7: Collection, service loop wiring and removal of the fake probes

**Files:**

- Create: `app/crate/ops_overview/collect.py`, `app/crate/ops_overview/service.py`
- Create: `app/crate/db/repositories/ops_overview_state.py`
- Modify: `app/crate/worker.py` (service loop: new `last_overview_update` and `last_overview_slow`; remove `"systems"` at ~:639)
- Modify: `app/crate/db/ops_runtime_views.py:70`, `app/crate/db/ops_snapshot_activity.py:91`, `app/crate/db/admin_tasks_surface.py:60,88`, `app/crate/api/schemas/analytics.py:157,173`, `app/crate/agent_observability.py` (drop `systems`)
- Test: `app/tests/test_ops_overview_service.py`; update the tests that assert `systems` (find them with `grep -rn '"systems"\|systems=' app/tests`)

**Interfaces:**

- Produces `crate.db.repositories.ops_overview_state.save_overview(payload: dict, *, delete_silence_keys: Sequence[str]) -> None`. In one `transaction_scope` it calls `set_ops_runtime_state("system_overview", payload, session=s)`, `delete_problem_silences(delete_silence_keys, session=s)` and `append_domain_event("ops.overview.evaluated", {"verdict": payload["verdict"]}, scope="ops", subject_key="dashboard", session=s)`.
- Produces `collect.collect_signals(now: datetime, *, include_slow: bool, previous: Mapping | None) -> Signals`. Every source is wrapped so that a failure leaves its field `None`. Sources:
  - `get_ops_runtime_state` for `health`, `worker_live`, `analysis_status`, `backup_alerts` and `imports_pending` (its `["count"]`).
  - `get_issue_counts()`.
  - `build_eventing_payload()`.
  - `get_cached_stack_surface()`; any exception gives `None`.
  - `collect_storage_health()`.
  - `count_failed_tasks_since(now - 1h)`.
  - `inbox_summary()`.
  - `federation_health_snapshot()` and `get_key_material_health()`.
  - `oldest_pending_import_at()`.
  - Only when `include_slow`: `get_playback_delivery_snapshot(limit=1)`.
  - `events_lag_history` is the last 4 entries of `previous["history"]["events_lag"]` plus the current `domain_events.lag`.
- Produces `collect.collect_pulse(now: datetime) -> dict` with:
  - `listeners_now`: `count_recent_active_users(window_minutes=5)`.
  - `streams_now`: `count_recent_streams(window_minutes=3)`.
  - `plays_24h`.
  - `plays_typical`: the rounded mean of the four windows `[now - 7k d - 24h, now - 7k d)` for k = 1..4; `None` if all four are 0.
  - `imports_24h` and `evaluated_at`.
- Produces `service.run_overview_evaluation(now: datetime, *, include_slow: bool) -> dict`:
  - Reads the previous state and the silences, collects signals, and runs every check through `safe_check`.
  - When `include_slow` is false, the slow checks (`playback`, `library`) reuse the previous run's subsystem and problems, and the pulse is reused from the previous payload.
  - Then calls `evaluate` (passing `history={"events_lag": list(signals.events_lag_history)}`) and `save_overview`, and returns the payload.
- Produces `service.reapply_silences(now: datetime) -> dict | None`, used by Task 9. It loads the stored overview and the silences, re-runs `apply_silences` and the verdict on the stored problems, and saves the result. It returns `None` when no overview is stored.
- Worker loop: every 60 s, call `run_overview_evaluation(now, include_slow=now - last_overview_slow >= 300)` inside `try/except` with `log.warning(..., exc_info=True)`.

- [ ] **Step 1: Write the failing tests:**
  - With `pg_db` and monkeypatched sources, `run_overview_evaluation` writes `system_overview`, appends one `ops.overview.evaluated` event with scope `ops`, and deletes an expired silence.
  - Slow reuse: a second run with `include_slow=False` keeps the first run's `playback` problems and does not call the playback source.
  - A source that raises leaves its subsystem in `no_signal` while the others are evaluated.
  - `reapply_silences` after `upsert_problem_silence` marks that problem silenced and changes the verdict.
  - The `worker_live` payload no longer contains `systems`.
  - Pulse: the `plays_typical` mean, and `None` when all four windows are 0.
- [ ] **Step 2:** Run `pytest tests/test_ops_overview_service.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement**, wire the loop, and remove `systems` from the backend readers and schemas listed above.
- [ ] **Step 4:** Re-run, together with `pytest tests/test_ops_snapshot.py tests/test_db_access_boundaries.py tests/test_runtime_boundaries.py -q` and the tests found by the grep. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ops): evaluate the system overview in the worker loop`.

### Task 8: Overview section in the ops snapshot

**Files:**

- Create: `app/crate/db/ops_overview_snapshot.py`
- Modify: `app/crate/db/ops_snapshot_pipeline.py` (`build_ops_snapshot_payload` adds `"overview"`)
- Modify: `app/crate/api/schemas/operations.py` (typed models; `AdminOpsSnapshotResponse.overview: AdminOpsOverviewResponse | None = None`)
- Test: `app/tests/test_ops_snapshot.py`

**Interfaces:**

- Produces `build_overview_section(state: dict | None, now: datetime) -> dict | None`, a pure helper:
  - `None` in gives `None` out.
  - When `evaluated_at` is older than 180 s, it returns a copy with the problem `workers:overview_stalled` prepended: critical, title "Health evaluation has not run for {age}", detail "The worker service loop is not evaluating the system.", href `/tasks`. It also sets `verdict = "critical"` and the `workers` subsystem's `state = "critical"`.
  - It always strips `history`.
- Pydantic models mirror the spec payload: `AdminOpsOverviewProblem`, `AdminOpsOverviewSubsystem`, `AdminOpsOverviewPulse` and `AdminOpsOverviewResponse`. Without them, FastAPI drops the field from the REST response.

- [ ] **Step 1: Write the failing tests:**
  - The payload contains `overview`, read from the stored state.
  - A state 181 s old gains `workers:overview_stalled` and `verdict == "critical"`; at 179 s it does not.
  - With no stored state, `overview is None`.
  - `/api/admin/ops-snapshot` returns `overview.problems[0].key`, so the response model keeps the field.
  - `history` is absent from the section.
- [ ] **Step 2:** Run `pytest tests/test_ops_snapshot.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Re-run. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ops): overview section in the ops snapshot`.

### Task 9: Silence endpoints

**Files:**

- Modify: `app/crate/api/admin_ops.py`
- Modify: `app/crate/api/schemas/operations.py` (`ProblemSilenceRequest(duration: Literal["24h","7d","until_change"])`)
- Test: `app/tests/test_admin_ops_silence_api.py`

**Interfaces:**

- Produces `POST /api/admin/ops/problems/{key:path}/silence` (204) and `DELETE /api/admin/ops/problems/{key:path}/silence` (204). Both check `require_any_permission(request, ("ops.runtime.manage",))`.
- POST looks the key up in the stored overview and returns 404 `"Unknown problem"` if it is absent. Otherwise it calls `upsert_problem_silence(key, silenced_severity=<current severity>, until=now+24h | now+7d | None, created_by=user["id"])` and then `reapply_silences(now)`.
- DELETE calls `delete_problem_silences([key])` and then `reapply_silences(now)`.
- Neither endpoint collects signals.

- [ ] **Step 1: Write the failing tests**, reusing the admin client and auth fixtures of the existing `/api/admin/ops-snapshot` tests:
  - 403 without `ops.runtime.manage`.
  - 404 for an unknown key.
  - 422 for `duration: "1y"`.
  - **Review Focus 2**, `test_silence_accepts_keys_with_colons_and_ids`, with `backups:copy_late:3f2a9c`.
  - After POST, the stored overview shows `silenced.until` about 24 h ahead.
  - `until_change` stores `until NULL`.
  - DELETE clears the silence.
- [ ] **Step 2:** Run `pytest tests/test_admin_ops_silence_api.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Re-run. Expected: PASS.
- [ ] **Step 5: Commit** `feat(api): silence overview problems`.

### Task 10: Frontend overview model and types

**Files:**

- Modify: `app/ui/src/contexts/OpsSnapshotContext.tsx` (add `overview?: OpsOverview | null`; remove `systems` from the live type and from its default at :114)
- Modify: `app/ui/src/pages/Tasks.tsx:170` (drop `systems` from the type)
- Modify: `app/ui/src/components/admin/dashboard-model.ts`: remove `signals`, `attention` and `headline`; keep `freshness`, `builtAt`, `deadline`, `running`, `waiting`, `work`, `daemons`, the analysis fields, `lastCompleted` and `lastFailed`
- Create: `app/ui/src/components/admin/overview/overview-model.ts`
- Test: `overview-model.test.ts` beside it; update `dashboard-model.test.ts`

**Interfaces:**

- Produces the types `OpsOverview`, `OpsOverviewProblem`, `OpsOverviewSubsystem` and `OpsOverviewPulse`, with the fields from Task 8.
- Produces `getOverviewModel(overview: OpsOverview | null | undefined, freshness: "current" | "stale" | "unknown", now: number): OverviewModel`, where `OverviewModel = { sentence: string; tone: "ok" | "warning" | "critical" | "muted"; scope: string; problems: OpsOverviewProblem[]; moreCount: number; silenced: OpsOverviewProblem[]; subsystems: OpsOverviewSubsystem[]; pulse: string | null }`.
- Exact copy:
  - Sentence: with `freshness !== "current"`, `"No recent data"` and tone `muted`. With the overview missing, `"Health evaluation has not reported yet"` and tone `muted`. With no unsilenced problems, `"Working"`. Otherwise `"1 problem"` or `"{n} problems"`, plus `" · {c} critical"` when c > 0.
  - Scope: `"{checked} subsystems checked"`, plus `" · {n} without signal"` when n > 0, plus `" · "` and the relative time of `evaluated_at`.
  - `problems` is the first 5 unsilenced problems, `moreCount` is the rest, and `silenced` holds the silenced ones.
  - Pulse: `"{listeners} listening · {streams} streams · {plays} plays in 24 h (typical {typical}) · {imports} imported in 24 h"`. The `(typical …)` part is omitted when `plays_typical` is null, and the pulse is `null` when it is missing.

- [ ] **Step 1: Write the failing tests:**
  - Each sentence branch.
  - Scope with and without no-signal subsystems.
  - 7 problems give 5 plus `moreCount 2`.
  - The silenced split.
  - **Review Focus 4**: `overview undefined renders the not-reported sentence and an empty subsystem list without throwing`.
  - Stale freshness overrides a `"Working"` verdict.
  - A pulse with a null typical value.
- [ ] **Step 2:** Run `npm run --workspace=app/ui test -- overview-model dashboard-model`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Re-run, then `npm run --workspace=app/ui typecheck`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ui): overview model for the Dashboard`.

### Task 11: Dashboard page

**Files:**

- Create, under `app/ui/src/components/admin/overview/`: `OverviewStateMark.tsx`, `OverviewProblems.tsx`, `OverviewSubsystems.tsx`, `SilenceMenu.tsx`
- Modify: `app/ui/src/pages/Dashboard.tsx`
- Test: `app/ui/src/pages/Dashboard.test.tsx`, `OverviewProblems.test.tsx`

**Interfaces:**

- Consumes: `getOverviewModel` and the trimmed `getDashboardModel` (Task 10).
- `OverviewStateMark({ state, silenced? })`: a dot `span` with `aria-hidden`, followed by a visible mono word: `OK`, `Warning`, `Critical` or `No signal`, plus `· silenced` when silenced.
- `SilenceMenu({ problemKey, title, onDone })`:
  - A text Button "Silence" opens the shared `@crate/ui/shadcn/dropdown-menu` with the items "For 24 hours", "For 7 days" and "Until it changes".
  - Choosing one calls `api(`/api/admin/ops/problems/${encodeURIComponent(problemKey)}/silence`, "POST", { duration })`.
  - On error it calls `toast.error("Could not silence the problem")` and makes no optimistic change.
  - An "Unsilence" button sends `DELETE` to the same URL.
- Capability required for each link: `/stack` `ops.runtime.manage`, `/tasks` `ops.tasks.manage`, `/system` and `/playback` `ops.health.view`, `/errors` `ops.errors.view`, `/backups` `system.backups.manage`, `/analysis` `library.analysis.manage`, `/federation` `federation.nodes.view`, `/imports` `library.import.manage`. Without the capability, the row renders as text rather than a link.
- Page order:
  1. Header: the verdict with `role="status"`, the scope line, and the Refresh and Maintenance actions unchanged.
  2. `01 Problems`, only when there are unsilenced or silenced problems. "and {n} more" links to `/system` when that route is reachable, and a collapsible "{n} silenced" list follows.
  3. `02 Subsystems`: a `<ul>` laid out as a grid with `sm:grid-cols-2 xl:grid-cols-3`.
  4. `03 Work in progress`: the existing block, with `work.slice(0, 3)`.
  5. `04 Pulse`: one mono line.
- Remove the signal `<dl>` and the "Needs attention" block. The Maintenance modal and its confirmations stay unchanged.

- [ ] **Step 1: Write the failing tests:**
  - The verdict sentence renders.
  - A critical problem row shows "Critical", its title, detail and relative `since`, and a link to `/backups` with `system.backups.manage`; without the capability it is plain text.
  - The Silence menu is hidden without `ops.runtime.manage`.
  - Choosing "For 7 days" POSTs `{ duration: "7d" }` to the encoded URL, and a rejected call shows the error toast.
  - Silenced problems sit behind the "{n} silenced" toggle, and Unsilence sends DELETE.
  - "PostgreSQL" and "Library watcher" are not rendered.
  - The Problems panel is absent when there are no problems.
  - The existing maintenance tests keep passing.
- [ ] **Step 2:** Run `npm run --workspace=app/ui test -- Dashboard OverviewProblems`. Expected: FAIL.
- [ ] **Step 3: Implement**, following `app/ui/ADMIN_UI_REVIEW_CHECKLIST.md`. If Diego's V3 mockup at `localhost:5186` has a Dashboard screen, match it and flag the differences before continuing.
- [ ] **Step 4:** Re-run, then `npm run --workspace=app/ui lint` and `npm run --workspace=app/ui typecheck`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ui): system overview Dashboard`.

### Task 12: Admin e2e, fixture and final validation

**Files:**

- Modify: `tests/admin-e2e/fixtures/dashboard-snapshot.json`: add an `overview` with one critical, one warning and one silenced problem, 11 subsystems including one `no_signal`, and a pulse; drop `live.systems`
- Modify: `tests/admin-e2e/dashboard-icons.spec.ts`

- [ ] **Step 1: Update the spec:**
  - The region count becomes 4 with problems; add a case with the fixture's problems emptied, where it is 3.
  - Replace `"Reported services responding"` with `"2 problems · 1 critical"`.
  - Keep the svg assertions: only the 2 header glyphs plus the running-task spinner.
  - At 390 px, the subsystem list is one column with no horizontal scroll (`document.documentElement.scrollWidth <= 390`).
- [ ] **Step 2:** Run this spec with the repo's existing admin-e2e command (find it with `grep -n "admin-e2e" package.json Makefile`). Expected: PASS at 1440, 768 and 390.
- [ ] **Step 3:** Run the full validation once: `make dev-test`. Expected: green. Report any failure verbatim.
- [ ] **Step 4: Commit** `test(admin-e2e): system overview Dashboard`.
