import { useSyncExternalStore } from "react";
import snapshot from "../../tests/admin-e2e/fixtures/dashboard-snapshot.json";
import type { OpsSnapshotData } from "../../app/ui/src/contexts/OpsSnapshotContext";
import type { OpsOverview } from "../../app/ui/src/components/admin/overview/overview-model";
import type { TaskCompletion } from "../../app/ui/src/lib/tasks";
// Isolated fictional reports/actions; production Dashboard still reads its shared ops provider.
export type DashboardSample =
  | "ready"
  | "empty"
  | "interruption"
  | "stalled"
  | "stale"
  | "partial"
  | "loading"
  | "offline";
let sample: DashboardSample = "ready",
  outcome = "Sin acciones de muestra.",
  refreshCount = 0;
const listeners = new Set<() => void>();
const HOUR = 3600000;
// Working: every reporting subsystem OK, nothing open; backups still without signal.
const WORKING_FIGURES: Record<string, string> = {
  queues: "3 waiting",
  enrichment: "0 failing",
};
function workingOverview(overview: OpsOverview) {
  overview.verdict = "ok";
  overview.problems = [];
  overview.subsystems = overview.subsystems.map((subsystem) =>
    subsystem.state === "no_signal"
      ? subsystem
      : {
          ...subsystem,
          state: "ok",
          silenced: false,
          figure: WORKING_FIGURES[subsystem.id] ?? subsystem.figure,
        },
  );
}
// Problems: the fixture's critical, warning and silenced problems plus enough warnings
// to fold the list ("and N more"), dated from now.
const EXTRA_PROBLEMS: OpsOverview["problems"] = [
  [
    "storage:disk:music",
    "storage",
    "Music disk at 86 %",
    "Free space: 41 GB.",
    "/system",
  ],
  [
    "playback:failed",
    "playback",
    "3 playback variants failed",
    "Those tracks fall back to the original file.",
    "/system",
  ],
  [
    "library:issues",
    "library",
    "12 tracks missing artwork",
    "Album pages show a placeholder.",
    "/library",
  ],
  [
    "federation:key_expiring",
    "federation",
    "Instance key expires in 5 days",
    "Peers stop trusting this instance after that.",
    "/federation",
  ],
].map(([key, subsystem, title, detail, href]) => ({
  key: key!,
  subsystem: subsystem!,
  severity: "warning",
  title: title!,
  detail: detail!,
  href: href!,
  since: null,
  silenced: null,
  escalated: false,
}));
function problemsOverview(overview: OpsOverview, now: number) {
  overview.problems = [...overview.problems, ...EXTRA_PROBLEMS].map(
    (problem, index) => ({
      ...problem,
      since: new Date(now - (index + 1) * 2 * HOUR).toISOString(),
      silenced: problem.silenced
        ? {
            ...problem.silenced,
            until: new Date(now + 20 * HOUR).toISOString(),
          }
        : null,
    }),
  );
  const extra = new Set(EXTRA_PROBLEMS.map((problem) => problem.subsystem));
  overview.subsystems = overview.subsystems.map((subsystem) =>
    extra.has(subsystem.id) && subsystem.state === "ok"
      ? { ...subsystem, state: "warning" }
      : subsystem,
  );
}
// Stalled: the shape the snapshot serves once the evaluation stops (see
// app/crate/db/ops_overview_snapshot.py): only the stall problem, Workers critical,
// every other subsystem without signal and no pulse.
function stalledOverview(overview: OpsOverview, now: number) {
  overview.evaluated_at = new Date(now - 4 * 60000).toISOString();
  overview.verdict = "critical";
  overview.problems = [
    {
      key: "workers:overview_stalled",
      subsystem: "workers",
      severity: "critical",
      title: "Health evaluation has not run for 4 min",
      detail: "The worker service loop is not evaluating the system.",
      href: "/tasks",
      since: overview.evaluated_at,
      silenced: null,
      escalated: false,
    },
  ];
  overview.subsystems = overview.subsystems.map((subsystem) =>
    subsystem.id === "workers"
      ? {
          ...subsystem,
          state: "critical",
          silenced: false,
          figure: null,
          reason: null,
        }
      : {
          ...subsystem,
          state: "no_signal",
          silenced: false,
          figure: null,
          reason: "stale input",
        },
  );
  overview.scope = { checked: 1, no_signal: overview.subsystems.length - 1 };
  overview.pulse = null;
}
function makeContext() {
  const data = structuredClone(snapshot) as unknown as OpsSnapshotData;
  const now = Date.now();
  data.snapshot.built_at = new Date(now - 15000).toISOString();
  data.snapshot.stale_after = new Date(now + 60000).toISOString();
  data.live.running_tasks[0]!.status = "running";
  data.live.running_tasks[0]!.progress = JSON.stringify({
    done: 3,
    total: 12,
    phase: "processing",
    item: "Costa Norte",
  });
  data.live.running_tasks[0]!.updated_at = new Date(now - 10000).toISOString();
  data.live.recent_tasks = [
    {
      id: "sample-completed",
      type: "sync_library",
      status: "completed",
      updated_at: new Date(now - 60000).toISOString(),
    },
    {
      id: "sample-failed",
      type: "compute_bliss",
      status: "failed",
      updated_at: new Date(now - 86400000).toISOString(),
    },
  ];
  if (sample === "empty") {
    data.live.running_tasks = [];
    data.live.recent_tasks = data.live.recent_tasks.filter(
      (task) => task.status === "completed",
    );
    for (const queue of Object.values(data.live.queue_breakdown))
      for (const key of Object.keys(queue)) Object.assign(queue, { [key]: 0 });
    data.analysis.analysis_active = 0;
    data.analysis.bliss_active = 0;
  }
  const overview = data.overview!;
  overview.evaluated_at = new Date(now - 30000).toISOString();
  if (overview.pulse) overview.pulse.evaluated_at = overview.evaluated_at;
  if (sample === "interruption") problemsOverview(overview, now);
  else if (sample === "stalled") stalledOverview(overview, now);
  else if (sample === "stale") {
    // No recent data: the last report had problems, now shown muted.
    problemsOverview(overview, now);
    overview.evaluated_at = new Date(now - 600000).toISOString();
    data.snapshot.stale = true;
    data.snapshot.built_at = new Date(now - 600000).toISOString();
    data.snapshot.stale_after = new Date(now - 540000).toISOString();
  } else workingOverview(overview);
  const noSignal = overview.subsystems.filter(
    (subsystem) => subsystem.state === "no_signal",
  ).length;
  overview.scope = {
    checked: overview.subsystems.length - noSignal,
    no_signal: noSignal,
  };
  if (sample === "partial") delete (data as Partial<OpsSnapshotData>).live;
  return {
    data: sample === "loading" || sample === "offline" ? null : data,
    loading: sample === "loading",
    error: sample === "offline" ? "Sample dashboard unavailable" : null,
    refresh,
  };
}
let context = makeContext();
let state: { sample: DashboardSample; outcome: string; refreshCount: number } =
  { sample, outcome, refreshCount };
function emit() {
  state = { sample, outcome, refreshCount };
  listeners.forEach((listener) => listener());
}
export function subscribeDashboardSample(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
export function dashboardSampleState() {
  return state;
}
export function setDashboardSample(next: DashboardSample) {
  sample = next;
  outcome = "Sin acciones de muestra.";
  context = makeContext();
  emit();
}
export function useOpsSnapshot() {
  return useSyncExternalStore(subscribeDashboardSample, () => context);
}
async function refresh() {
  refreshCount += 1;
  if (["offline", "loading", "stale"].includes(sample)) sample = "ready";
  context = makeContext();
  emit();
}
const paths = new Set([
  "/api/tasks/sync-library",
  "/api/manage/rebuild",
  "/api/manage/wipe",
]);
const silencePath = /^\/api\/admin\/ops\/problems\/[^/]+\/silence$/;
export async function api(path: string, method: string, body?: unknown) {
  const silence =
    silencePath.test(path) && (method === "POST" || method === "DELETE");
  if (!silence && (method !== "POST" || !paths.has(path)))
    throw new Error("Unexpected sample action");
  outcome = `${method} ${path}${body ? ` · ${JSON.stringify(body)}` : ""} · muestra local`;
  emit();
  return { task_id: "sample-dashboard" };
}
// The sample maintenance task completes at once, without the task event stream.
export async function waitForTask(taskId: string): Promise<TaskCompletion> {
  if (taskId !== "sample-dashboard") throw new Error("Unexpected sample task");
  return { status: "completed" } as TaskCompletion;
}
