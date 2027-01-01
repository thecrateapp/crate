import { useId } from "react";

import { OpsSurface } from "@/components/admin/ops-surfaces";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { ProgressHairline } from "@crate/ui/primitives/ProgressHairline";

import {
  isDownloadSettled,
  isSearchSettled,
  itemStatusInfo,
} from "./discographyStatus";
import type {
  BatchStatus,
  DiscographyItem,
  ItemStatus,
} from "./discographyTypes";

const DOWNLOAD_STATUSES: ReadonlySet<string> = new Set([
  "queued",
  "downloading",
  "completed",
  "failed",
]);

// Labels and tones come from the item status map, so the totals read the
// same as the album badges below them.
const DOWNLOAD_TOTALS: { status: ItemStatus; flag?: boolean }[] = [
  { status: "completed" },
  { status: "downloading" },
  { status: "queued" },
  { status: "failed", flag: true },
];

/**
 * Batch progress: counter, bar and per-status totals, in the summary card
 * pattern of the admin ops screens (Analysis coverage cards).
 */
export function DiscographyBatchSummary({
  status,
  items,
}: {
  status: BatchStatus;
  items: DiscographyItem[];
}) {
  const headingId = useId();
  const downloads = items.filter((item) => DOWNLOAD_STATUSES.has(item.status));
  const summary =
    status === "searching"
      ? {
          label: "Search progress",
          done: items.filter((item) => isSearchSettled(item.status)).length,
          total: items.length,
          noun: "searched",
          totals: null,
        }
      : status === "downloading" || status === "done"
        ? {
            label: "Download progress",
            done: downloads.filter((item) => isDownloadSettled(item.status))
              .length,
            total: downloads.length,
            noun: "finished",
            totals: DOWNLOAD_TOTALS.map((total) => ({
              ...total,
              ...itemStatusInfo(total.status),
              value: downloads.filter((item) => item.status === total.status)
                .length,
            })),
          }
        : null;
  if (!summary || summary.total === 0) return null;
  const counter = `${summary.done} of ${summary.total} albums ${summary.noun}`;

  return (
    <OpsSurface
      role="region"
      aria-labelledby={headingId}
      className="@container grid gap-4 p-4"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
        <MonoLabel as="h2" id={headingId} tone="accent">
          {summary.label}
        </MonoLabel>
        <MonoLabel as="p">{counter}</MonoLabel>
      </div>
      <ProgressHairline
        label={summary.label}
        value={summary.done / summary.total}
        valueText={counter}
      />
      {summary.totals ? (
        <dl className="m-0 grid grid-cols-2 gap-2 @lg:grid-cols-4">
          {summary.totals.map((total) => (
            <div
              key={total.status}
              className="crate-form-field border-t border-border-quiet pt-2"
            >
              <MonoLabel as="dt">{total.label}</MonoLabel>
              <dd className="m-0 font-mono text-base font-normal leading-tight tabular-nums text-text-primary">
                {total.flag && total.value > 0 ? (
                  <InfoBadge tone={total.tone} variant="counter">
                    {total.value}
                  </InfoBadge>
                ) : (
                  total.value
                )}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
    </OpsSurface>
  );
}
