import { useTranslation } from "react-i18next";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";

import type { FacetSummary } from "./facet-types";

/**
 * "Your listening" on a genre, scene or label page: plays and heard artists
 * in the last 90 days, then (all time) how many artists are new to the user,
 * with a small
 * heard-over-total bar. A quiet metadata line, not a card; nothing without
 * plays or heard artists.
 */
export function FacetListeningLine({
  summary,
}: {
  summary: FacetSummary | null;
}) {
  const { t } = useTranslation();
  if (!summary) return null;
  if (summary.plays === 0 && summary.heard_artists === 0) return null;

  const total = Math.max(0, summary.total_artists);
  // Rollups can lag behind live membership; never claim more than the total.
  const heard = Math.max(0, Math.min(summary.heard_artists, total));
  const ratio = total > 0 ? heard / total : 0;
  const percent = Math.round(ratio * 1000) / 10;

  return (
    <div
      data-testid="facet-listening-line"
      className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2"
    >
      <MonoLabel
        accent={t("facet.listening.title")}
        meta={[
          // The 90-day window covers plays and heard artists only; the new
          // count is all time, so it stays a separate clause without it.
          t("facet.listening.line", { plays: summary.plays, heard, total }),
          summary.new_artists > 0
            ? t("facet.listening.new", { count: summary.new_artists })
            : null,
        ]}
      />
      <span
        data-testid="facet-listening-bar"
        aria-hidden="true"
        title={t("facet.listening.bar", { heard, total })}
        className="relative block h-1 w-16 shrink-0 overflow-hidden rounded-full bg-border-quiet"
      >
        <span
          data-testid="facet-listening-bar-fill"
          className="absolute inset-y-0 left-0 bg-accent-action-hi"
          style={{ width: `${percent}%` }}
        />
      </span>
    </div>
  );
}
