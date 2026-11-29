import { Link } from "react-router";
import { InstrumentPanel } from "@crate/ui/primitives/InstrumentPanel";
import { EmptyState } from "@crate/ui/domain/lists/EmptyState";
import { useAuth } from "@/contexts/AuthContext";
import type { OpsOverviewSubsystem } from "./overview-model";
import { overviewLink } from "./overview-links";
import { OverviewStateMark } from "./OverviewStateMark";

/** The fixed subsystem map: thin rows (dot, state word, name, one figure), not cards. */
export function OverviewSubsystems({
  subsystems,
  muted = false,
}: {
  subsystems: OpsOverviewSubsystem[];
  /** Stale report or stream error: every dot is muted. */
  muted?: boolean;
}) {
  const { hasCapability } = useAuth();
  return (
    <InstrumentPanel
      as="section"
      headingLevel={2}
      summary="Subsystems"
      label={{ accent: "02", children: "Subsystems" }}
    >
      {subsystems.length > 0 ? (
        <ul className="grid min-w-0 gap-x-8 sm:grid-cols-2 xl:grid-cols-3">
          {subsystems.map((subsystem) => {
            const href = overviewLink(subsystem.href, hasCapability);
            const figure = subsystem.figure ?? subsystem.reason;
            return (
              <li
                key={subsystem.id}
                className="flex min-w-0 flex-wrap items-center gap-x-3 border-b border-border-quiet py-1"
              >
                <OverviewStateMark
                  state={subsystem.state}
                  silenced={subsystem.silenced}
                  muted={muted}
                />
                {href ? (
                  <Link
                    to={href}
                    className="inline-flex min-h-11 min-w-0 flex-1 items-center break-words text-sm font-medium underline decoration-border-quiet underline-offset-4 hover:decoration-accent-action-hi"
                  >
                    {subsystem.label}
                  </Link>
                ) : (
                  <span className="inline-flex min-h-11 min-w-0 flex-1 items-center break-words text-sm font-medium">
                    {subsystem.label}
                  </span>
                )}
                {figure ? (
                  <span className="ml-auto break-words font-mono text-label font-normal tabular-nums text-text-muted">
                    {figure}
                  </span>
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : (
        <EmptyState title="No subsystem has reported yet" />
      )}
    </InstrumentPanel>
  );
}
