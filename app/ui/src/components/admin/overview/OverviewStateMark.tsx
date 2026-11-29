import { cn } from "@crate/ui/lib/cn";
import { severityTextClass } from "../status-indicators";
import type { OpsOverviewState } from "./overview-model";

export type OverviewTone = "ok" | "warning" | "critical" | "muted";

const WORDS: Record<OpsOverviewState, string> = {
  ok: "OK",
  warning: "Warning",
  critical: "Critical",
  no_signal: "No signal",
};

// Red and amber come only from the Admin severity scale; OK and no signal stay neutral.
const TEXT: Record<OverviewTone, string> = {
  ok: "text-accent-action-hi",
  warning: severityTextClass("warn"),
  critical: severityTextClass("critical"),
  muted: "text-text-muted",
};

export function overviewToneClass(tone: OverviewTone): string {
  return TEXT[tone];
}

export function overviewTone(
  state: OpsOverviewState,
  muted = false,
): OverviewTone {
  return muted || state === "no_signal" ? "muted" : state;
}

/** Colour accompanies the word, never replaces it. The dot takes the text colour. */
export function OverviewDot({ tone }: { tone: OverviewTone }) {
  return (
    <span
      aria-hidden="true"
      data-overview-tone={tone}
      className={cn(
        "inline-block size-1.5 shrink-0 self-center rounded-full bg-current",
        TEXT[tone],
      )}
    />
  );
}

export function OverviewStateMark({
  state,
  silenced = false,
  muted = false,
  className,
}: {
  state: OpsOverviewState;
  silenced?: boolean;
  /** Stale report or stream error: every dot is muted. */
  muted?: boolean;
  className?: string;
}) {
  const tone = overviewTone(state, muted);
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-baseline gap-2 font-mono text-label font-normal",
        TEXT[tone],
        className,
      )}
    >
      <OverviewDot tone={tone} />
      <span>
        {WORDS[state]}
        {silenced ? " · silenced" : ""}
      </span>
    </span>
  );
}
