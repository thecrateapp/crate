import { formatRelativeTime } from "@/lib/utils";

export type OpsOverviewVerdict = "ok" | "warning" | "critical";
export type OpsOverviewState = "ok" | "warning" | "critical" | "no_signal";

export interface OpsOverviewSilence {
  until: string | null;
  by: number | null;
}

export interface OpsOverviewProblem {
  key: string;
  subsystem: string;
  severity: "warning" | "critical";
  title: string;
  detail: string;
  href: string | null;
  since: string | null;
  silenced: OpsOverviewSilence | null;
  escalated: boolean;
}

/** Injected by the snapshot when the evaluation stalls; it is never stored, so it cannot be silenced. */
export const STALL_PROBLEM_KEY = "workers:overview_stalled";

export function canSilenceProblem(problem: OpsOverviewProblem): boolean {
  return problem.key !== STALL_PROBLEM_KEY;
}

export interface OpsOverviewSubsystem {
  id: string;
  label: string;
  state: OpsOverviewState;
  silenced: boolean;
  figure: string | null;
  href: string | null;
  reason: string | null;
}

export interface OpsOverviewPulse {
  listeners_now: number | null;
  streams_now: number | null;
  plays_24h: number | null;
  plays_typical: number | null;
  imports_24h: number | null;
  evaluated_at: string | null;
}

export interface OpsOverview {
  evaluated_at: string | null;
  verdict: OpsOverviewVerdict;
  scope: { checked: number; no_signal: number };
  subsystems: OpsOverviewSubsystem[];
  problems: OpsOverviewProblem[];
  pulse: OpsOverviewPulse | null;
}

export interface OverviewModel {
  sentence: string;
  tone: "ok" | "warning" | "critical" | "muted";
  scope: string;
  problems: OpsOverviewProblem[];
  allProblems: OpsOverviewProblem[];
  moreCount: number;
  silenced: OpsOverviewProblem[];
  subsystems: OpsOverviewSubsystem[];
  pulse: string | null;
}

const VISIBLE_PROBLEMS = 5;

function figure(value: number | null | undefined) {
  return typeof value === "number" ? String(value) : "—";
}

function pulseText(pulse: OpsOverviewPulse | null | undefined) {
  if (!pulse) return null;
  const typical =
    typeof pulse.plays_typical === "number"
      ? ` (typical ${pulse.plays_typical})`
      : "";
  return `${figure(pulse.listeners_now)} listening · ${figure(pulse.streams_now)} streams · ${figure(pulse.plays_24h)} plays in 24 h${typical} · ${figure(pulse.imports_24h)} imported in 24 h`;
}

export function getOverviewModel(
  overview: OpsOverview | null | undefined,
  freshness: "current" | "stale" | "unknown",
  now: number,
): OverviewModel {
  const subsystems = overview?.subsystems ?? [];
  const all = overview?.problems ?? [];
  const allProblems = all.filter((problem) => !problem.silenced);
  const silenced = all.filter((problem) => problem.silenced);
  const critical = allProblems.filter(
    (problem) => problem.severity === "critical",
  ).length;
  const base = {
    scope: "",
    problems: allProblems.slice(0, VISIBLE_PROBLEMS),
    allProblems,
    moreCount: Math.max(0, allProblems.length - VISIBLE_PROBLEMS),
    silenced,
    subsystems,
    pulse: pulseText(overview?.pulse),
  };
  if (overview) {
    const noSignal = overview.scope?.no_signal ?? 0;
    base.scope =
      `${overview.scope?.checked ?? 0} subsystems checked` +
      (noSignal > 0 ? ` · ${noSignal} without signal` : "") +
      (overview.evaluated_at
        ? ` · ${formatRelativeTime(overview.evaluated_at, "en", now)}`
        : "");
  }
  if (freshness !== "current")
    return { ...base, sentence: "No recent data", tone: "muted" };
  if (!overview)
    return {
      ...base,
      sentence: "Health evaluation has not reported yet",
      tone: "muted",
    };
  if (!allProblems.length) {
    // Nothing checked is not "Working": every subsystem lacks signal.
    if ((overview.scope?.checked ?? 0) === 0)
      return { ...base, sentence: "No subsystem reporting", tone: "muted" };
    return { ...base, sentence: "Working", tone: "ok" };
  }
  const count = allProblems.length;
  return {
    ...base,
    sentence:
      `${count} ${count === 1 ? "problem" : "problems"}` +
      (critical > 0 ? ` · ${critical} critical` : ""),
    tone: critical > 0 ? "critical" : "warning",
  };
}
