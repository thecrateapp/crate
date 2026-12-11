import { useId, useRef, useState, type RefObject } from "react";
import { Loader2 } from "@crate/ui/icons";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Button } from "@crate/ui/shadcn/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@crate/ui/shadcn/dialog";
import { Input } from "@crate/ui/shadcn/input";
import { AdminSelect } from "@/components/ui/AdminSelect";
import { AiThinkingOrb } from "@/components/ui/AiThinkingOrb";
import { useActionLLMStatus } from "@/hooks/use-llm";
import type { EntityKind } from "@/lib/entities-api";
import { ArtistFacetReviewList } from "./ArtistFacetReviewList";
import {
  ARTIST_FACET_DIMENSIONS,
  DIMENSION_LABEL,
  EDITABLE_FACET_DIMENSIONS,
  type ArtistFacetDimension,
  MAX_ARTIST_FACETS,
  catalogCoverageLine,
  normalizeFacetValue,
  useArtistFacetReview,
  type ArtistFacetApprovalItem,
  type ArtistFacetProposalResult,
} from "./artistFacetReview";
import type { ArtistData } from "./artistPageTypes";

export {
  MAX_ARTIST_FACETS,
  type ArtistFacetApprovalItem,
  type ArtistFacetCatalogBlock,
  type ArtistFacetCatalogValue,
  type ArtistFacetCuratedValue,
  type ArtistFacetOrigin,
  type ArtistFacetProposal,
  type ArtistFacetProposalResult,
} from "./artistFacetReview";

const DIMENSION_OPTIONS = EDITABLE_FACET_DIMENSIONS.map((dimension) => ({
  value: dimension,
  label: DIMENSION_LABEL[dimension],
}));

const NOTICE_CLASS =
  "rounded-md border border-state-warning/25 bg-state-warning/5 p-3 text-sm text-state-warning-text";

/** A value of the curator's own: a dimension, a value and Add. */
function AddFacetForm({
  disabled,
  onAdd,
  valueInput,
}: {
  disabled: boolean;
  onAdd: (type: ArtistFacetDimension, value: string) => void;
  valueInput: RefObject<HTMLInputElement | null>;
}) {
  const headingId = useId();
  const [dimension, setDimension] = useState("");
  const [value, setValue] = useState("");
  const type = EDITABLE_FACET_DIMENSIONS.find((item) => item === dimension);
  const ready = !!type && !!normalizeFacetValue(value);
  return (
    <section aria-labelledby={headingId} className="space-y-2">
      <MonoLabel as="h3" tone="accent" id={headingId}>
        Add a facet
      </MonoLabel>
      <form
        className="grid gap-2 sm:grid-cols-[10rem_minmax(0,1fr)_auto]"
        onSubmit={(event) => {
          event.preventDefault();
          if (!type || !ready) return;
          onAdd(type, value);
          setValue("");
        }}
      >
        <AdminSelect
          value={dimension}
          onChange={setDimension}
          options={DIMENSION_OPTIONS}
          placeholder="Dimension"
          ariaLabel="New facet dimension"
          allowClear={false}
          disabled={disabled}
          triggerClassName="w-full max-w-none"
        />
        <Input
          ref={valueInput}
          aria-label="New facet value"
          placeholder="Value"
          maxLength={100}
          value={value}
          disabled={disabled}
          onChange={(event) => setValue(event.target.value)}
          className="min-w-0"
        />
        <Button type="submit" variant="outline" disabled={disabled || !ready}>
          Add facet
        </Button>
      </form>
    </section>
  );
}

function SelectionCount({ count }: { count: number }) {
  const over = count - MAX_ARTIST_FACETS;
  return (
    <div
      role="status"
      aria-live="polite"
      className="order-last flex flex-wrap items-center gap-2 sm:order-first sm:mr-auto"
    >
      <InfoBadge variant="counter" tone={over > 0 ? "warning" : "neutral"}>
        {count} of {MAX_ARTIST_FACETS} selected
      </InfoBadge>
      {over > 0 ? (
        <span className="text-xs text-state-warning-text">
          An artist holds at most {MAX_ARTIST_FACETS}: turn off {over}.
        </span>
      ) : null}
    </div>
  );
}

export function ArtistFacetInferenceDialog({
  open,
  onOpenChange,
  artist,
  proposal,
  waiting = false,
  waitingFor = "inference",
  error = null,
  approveError = null,
  saving,
  onApprove,
  onRefine,
  canCreateEntities = false,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  artist: Pick<ArtistData, "id" | "entity_uid" | "name">;
  proposal: ArtistFacetProposalResult | null;
  /** The inference task is queued or running; the proposal is not ready yet. */
  waiting?: boolean;
  /** What the wait is for: a first inference or an AI refinement. */
  waitingFor?: "inference" | "refinement";
  /** The inference failed; shown in place of the proposal. */
  error?: string | null;
  /** The approval failed; shown above the reviewed values. */
  approveError?: string | null;
  saving: boolean;
  canCreateEntities?: boolean;
  onApprove: (facets: ArtistFacetApprovalItem[], scope?: {
    entity_dimensions?: EntityKind[];
    replace_stored_facets?: boolean;
  }) => void;
  /** Ask the AI for the given dimensions. Never called without a click. */
  onRefine?: (dimensions: ArtistFacetDimension[]) => void;
}) {
  const model = useActionLLMStatus("artists.facets.infer");
  const review = useArtistFacetReview(proposal, canCreateEntities);
  const valueInput = useRef<HTMLInputElement>(null);
  const catalog = proposal?.catalog;
  const reviewing = !waiting && !error && proposal !== null;
  // A catalog with no answer leaves every dimension to the AI.
  const missing: ArtistFacetDimension[] = catalog?.available
    ? catalog.missing
    : [...ARTIST_FACET_DIMENSIONS];
  const canRefine =
    !!onRefine &&
    !!model?.available &&
    missing.length > 0 &&
    !proposal?.refine?.length;
  const { selection, overCap } = review;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="md" className="flex flex-col overflow-hidden">
        <DialogHeader>
          <DialogTitle className="font-display">
            Review facets for {artist.name}
          </DialogTitle>
          <DialogDescription>
            Saving replaces this artist&apos;s facets with the values turned
            on, up to {MAX_ARTIST_FACETS}.
          </DialogDescription>
        </DialogHeader>
        {/* The body scrolls inside the dialog: the cap is the dialog's old 88dvh
            (860px) less the header and footer. */}
        <div className="-ml-1 -mr-3 max-h-[calc(min(88dvh,860px)-14rem)] min-h-0 flex-1 overflow-y-auto pb-1 pl-1 pr-3">
          {waiting ? (
            <div
              data-testid="artist-facet-waiting"
              aria-live="polite"
              className="grid justify-items-center gap-3 py-6 text-center"
            >
              <AiThinkingOrb
                kind="facet-inference"
                size={64}
                label={
                  waitingFor === "refinement"
                    ? `Refining facets for ${artist.name}`
                    : `Inferring facets for ${artist.name}`
                }
              />
              <p className="m-0 text-sm text-text-secondary">
                {waitingFor === "refinement"
                  ? "Refining with the model. This can take up to 3 minutes."
                  : "Reading the catalog. The model runs only if you refine."}
              </p>
              <p className="m-0 text-xs text-text-muted">
                You can close this dialog; Crate will let you know when the
                proposal is ready.
              </p>
            </div>
          ) : null}
          {error && !waiting ? (
            <div role="alert" className={NOTICE_CLASS}>
              {error}
            </div>
          ) : null}
          {reviewing ? (
            <div className="space-y-5" data-testid="artist-facet-proposal">
              {approveError ? (
                <div role="alert" className={NOTICE_CLASS}>
                  {approveError}
                </div>
              ) : null}
              <div className="space-y-2">
                {proposal?.summary ? (
                  <p className="m-0 text-sm text-text-secondary">
                    {proposal.summary}
                  </p>
                ) : null}
                {catalog ? (
                  <div className="flex flex-col items-start gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
                    <p className="m-0 min-w-0 text-sm text-text-secondary">
                      {catalogCoverageLine(catalog)}
                    </p>
                    {canRefine ? (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={saving}
                        onClick={() => onRefine?.(missing)}
                      >
                        {catalog.available ? "Refine with AI" : "Ask AI"}
                      </Button>
                    ) : null}
                  </div>
                ) : null}
                {review.hasCatalogValues ? (
                  <p className="m-0 text-xs text-text-muted">
                    Turning off a medium or high catalog value rejects it for
                    this artist. New low-confidence catalog values start off.
                  </p>
                ) : null}
              </div>
              <ArtistFacetReviewList
                groups={review.groups}
                disabled={saving}
                onKeep={review.setKept}
                onRemove={(row) => {
                  review.removeAdded(row);
                  // The Remove button leaves with its row: keep focus in
                  // the dialog, where the next value would be typed.
                  valueInput.current?.focus();
                }}
              />
              <AddFacetForm
                disabled={saving}
                onAdd={review.addFacet}
                valueInput={valueInput}
              />
            </div>
          ) : null}
        </div>
        <DialogFooter className="sm:items-center">
          {reviewing ? <SelectionCount count={selection.length} /> : null}
          <Button
            variant="outline"
            onClick={() => onOpenChange(false)}
            disabled={saving}
          >
            Close
          </Button>
          {reviewing ? (
            <Button
              onClick={() => {
                if (review.clearedEntities.length || review.clearsStored) {
                  onApprove(selection, {
                    ...(review.clearedEntities.length ? { entity_dimensions: review.clearedEntities } : {}),
                    replace_stored_facets: review.clearsStored || selection.some(
                      (item) => item.type === "origin" || item.type === "era",
                    ),
                  });
                } else {
                  onApprove(selection);
                }
              }}
              disabled={saving || overCap || !review.canApprove}
            >
              {saving ? (
                <Loader2
                  data-admin-ux="artist-infer-facets-loading"
                  className="mr-2 size-4 animate-spin"
                  aria-hidden="true"
                />
              ) : null}
              Approve facets
            </Button>
          ) : null}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
