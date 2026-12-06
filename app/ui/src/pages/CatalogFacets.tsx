import { useState, type ReactNode } from "react";
import { toast } from "sonner";

import { LoadingState } from "@crate/ui/domain/states/LoadingState";
import { ErrorState } from "@crate/ui/primitives/ErrorState";
import { FilterChip } from "@crate/ui/primitives/FilterChip";
import { FormField } from "@crate/ui/primitives/FormField";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Button } from "@crate/ui/shadcn/button";
import { Input } from "@crate/ui/shadcn/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@crate/ui/shadcn/table";

import {
  OpsPageHero,
  OpsPanel,
  OpsStatTile,
} from "@/components/admin/ops-surfaces";
import { AdminSelect } from "@/components/ui/AdminSelect";
import { useAuth } from "@/contexts/AuthContext";
import { useApi } from "@/hooks/use-api";
import { useTaskPoll } from "@/hooks/use-task-poll";
import { apiErrorText } from "@/lib/agent-plan-presentation";
import {
  CATALOG_FACET_CHANGE_ACTIONS,
  CATALOG_FACET_REVIEW_STATUSES,
  CATALOG_FACET_TRIGGERS,
  CATALOG_FACETS_PAGE_SIZE,
  CATALOG_FACETS_POLICY_CAPABILITY,
  FACET_CONFIDENCES,
  FACET_DIMENSIONS,
  apiErrorStatus,
  applyCatalogBatch,
  catalogFacetsUrls,
  clearCatalogFacetRejection,
  previewCatalogSweep,
  undoCatalogBatch,
  updateCatalogFacetPolicy,
  type CatalogFacetBatch,
  type CatalogFacetBatchDetail,
  type CatalogFacetPolicy,
  type CatalogFacetPolicyMode,
  type CatalogFacetPolicyUpdate,
  type CatalogFacetReviewItem,
  type CatalogFacetReviewStatus,
  type CatalogFacetTrigger,
  type CatalogFacetsStatus,
  type FacetConfidence,
  type FacetDimension,
  type NestedCounts,
  type Page,
} from "@/lib/catalog-facets";
import { formatNumber, timeAgo } from "@/lib/utils";

/** A full sweep can take long on a large library (the task limit is 1 h). */
const SWEEP_TIMEOUT_MS = 60 * 60 * 1000;

const REVIEW_STATUS_LABEL: Record<CatalogFacetReviewStatus, string> = {
  mismatch: "Mismatch",
  not_found: "Not found",
  pending: "Pending",
  error: "Error",
};
const REVIEW_STATUS_HINT: Record<CatalogFacetReviewStatus, string> = {
  mismatch:
    "The catalog knows the MBID under another name: nothing was applied.",
  not_found: "The catalog does not know these artists.",
  pending: "The lookup waits for a retry.",
  error: "The lookup failed.",
};
const TRIGGER_LABEL: Record<CatalogFacetTrigger, string> = {
  sweep: "Library sweep",
  refresh: "Daily refresh",
  enrichment: "Artist enrichment",
};
// The policy keeps a `sweep` mode, but nothing reads it: the sweep button
// always previews. Only the triggers whose mode is used are offered.
const MODE_TRIGGERS = CATALOG_FACET_TRIGGERS.filter(
  (trigger) => trigger !== "sweep",
);
const CONFIDENCE_OPTIONS = FACET_CONFIDENCES.map((value) => ({
  value,
  label: value,
}));
const MODE_OPTIONS = [
  { value: "auto", label: "auto" },
  { value: "review", label: "review" },
];
const DIMENSION_OPTIONS = FACET_DIMENSIONS.map((value) => ({
  value,
  label: value,
}));

function formatTime(value: string | null | undefined): string {
  return value ? timeAgo(value) : "never";
}

function countOf(counts: NestedCounts, dimension: string, key: string) {
  return counts[dimension]?.[key] ?? 0;
}

/** A preview a newer sweep replaced is closed as `failed` with this reason. */
function isSuperseded(batch: CatalogFacetBatch): boolean {
  return batch.status === "failed" && batch.summary?.reason === "superseded";
}

function batchStatusLabel(batch: CatalogFacetBatch): string {
  return isSuperseded(batch) ? "superseded" : batch.status;
}

function totalChanges(counts: NestedCounts): number {
  return Object.values(counts).reduce(
    (sum, byAction) =>
      sum + Object.values(byAction).reduce((inner, value) => inner + value, 0),
    0,
  );
}

function ReadState<T>({
  state,
  label,
  children,
}: {
  state: {
    data: T | null;
    loading: boolean;
    error: string | null;
    refetch: () => void;
  };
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

function Pager({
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

function StatusPanel({
  state,
}: {
  state: ReturnType<typeof useApi<CatalogFacetsStatus>>;
}) {
  return (
    <OpsPanel title="Status">
      <ReadState state={state} label="catalog status">
        {(status) => (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <OpsStatTile
                label="Catalog"
                value={
                  !status.configured
                    ? "Not configured"
                    : status.reachable
                      ? "Reachable"
                      : "Unreachable"
                }
                tone={
                  status.configured && status.reachable ? "success" : "warning"
                }
              />
              <OpsStatTile
                label="Catalog version"
                value={status.catalog_version ?? "unknown"}
              />
              <OpsStatTile
                label="Last refresh"
                value={formatTime(status.last_refresh)}
              />
              <OpsStatTile
                label="Pending"
                value={formatNumber(status.pending)}
              />
              <OpsStatTile
                label="Mismatches"
                value={formatNumber(status.mismatches)}
                tone={status.mismatches ? "warning" : "default"}
              />
              <OpsStatTile
                label="Not found"
                value={formatNumber(status.not_found)}
              />
              <OpsStatTile
                label="Errors"
                value={formatNumber(status.errors)}
                tone={status.errors ? "warning" : "default"}
              />
            </div>
            <Table aria-label="Stored catalog facets by confidence">
              <TableHeader>
                <TableRow>
                  <TableHead scope="col">Dimension</TableHead>
                  {FACET_CONFIDENCES.map((confidence) => (
                    <TableHead key={confidence} scope="col">
                      {confidence}
                    </TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {FACET_DIMENSIONS.map((dimension) => (
                  <TableRow key={dimension}>
                    <TableHead scope="row">{dimension}</TableHead>
                    {FACET_CONFIDENCES.map((confidence) => (
                      <TableCell key={confidence} className="tabular-nums">
                        {formatNumber(
                          countOf(status.counts, dimension, confidence),
                        )}
                      </TableCell>
                    ))}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <p className="m-0 text-xs text-text-muted">
              Low values are stored inactive: they are only shown in review.
            </p>
          </div>
        )}
      </ReadState>
    </OpsPanel>
  );
}

function PolicyPanel({ onSaved }: { onSaved: () => void }) {
  const state = useApi<CatalogFacetPolicy>(catalogFacetsUrls.policy);
  const [saved, setSaved] = useState<CatalogFacetPolicy | null>(null);
  const [saving, setSaving] = useState(false);
  const policy = saved ?? state.data;

  async function save(update: CatalogFacetPolicyUpdate) {
    setSaving(true);
    try {
      const result = await updateCatalogFacetPolicy(update);
      setSaved({ min_confidence: result.min_confidence, modes: result.modes });
      toast.success(
        result.change
          ? `Policy saved: ${result.change.turned_active} facets shown, ${result.change.turned_inactive} hidden`
          : "Policy saved",
      );
      onSaved();
    } catch (error) {
      toast.error(apiErrorText(error, "The policy could not be saved"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <OpsPanel
      title="Policy"
      description="Catalog values below the minimum confidence are kept but not shown. In review mode a trigger leaves a batch to apply here; in auto mode it applies at once."
    >
      {policy ? (
        <div className="grid gap-6 md:grid-cols-2">
          <div className="space-y-3">
            <MonoLabel as="h3">Minimum confidence</MonoLabel>
            {FACET_DIMENSIONS.map((dimension) => (
              <div
                key={dimension}
                className="flex items-center justify-between gap-3"
              >
                <span className="text-sm text-text-primary">{dimension}</span>
                <AdminSelect
                  value={policy.min_confidence[dimension] ?? "medium"}
                  onChange={(value) => {
                    const confidence = FACET_CONFIDENCES.find(
                      (item) => item === value,
                    );
                    if (confidence)
                      void save({
                        min_confidence: { [dimension]: confidence } as Partial<
                          Record<FacetDimension, FacetConfidence>
                        >,
                      });
                  }}
                  options={CONFIDENCE_OPTIONS}
                  placeholder="Confidence"
                  ariaLabel={`Minimum confidence for ${dimension}`}
                  allowClear={false}
                  disabled={saving}
                />
              </div>
            ))}
          </div>
          <div className="space-y-3">
            <MonoLabel as="h3">Mode by trigger</MonoLabel>
            {MODE_TRIGGERS.map((trigger) => (
              <div
                key={trigger}
                className="flex items-center justify-between gap-3"
              >
                <span className="text-sm text-text-primary">
                  {TRIGGER_LABEL[trigger]}
                </span>
                <AdminSelect
                  value={policy.modes[trigger] ?? "review"}
                  onChange={(value) => {
                    if (value === "auto" || value === "review")
                      void save({
                        modes: { [trigger]: value } as Partial<
                          Record<CatalogFacetTrigger, CatalogFacetPolicyMode>
                        >,
                      });
                  }}
                  options={MODE_OPTIONS}
                  placeholder="Mode"
                  ariaLabel={`Mode for ${TRIGGER_LABEL[trigger]}`}
                  allowClear={false}
                  disabled={saving}
                />
              </div>
            ))}
          </div>
        </div>
      ) : (
        <ReadState state={state} label="policy">
          {() => null}
        </ReadState>
      )}
    </OpsPanel>
  );
}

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
    <li className="flex flex-wrap items-center justify-between gap-3 py-3">
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <MonoLabel as="span" tone="accent">
          #{batch.id}
        </MonoLabel>
        <InfoBadge>{batch.kind}</InfoBadge>
        <InfoBadge tone={batch.status === "previewed" ? "warning" : "neutral"}>
          {batchStatusLabel(batch)}
        </InfoBadge>
        <span className="text-sm text-text-secondary">
          {batch.kind === "policy"
            ? "policy change"
            : `${formatNumber(totalChanges(batch.counts))} changes`}
        </span>
        <MonoLabel as="span">
          {batch.catalog_version || "no version"} ·{" "}
          {formatTime(batch.created_at)}
        </MonoLabel>
      </div>
      <Button
        type="button"
        variant={selected ? "secondary" : "outline"}
        size="sm"
        aria-label={`Open batch ${batch.id}`}
        onClick={onOpen}
      >
        Open
      </Button>
    </li>
  );
}

function SweepsPanel({
  state,
  offset,
  onOffset,
  selected,
  onSelect,
  onSweepFinished,
}: {
  state: ReturnType<typeof useApi<Page<CatalogFacetBatch>>>;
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
          <p
            role="alert"
            className="m-0 rounded-md border border-state-warning/25 bg-state-warning/5 p-3 text-sm text-state-warning-text"
          >
            {message}
          </p>
        ) : null}
        <ReadState state={state} label="batches">
          {(batches) =>
            batches.items.length ? (
              <>
                <ul className="divide-y divide-border-quiet">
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
              <p className="m-0 text-sm text-text-muted">No batches yet.</p>
            )
          }
        </ReadState>
      </div>
    </OpsPanel>
  );
}

function changeName(value: Record<string, unknown> | null): string {
  const name = value?.name;
  return typeof name === "string" ? name : "";
}

function BatchDetailPanel({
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
  const actions = batch ? (
    <div className="flex flex-wrap items-center gap-2">
      {batch.kind !== "policy" && batch.status === "previewed" ? (
        <Button
          type="button"
          size="sm"
          disabled={busy}
          onClick={() => void run("apply")}
        >
          Apply batch {batchId}
        </Button>
      ) : null}
      {batch.kind !== "policy" && batch.status === "applied" ? (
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
      <Button type="button" variant="ghost" size="sm" onClick={onClose}>
        Close batch
      </Button>
    </div>
  ) : null;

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
              <p
                role="alert"
                className="m-0 rounded-md border border-state-warning/25 bg-state-warning/5 p-3 text-sm text-state-warning-text"
              >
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
              <Table aria-label="Changes by dimension">
                <TableHeader>
                  <TableRow>
                    <TableHead scope="col">Dimension</TableHead>
                    {CATALOG_FACET_CHANGE_ACTIONS.map((action) => (
                      <TableHead key={action} scope="col">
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
                        <TableCell key={action} className="tabular-nums">
                          {formatNumber(
                            countOf(current.counts, dimension, action),
                          )}
                        </TableCell>
                      ))}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
            {changes.items.length ? (
              <ul className="divide-y divide-border-quiet">
                {changes.items.map((change) => (
                  <li
                    key={`${change.artist_id}:${change.dimension}:${change.slug}`}
                    className="flex flex-wrap items-baseline gap-2 py-2 text-sm"
                  >
                    <InfoBadge>{change.action}</InfoBadge>
                    <span className="text-text-primary">
                      {change.artist_name ??
                        `Deleted artist ${change.artist_id}`}
                    </span>
                    <MonoLabel as="span" tone="accent">
                      {change.dimension}
                    </MonoLabel>
                    <span className="text-text-secondary">
                      {changeName(change.before) || "—"} →{" "}
                      {changeName(change.after) || "—"}
                    </span>
                  </li>
                ))}
              </ul>
            ) : current.kind !== "policy" ? (
              <p className="m-0 text-sm text-text-muted">
                No changes recorded.
              </p>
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

function ReviewPanel() {
  const [status, setStatus] = useState<CatalogFacetReviewStatus>("mismatch");
  const [offset, setOffset] = useState(0);
  const state = useApi<Page<CatalogFacetReviewItem>>(
    catalogFacetsUrls.review(status, offset),
  );
  return (
    <OpsPanel
      title="Review"
      description="Artists whose catalog lookup applied nothing."
    >
      <div className="space-y-3">
        <div
          role="group"
          aria-label="Review status"
          className="flex flex-wrap gap-2"
        >
          {CATALOG_FACET_REVIEW_STATUSES.map((item) => (
            <FilterChip
              key={item}
              active={item === status}
              onClick={() => {
                setStatus(item);
                setOffset(0);
              }}
            >
              {REVIEW_STATUS_LABEL[item]}
            </FilterChip>
          ))}
        </div>
        <p className="m-0 text-xs text-text-muted">
          {REVIEW_STATUS_HINT[status]}
        </p>
        <ReadState state={state} label="review list">
          {(review) =>
            review.items.length ? (
              <>
                <Table aria-label="Artists to review">
                  <TableHeader>
                    <TableRow>
                      <TableHead scope="col">Artist</TableHead>
                      <TableHead scope="col">MBID</TableHead>
                      <TableHead scope="col">Catalog</TableHead>
                      <TableHead scope="col">Error</TableHead>
                      <TableHead scope="col">Checked</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {review.items.map((item) => (
                      <TableRow key={item.artist_id}>
                        <TableCell className="text-text-primary">
                          {item.name}
                        </TableCell>
                        <TableCell className="break-all font-mono text-xs">
                          {item.mbid ?? "—"}
                        </TableCell>
                        <TableCell className="font-mono text-xs">
                          {item.catalog_version ?? "—"}
                        </TableCell>
                        <TableCell className="font-mono text-xs">
                          {item.error_code ?? "—"}
                        </TableCell>
                        <TableCell className="font-mono text-xs">
                          {formatTime(item.checked_at)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                <Pager
                  label="Review"
                  offset={offset}
                  hasMore={review.has_more}
                  onOffset={setOffset}
                />
              </>
            ) : (
              <p className="m-0 text-sm text-text-muted">
                No artists with this status.
              </p>
            )
          }
        </ReadState>
      </div>
    </OpsPanel>
  );
}

function RejectionsPanel() {
  const [artistId, setArtistId] = useState("");
  const [dimension, setDimension] = useState("");
  const [slug, setSlug] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const id = Number(artistId);
  const chosen = FACET_DIMENSIONS.find((item) => item === dimension);
  const ready = Number.isInteger(id) && id > 0 && !!chosen && !!slug.trim();

  async function clear() {
    if (!ready || !chosen) return;
    setBusy(true);
    setMessage(null);
    const value = slug.trim();
    try {
      await clearCatalogFacetRejection({
        artist_id: id,
        dimension: chosen,
        slug: value,
      });
      toast.success(
        `Rejection undone: the catalog may offer ${chosen} ${value} again`,
      );
      setSlug("");
    } catch (error) {
      setMessage(
        apiErrorStatus(error) === 404
          ? "No rejection matches that artist, dimension and slug."
          : apiErrorText(error, "The rejection could not be undone"),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <OpsPanel
      title="Rejections"
      description="A catalog value a curator removed while reviewing an artist is rejected for good: sweeps and reviews leave it out. Undo a rejection to let the catalog offer it again."
    >
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          void clear();
        }}
      >
        <FormField label="Artist ID">
          <Input
            type="number"
            min={1}
            inputMode="numeric"
            value={artistId}
            onChange={(event) => setArtistId(event.target.value)}
            className="w-32"
          />
        </FormField>
        <FormField label="Dimension">
          {(control) => (
            <AdminSelect
              {...control}
              value={dimension}
              onChange={setDimension}
              options={DIMENSION_OPTIONS}
              placeholder="Dimension"
              allowClear={false}
            />
          )}
        </FormField>
        <FormField label="Slug">
          <Input
            value={slug}
            maxLength={200}
            onChange={(event) => setSlug(event.target.value)}
            className="w-56"
          />
        </FormField>
        <Button type="submit" variant="outline" disabled={!ready || busy}>
          Undo rejection
        </Button>
      </form>
      {message ? (
        <p role="alert" className="mb-0 mt-3 text-sm text-state-warning-text">
          {message}
        </p>
      ) : null}
    </OpsPanel>
  );
}

export function CatalogFacets() {
  const { hasCapability } = useAuth();
  const canManagePolicy = hasCapability(CATALOG_FACETS_POLICY_CAPABILITY);
  const status = useApi<CatalogFacetsStatus>(catalogFacetsUrls.status);
  const [batchOffset, setBatchOffset] = useState(0);
  const batches = useApi<Page<CatalogFacetBatch>>(
    catalogFacetsUrls.batches(batchOffset),
  );
  const [selected, setSelected] = useState<number | null>(null);

  function refresh() {
    status.refetch();
    batches.refetch();
  }

  return (
    <main className="space-y-6">
      <OpsPageHero
        title="Catalog facets"
        description="Origin, scene, label and era learned from the music catalog: status, policy, sweeps, batches and review."
      />
      <StatusPanel state={status} />
      <SweepsPanel
        state={batches}
        offset={batchOffset}
        onOffset={setBatchOffset}
        selected={selected}
        onSelect={setSelected}
        onSweepFinished={refresh}
      />
      {selected !== null ? (
        <BatchDetailPanel
          batchId={selected}
          onChanged={refresh}
          onClose={() => setSelected(null)}
        />
      ) : null}
      <ReviewPanel />
      <RejectionsPanel />
      {canManagePolicy ? <PolicyPanel onSaved={status.refetch} /> : null}
    </main>
  );
}
