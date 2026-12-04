import type { DemoTransition } from "../demo";

export type Caption = "entry" | "bass" | "exit" | null;

/// Which part of the transition is passing: nothing before it starts.
export function captionAt(plan: DemoTransition["plan"], tS: number): Caption {
  if (tS < plan.startS) return null;
  if (tS < (plan.bassHandoffS ?? (plan.startS + plan.endS) / 2)) return "entry";
  return tS < plan.endS ? "bass" : "exit";
}
