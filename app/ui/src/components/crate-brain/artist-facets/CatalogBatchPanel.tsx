import { useState } from "react";
import { toast } from "sonner";

import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Button } from "@crate/ui/shadcn/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@crate/ui/shadcn/table";

import { OpsPanel } from "@/components/admin/ops-surfaces";
import { useApi } from "@/hooks/use-api";
import { apiErrorText } from "@/lib/agent-plan-presentation";
import {
  CATALOG_FACET_CHANGE_ACTIONS,
  FACET_DIMENSIONS,
  applyCatalogBatch,
  catalogFacetsUrls,
  undoCatalogBatch,
  type CatalogFacetBatch,
  type CatalogFacetBatchDetail,
  type CatalogFacetChange,
} from "@/lib/catalog-facets";
import { formatNumber } from "@/lib/utils";

import {
  DIMENSION_LABEL,
  EmptyNote,
  NOTICE_CLASS,
  Pager,
  ReadState,
  batchStatusLabel,
  countOf,
  formatTime,
  isSuperseded,
} from "./shared";

function changeName(value: Record<string, unknown> | null): string {
  const name = value?.name;
  return typeof name === "string" ? name : "";
}

/** The value a change leaves, or the one it takes away. */
function changeValue(change: CatalogFacetChange): string {
  const before = changeName(change.before);
  const after = changeName(change.after);
  if (change.action === "add") return after || "—";
  if (change.action === "remove") return before || "—";
  return `${before || "—"} → ${after || "—"}`;
}

function CountsTable({ batch }: { batch: CatalogFacetBatch }) {
  return (
    <Table aria-label="Changes by dimension">
      <TableHeader>
        <TableRow>
          <TableHead scope="col">Dimension</TableHead>
          {CATALOG_FACET_CHANGE_ACTIONS.map((action) => (
            <TableHead key={action} scope="col" className="text-right">
              {action}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {FACET_DIMENSIONS.map((dimension) => (
          <TableRow key={dimension}>
            <TableHead scope="row">{dimension}</TableHead>
            {CATALOG_FACET_CHANGE_ACTIONS.map((action) => (
              <TableCell key={action} className="text-right">
                <span className="font-mono tabular-nums">
                  {formatNumber(countOf(batch.counts, dimension, action))}
                </span>
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

function ChangesTable({ changes }: { changes: CatalogFacetChange[] }) {
  return (
    <Table aria-label="Changes by artist">
      <TableHeader>
        <TableRow>
          <TableHead scope="col">Artist</TableHead>
          <TableHead scope="col">Dimension</TableHead>
          <TableHead scope="col">Value</TableHead>
          <TableHead scope="col">Change</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {changes.map((change) => (
          <TableRow
            key={`${change.artist_id}:${change.dimension}:${change.slug}`}
          >
            <TableCell>
              <span className="text-text-primary">
                {change.artist_name ?? `Deleted artist ${change.artist_id}`}
              </span>
            </TableCell>
            <TableCell>
              <span className="text-text-secondary">
                {DIMENSION_LABEL[change.dimension] ?? change.dimension}
              </span>
            </TableCell>
            <TableCell>
              <span className="text-text-secondary">{changeValue(change)}</span>
            </TableCell>
            <TableCell>
              <InfoBadge
                tone={change.action === "remove" ? "warning" : "neutral"}
              >
                {change.action}
              </InfoBadge>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export function CatalogBatchPanel({
  batchId,
  onChanged,
  onClose,
}: {
  batchId: number;
  onChanged: () => void;
  onClose: () => void;
}) {
  const [offset, setOffset] = useState(0);
  const [reviewed, setReviewed] = useState(batchId);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  if (reviewed !== batchId) {
    setReviewed(batchId);
    setOffset(0);
    setMessage(null);
  }
  const state = useApi<CatalogFacetBatchDetail>(
    catalogFacetsUrls.batch(batchId, offset),
  );
  // After a successful apply or undo the actions stay disabled until the
  // batch is read again: the stale status would otherwise offer a second
  // click on an action that no longer applies.
  const [staleData, setStaleData] = useState<CatalogFacetBatchDetail | null>(
    null,
  );
  if (staleData && (state.data !== staleData || state.error)) {
    setStaleData(null);
    setBusy(false);
  }

  async function run(action: "apply" | "undo") {
    setBusy(true);
    setMessage(null);
    let refreshing = false;
    try {
      if (action === "apply") {
        const result = await applyCatalogBatch(batchId);
        const dropped = result.dropped_count
          ? `, ${result.dropped_count} dropped`
          : "";
        toast.success(
          `Batch ${batchId} applied: ${result.total} changes${dropped}`,
        );
      } else {
        const result = await undoCatalogBatch(batchId);
        toast.success(
          `Batch ${batchId} undone: ${result.restored} restored, ${result.deleted} removed, ${result.skipped} left alone`,
        );
      }
      if (state.data) {
        refreshing = true;
        setStaleData(state.data);
      }
      state.refetch();
      onChanged();
    } catch (error) {
      const text = apiErrorText(
        error,
        action === "apply"
          ? "The batch could not be applied"
          : "The batch could not be undone",
      );
      setMessage(text);
      toast.error(text);
    } finally {
      if (!refreshing) setBusy(false);
    }
  }

  const batch = state.data?.batch;
  const actions = (
    <div className="flex flex-wrap items-center gap-2">
      <Button type="button" variant="ghost" size="sm" onClick={onClose}>
        Close batch
      </Button>
      {batch && batch.kind !== "policy" && batch.status === "applied" ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={() => void run("undo")}
        >
          Undo batch {batchId}
        </Button>
      ) : null}
      {batch && batch.kind !== "policy" && batch.status === "previewed" ? (
        <Button
          type="button"
          size="sm"
          disabled={busy}
          onClick={() => void run("apply")}
        >
          Apply batch {batchId}
        </Button>
      ) : null}
    </div>
  );

  return (
    <OpsPanel title={`Batch ${batchId}`} action={actions}>
      <ReadState state={state} label="batch">
        {({ batch: current, changes }) => (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <InfoBadge>{current.kind}</InfoBadge>
              <InfoBadge>{current.mode}</InfoBadge>
              <InfoBadge
                tone={current.status === "previewed" ? "warning" : "neutral"}
              >
                {batchStatusLabel(current)}
              </InfoBadge>
              <MonoLabel as="span">
                catalog {current.catalog_version || "unknown"} · created{" "}
                {formatTime(current.created_at)}
              </MonoLabel>
            </div>
            {message ? (
              <p role="alert" className={NOTICE_CLASS}>
                {message}
              </p>
            ) : null}
            {isSuperseded(current) ? (
              <p className="m-0 text-sm text-text-muted">
                A newer sweep planned these artists again
                {typeof current.summary.superseded_by === "number"
                  ? ` (batch ${current.summary.superseded_by})`
                  : ""}
                .
              </p>
            ) : null}
            {current.kind === "policy" ? (
              <p className="m-0 text-sm text-text-muted">
                A policy change is undone by setting the policy back.
              </p>
            ) : (
              <CountsTable batch={current} />
            )}
            {changes.items.length ? (
              <ChangesTable changes={changes.items} />
            ) : current.kind !== "policy" ? (
              <EmptyNote>No changes recorded.</EmptyNote>
            ) : null}
            <Pager
              label="Changes"
              offset={offset}
              hasMore={changes.has_more}
              onOffset={setOffset}
            />
          </div>
        )}
      </ReadState>
    </OpsPanel>
  );
}
