import { useId, useState } from "react";
import { Link } from "react-router";
import { Button } from "@crate/ui/shadcn/button";
import { InstrumentPanel } from "@crate/ui/primitives/InstrumentPanel";
import { RelativeTime } from "@/components/admin/RelativeTime";
import { useAuth } from "@/contexts/AuthContext";
import { canSilenceProblem, type OpsOverviewProblem } from "./overview-model";
import { overviewLink } from "./overview-links";
import {
  OverviewStateMark,
  overviewTone,
  overviewToneClass,
} from "./OverviewStateMark";
import { SilenceMenu } from "./SilenceMenu";

const linkClass =
  "inline-flex min-h-11 min-w-0 items-center break-words text-sm font-medium underline decoration-border-quiet underline-offset-4 hover:decoration-accent-action-hi";

function ProblemRow({
  problem,
  now,
  muted,
  canSilence,
  onChange,
}: {
  problem: OpsOverviewProblem;
  now: number;
  muted: boolean;
  canSilence: boolean;
  onChange: () => void;
}) {
  const { hasCapability } = useAuth();
  const href = overviewLink(problem.href, hasCapability);
  const silenced = problem.silenced !== null;
  return (
    <li className="grid min-w-0 gap-1 py-3">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1">
          <OverviewStateMark
            state={problem.severity}
            silenced={silenced}
            muted={muted}
          />
          {href ? (
            <Link to={href} className={linkClass}>
              {problem.title}
            </Link>
          ) : (
            <span className="inline-flex min-h-11 min-w-0 items-center break-words text-sm font-medium">
              {problem.title}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-3">
          {silenced ? (
            <span className="font-mono text-label font-normal tabular-nums text-text-subtle">
              {problem.silenced?.until ? (
                <>
                  Ends <RelativeTime value={problem.silenced.until} now={now} />
                </>
              ) : (
                "Until it clears"
              )}
            </span>
          ) : problem.since ? (
            <span className="font-mono text-label font-normal tabular-nums text-text-subtle">
              Since <RelativeTime value={problem.since} now={now} />
            </span>
          ) : null}
          {problem.escalated && !silenced ? (
            <span
              data-overview-escalated=""
              className={`font-mono text-label font-normal ${overviewToneClass(overviewTone(problem.severity, muted))}`}
            >
              Escalated after silence
            </span>
          ) : null}
          {canSilence && canSilenceProblem(problem) ? (
            <SilenceMenu
              problemKey={problem.key}
              title={problem.title}
              silenced={silenced}
              onDone={onChange}
            />
          ) : null}
        </div>
      </div>
      <p className="m-0 break-words text-sm text-text-muted">
        {problem.detail}
      </p>
    </li>
  );
}

export function OverviewProblems({
  problems,
  allProblems,
  moreCount,
  silenced,
  now,
  muted = false,
  onChange,
}: {
  problems: OpsOverviewProblem[];
  allProblems: OpsOverviewProblem[];
  moreCount: number;
  silenced: OpsOverviewProblem[];
  now: number;
  /** Stale report or stream error: every dot is muted. */
  muted?: boolean;
  onChange: () => void;
}) {
  const { hasCapability } = useAuth();
  const canSilence = hasCapability("ops.runtime.manage");
  const [expanded, setExpanded] = useState(false);
  const [showSilenced, setShowSilenced] = useState(false);
  const openListId = useId();
  const silencedListId = useId();
  if (allProblems.length === 0 && silenced.length === 0) return null;
  const visible = expanded ? allProblems : problems;
  const row = (problem: OpsOverviewProblem) => (
    <ProblemRow
      key={problem.key}
      problem={problem}
      now={now}
      muted={muted}
      canSilence={canSilence}
      onChange={onChange}
    />
  );
  return (
    <InstrumentPanel
      as="section"
      headingLevel={2}
      summary="Problems"
      label={{ accent: "01", children: "Problems" }}
    >
      {visible.length > 0 ? (
        <ul
          id={openListId}
          className="divide-y divide-border-quiet border-y border-border-quiet"
        >
          {visible.map(row)}
        </ul>
      ) : null}
      {moreCount > 0 ? (
        <div className="mt-2">
          <Button
            type="button"
            variant="ghost"
            aria-expanded={expanded}
            aria-controls={openListId}
            onClick={() => setExpanded((value) => !value)}
          >
            {expanded ? "Show fewer" : `and ${moreCount} more`}
          </Button>
        </div>
      ) : null}
      {silenced.length > 0 ? (
        <div className="mt-2">
          <Button
            type="button"
            variant="ghost"
            aria-expanded={showSilenced}
            aria-controls={silencedListId}
            onClick={() => setShowSilenced((value) => !value)}
          >
            {`${silenced.length} silenced`}
          </Button>
          <ul
            id={silencedListId}
            hidden={!showSilenced}
            className="divide-y divide-border-quiet border-y border-border-quiet"
          >
            {showSilenced ? silenced.map(row) : null}
          </ul>
        </div>
      ) : null}
    </InstrumentPanel>
  );
}
