import { Link } from "react-router";

import { OpsPanel, OpsStatTile } from "@/components/admin/ops-surfaces";
import { StatusBadge, type StatusTone } from "@/components/admin/StatusBadge";
import type { BrainCapabilityState, BrainStatus } from "@/lib/crate-brain";
import { cn, formatNumber } from "@/lib/utils";

import { BrainConnectionPanel, COVERAGE_LABELS } from "./BrainConnectionPanel";
import { sectionFor, sectionHref } from "./sections";

const CAPABILITY_STATE: Record<
  BrainCapabilityState,
  { label: string; tone: StatusTone }
> = {
  active: { label: "Active", tone: "success" },
  not_configured: { label: "Not configured", tone: "warning" },
  not_integrated: { label: "Not integrated yet", tone: "neutral" },
};

function CoveragePanel({ status }: { status: BrainStatus }) {
  const coverage = status.coverage;
  return (
    <OpsPanel title="Coverage" description="What the catalog counts.">
      {coverage ? (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          {COVERAGE_LABELS.map(([key, label]) => (
            <OpsStatTile
              key={key}
              label={label}
              value={
                coverage[key] == null ? "unknown" : formatNumber(coverage[key])
              }
            />
          ))}
        </div>
      ) : (
        <p className="m-0 py-2 text-sm text-text-muted">
          {status.reachable
            ? "The catalog does not report its coverage."
            : "Shown when the catalog answers."}
        </p>
      )}
    </OpsPanel>
  );
}

function CapabilitiesPanel({ status }: { status: BrainStatus }) {
  return (
    <OpsPanel
      title="Capabilities"
      description="What Crate uses of the catalog."
    >
      <ul
        aria-label="Crate Brain capabilities"
        className="m-0 list-none divide-y divide-border-quiet p-0"
      >
        {status.capabilities.map((capability) => {
          const state = CAPABILITY_STATE[capability.state];
          const section = sectionFor(capability.key);
          const muted = capability.state === "not_integrated";
          return (
            <li
              key={capability.key}
              data-state={capability.state}
              className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="flex min-w-0 flex-col gap-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={cn(
                      "text-sm font-medium",
                      muted ? "text-text-muted" : "text-text-primary",
                    )}
                  >
                    {capability.label}
                  </span>
                  <StatusBadge tone={state.tone}>{state.label}</StatusBadge>
                </div>
                <p className="m-0 text-sm text-text-muted">
                  {capability.detail}
                </p>
              </div>
              {section ? (
                <Link
                  to={sectionHref(section)}
                  className="shrink-0 text-sm underline decoration-border-quiet underline-offset-4 hover:decoration-accent-action-hi"
                >
                  Open {section.label}
                </Link>
              ) : null}
            </li>
          );
        })}
      </ul>
    </OpsPanel>
  );
}

/** The Crate Brain overview: connection, coverage and capabilities. */
export function BrainOverview({
  status,
  onChanged,
}: {
  status: BrainStatus;
  onChanged: () => void;
}) {
  return (
    <div className="min-w-0 space-y-6">
      <BrainConnectionPanel status={status} onChanged={onChanged} />
      <CoveragePanel status={status} />
      <CapabilitiesPanel status={status} />
    </div>
  );
}
