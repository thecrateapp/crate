import type { ReactNode } from "react";

import { LoadingState } from "@crate/ui/domain/states/LoadingState";
import { ErrorState } from "@crate/ui/primitives/ErrorState";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Button } from "@crate/ui/shadcn/button";

import { apiErrorText } from "@/lib/agent-plan-presentation";
import {
  CATALOG_FACETS_PAGE_SIZE,
  type CatalogFacetBatch,
  type FacetDimension,
  type NestedCounts,
} from "@/lib/catalog-facets";
import { timeAgo } from "@/lib/utils";

export const DIMENSION_LABEL: Record<FacetDimension, string> = {
  origin: "Origin",
  scene: "Scene",
  label: "Label",
  era: "Era",
};

export const NOTICE_CLASS =
  "m-0 rounded-md border border-state-warning/25 bg-state-warning/5 p-3 text-sm text-state-warning-text";

export function formatTime(value: string | null | undefined): string {
  return value ? timeAgo(value) : "never";
}

export function countOf(counts: NestedCounts, dimension: string, key: string) {
  return counts[dimension]?.[key] ?? 0;
}

/** A preview a newer sweep replaced is closed as `failed` with this reason. */
export function isSuperseded(batch: CatalogFacetBatch): boolean {
  return batch.status === "failed" && batch.summary?.reason === "superseded";
}

export function batchStatusLabel(batch: CatalogFacetBatch): string {
  return isSuperseded(batch) ? "superseded" : batch.status;
}

export function totalChanges(counts: NestedCounts): number {
  return Object.values(counts).reduce(
    (sum, byAction) =>
      sum + Object.values(byAction).reduce((inner, value) => inner + value, 0),
    0,
  );
}

export interface ReadableState<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  refetch: () => void;
}

/** The loaded data, or the shared loading and error states. */
export function ReadState<T>({
  state,
  label,
  children,
}: {
  state: ReadableState<T>;
  label: string;
  children: (data: T) => ReactNode;
}) {
  if (state.data) return <>{children(state.data)}</>;
  if (state.loading) return <LoadingState label={`Loading ${label}`} />;
  return (
    <ErrorState
      message={apiErrorText(state.error, `The ${label} could not be loaded.`)}
      onRetry={state.refetch}
    />
  );
}

export function EmptyNote({ children }: { children: ReactNode }) {
  return <p className="m-0 py-2 text-sm text-text-muted">{children}</p>;
}

export function Pager({
  label,
  offset,
  hasMore,
  onOffset,
}: {
  label: string;
  offset: number;
  hasMore: boolean;
  onOffset: (offset: number) => void;
}) {
  if (offset === 0 && !hasMore) return null;
  return (
    <nav
      aria-label={`${label} pages`}
      className="flex flex-wrap items-center justify-between gap-3 border-t border-border-quiet pt-3"
    >
      <MonoLabel as="span">From {offset + 1}</MonoLabel>
      <div className="flex items-center gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={offset === 0}
          onClick={() =>
            onOffset(Math.max(0, offset - CATALOG_FACETS_PAGE_SIZE))
          }
        >
          Previous
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={!hasMore}
          onClick={() => onOffset(offset + CATALOG_FACETS_PAGE_SIZE)}
        >
          Next
        </Button>
      </div>
    </nav>
  );
}
