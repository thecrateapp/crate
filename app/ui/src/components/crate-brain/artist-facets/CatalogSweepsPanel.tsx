import { useState } from "react";
import { toast } from "sonner";

import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Button } from "@crate/ui/shadcn/button";

import { OpsPanel } from "@/components/admin/ops-surfaces";
import { useTaskPoll } from "@/hooks/use-task-poll";
import { apiErrorText } from "@/lib/agent-plan-presentation";
import {
  previewCatalogSweep,
  type CatalogFacetBatch,
  type Page,
} from "@/lib/catalog-facets";
import { formatNumber } from "@/lib/utils";

import {
  EmptyNote,
  NOTICE_CLASS,
  Pager,
  ReadState,
  batchStatusLabel,
  formatTime,
  totalChanges,
  type ReadableState,
} from "./shared";

/** A full sweep can take long on a large library (the task limit is 1 h). */
const SWEEP_TIMEOUT_MS = 60 * 60 * 1000;

function BatchRow({
  batch,
  selected,
  onOpen,
}: {
  batch: CatalogFacetBatch;
  selected: boolean;
  onOpen: () => void;
}) {
  return (
    <li
      aria-current={selected || undefined}
      className="flex items-center justify-between gap-3 py-3"
    >
      <div className="min-w-0 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-medium text-text-primary">
            Batch {batch.id}
          </span>
          <InfoBadge>{batch.kind}</InfoBadge>
          <InfoBadge
            tone={batch.status === "previewed" ? "warning" : "neutral"}
          >
            {batchStatusLabel(batch)}
          </InfoBadge>
        </div>
        <p className="m-0 flex flex-wrap items-center gap-x-2 text-sm text-text-secondary">
          <span>
            {batch.kind === "policy"
              ? "policy change"
              : `${formatNumber(totalChanges(batch.counts))} changes`}
          </span>
          <MonoLabel as="span">
            {batch.catalog_version || "no version"} ·{" "}
            {formatTime(batch.created_at)}
          </MonoLabel>
        </p>
      </div>
      <Button
        type="button"
        variant={selected ? "secondary" : "outline"}
        size="sm"
        aria-label={`Open batch ${batch.id}`}
        onClick={onOpen}
        className="shrink-0"
      >
        Open
      </Button>
    </li>
  );
}

export function CatalogSweepsPanel({
  state,
  offset,
  onOffset,
  selected,
  onSelect,
  onSweepFinished,
}: {
  state: ReadableState<Page<CatalogFacetBatch>>;
  offset: number;
  onOffset: (offset: number) => void;
  selected: number | null;
  onSelect: (id: number) => void;
  onSweepFinished: () => void;
}) {
  const { pollTask } = useTaskPoll();
  const [queueing, setQueueing] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function preview() {
    setQueueing(true);
    setMessage(null);
    try {
      const { task_id } = await previewCatalogSweep();
      toast.success(
        "Sweep queued: its preview batch appears here when it finishes",
      );
      pollTask(
        task_id,
        () => {
          toast.success("Sweep finished: open the new batch to review it");
          onSweepFinished();
        },
        (error) => {
          toast.error(`Sweep failed${error ? `: ${error}` : ""}`);
          onSweepFinished();
        },
        3000,
        SWEEP_TIMEOUT_MS,
      );
    } catch (error) {
      const text = apiErrorText(error, "The sweep could not start");
      setMessage(text);
      toast.error(text);
    } finally {
      setQueueing(false);
    }
  }

  return (
    <OpsPanel
      title="Sweeps and batches"
      description="A sweep previews what the catalog would add, change and remove across the library. Nothing changes until you apply its batch."
      action={
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={state.refetch}
          >
            Refresh batches
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={queueing}
            onClick={() => void preview()}
          >
            Preview sweep
          </Button>
        </div>
      }
    >
      <div className="space-y-3">
        {message ? (
          <p role="alert" className={NOTICE_CLASS}>
            {message}
          </p>
        ) : null}
        <ReadState state={state} label="batches">
          {(batches) =>
            batches.items.length ? (
              <>
                <ul className="m-0 list-none divide-y divide-border-quiet p-0">
                  {batches.items.map((batch) => (
                    <BatchRow
                      key={batch.id}
                      batch={batch}
                      selected={batch.id === selected}
                      onOpen={() => onSelect(batch.id)}
                    />
                  ))}
                </ul>
                <Pager
                  label="Batches"
                  offset={offset}
                  hasMore={batches.has_more}
                  onOffset={onOffset}
                />
              </>
            ) : (
              <EmptyNote>
                No batches yet. Preview a sweep to see what the catalog would
                change.
              </EmptyNote>
            )
          }
        </ReadState>
      </div>
    </OpsPanel>
  );
}
