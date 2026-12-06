import { useState } from "react";
import { Loader2 } from "@crate/ui/icons";
import { Checkbox } from "@crate/ui/primitives/Checkbox";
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
import {
  FACET_DIMENSIONS,
  type FacetConfidence,
  type FacetDimension,
} from "@/lib/catalog-facets";
import type { ArtistData } from "./artistPageTypes";

/** An artist holds at most this many approved facets (the API refuses more). */
export const MAX_ARTIST_FACETS = 12;

export type ArtistFacetOrigin = "catalog" | "ai" | "manual";

/** One candidate of an inference result, from the catalog or the AI. */
export interface ArtistFacetProposal {
  type: FacetDimension;
  value: string;
  confidence: FacetConfidence;
  rationale: string;
  /** Missing on results from before the catalog: those are all AI values. */
  origin?: "catalog" | "ai";
  slug?: string;
  sources?: string[];
  /** A catalog value below medium confidence: it does not cover its dimension. */
  low_confidence?: boolean;
  /** An AI label the catalog does not back. */
  unsupported?: boolean;
}

export interface ArtistFacetCatalogValue {
  dimension: FacetDimension;
  slug: string;
  name: string;
  confidence: FacetConfidence;
  sources: string[];
  origin: "catalog";
  low_confidence: boolean;
  role?: string;
  label_mbid?: string;
}

export interface ArtistFacetCatalogBlock {
  available: boolean;
  version: string | null;
  values: ArtistFacetCatalogValue[];
  covered: FacetDimension[];
  missing: FacetDimension[];
}

/** A facet the artist already has (`library_artist_facets`). */
export interface ArtistFacetCuratedValue {
  type: FacetDimension;
  value: string;
  slug?: string;
  confidence: FacetConfidence;
  rationale: string;
  provenance?: string;
  provenance_model?: string | null;
}

export interface ArtistFacetProposalResult {
  facets?: ArtistFacetProposal[];
  /**
   * The facets the artist already has. Approval replaces the whole set, so
   * they are listed (ticked) and kept unless unticked. Missing on results
   * from before this field: those reviews cannot show them.
   */
  curated?: ArtistFacetCuratedValue[];
  summary?: string;
  abstained?: boolean;
  model?: string | null;
  catalog?: ArtistFacetCatalogBlock;
  /** The dimensions the AI refined, when this result is a refinement. */
  refine?: FacetDimension[] | null;
}

/** One value of an approval request. */
export interface ArtistFacetApprovalItem {
  type: FacetDimension;
  value: string;
  confidence: FacetConfidence;
  rationale: string;
  /**
   * `catalog` or `ai` only for a value exactly as the reviewed proposal
   * offered it; the API refuses (422) any other claim.
   */
  origin: ArtistFacetOrigin;
}

interface ManualFacet {
  type: FacetDimension;
  value: string;
}

type FacetRef = Pick<ManualFacet, "type" | "value">;

const ORIGIN_LABEL: Record<ArtistFacetOrigin, string> = {
  catalog: "Catalog",
  ai: "AI",
  manual: "Manual",
};
const ORIGIN_TONE = {
  catalog: "accent",
  ai: "info",
  manual: "neutral",
} as const;

const DIMENSION_OPTIONS = FACET_DIMENSIONS.map((dimension) => ({
  value: dimension,
  label: dimension,
}));

function normalizeValue(value: string): string {
  return value.toLowerCase().split(/\s+/).filter(Boolean).join(" ");
}

function originOf(facet: ArtistFacetProposal): "catalog" | "ai" {
  return facet.origin === "catalog" ? "catalog" : "ai";
}

function facetKey(type: FacetDimension, value: string): string {
  return `${type}:${normalizeValue(value)}`;
}

function isLowCatalog(facet: ArtistFacetProposal): boolean {
  return originOf(facet) === "catalog" && !!facet.low_confidence;
}

function catalogLine(catalog: ArtistFacetCatalogBlock): string {
  if (!catalog.available)
    return "The catalog had no answer for this artist; these values come from AI.";
  const covered = catalog.covered.length
    ? catalog.covered.join(", ")
    : "no dimension";
  const missing = catalog.missing.length
    ? ` Missing: ${catalog.missing.join(", ")}.`
    : "";
  return `Catalog ${catalog.version ?? ""} covers ${covered}.${missing}`;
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
  onApprove: (facets: ArtistFacetApprovalItem[]) => void;
  /** Ask the AI for the given dimensions. Never called without a click. */
  onRefine?: (dimensions: FacetDimension[]) => void;
}) {
  const model = useActionLLMStatus("artists.facets.infer");
  const facets = proposal?.facets ?? [];
  const curated = proposal?.curated ?? [];
  const catalog = proposal?.catalog;
  const proposedKeys = new Set(
    facets.map((facet) => facetKey(facet.type, facet.value)),
  );
  const curatedKeys = new Set(
    curated.map((facet) => facetKey(facet.type, facet.value)),
  );
  // A curated value the proposal also offers is shown once, as that row.
  const curatedOnly = curated.filter(
    (facet) => !proposedKeys.has(facetKey(facet.type, facet.value)),
  );
  const isCurated = (facet: FacetRef) =>
    curatedKeys.has(facetKey(facet.type, facet.value));
  const reviewing = !waiting && !error && proposal !== null;

  // The curator's ticks, by value. A value without a choice starts ticked,
  // except a low-confidence catalog value: one click on Approve must not
  // promote it past the policy into a visible curated facet. Left unticked,
  // a low value is not rejected: it stays a hidden catalog value. A value the
  // artist already has always starts ticked: approving must not drop it.
  const [reviewed, setReviewed] = useState(proposal);
  const [choices, setChoices] = useState<Record<string, boolean>>({});
  const [added, setAdded] = useState<ManualFacet[]>([]);
  const [newDimension, setNewDimension] = useState("");
  const [newValue, setNewValue] = useState("");
  if (reviewed !== proposal) {
    setReviewed(proposal);
    if (proposal?.refine?.length) {
      // A refinement extends the same review: ticks carry over by value and
      // an added value the AI now proposes becomes that proposed row.
      const proposed = new Set(
        facets.map((facet) => facetKey(facet.type, facet.value)),
      );
      const merged = { ...choices };
      for (const facet of added) {
        const key = facetKey(facet.type, facet.value);
        if (proposed.has(key)) merged[key] = true;
      }
      setChoices(merged);
      setAdded(
        added.filter(
          (facet) => !proposed.has(facetKey(facet.type, facet.value)),
        ),
      );
    } else {
      setChoices({});
      setAdded([]);
    }
  }
  const isKept = (facet: ArtistFacetProposal) =>
    choices[facetKey(facet.type, facet.value)] ??
    (isCurated(facet) || !isLowCatalog(facet));
  const isCuratedKept = (facet: FacetRef) =>
    choices[facetKey(facet.type, facet.value)] ?? true;
  const choose = (facet: FacetRef, keep: boolean) =>
    setChoices((current) => ({
      ...current,
      [facetKey(facet.type, facet.value)]: keep,
    }));

  const selection: ArtistFacetApprovalItem[] = [
    ...facets
      .filter((facet) => isKept(facet))
      .map((facet) => ({
        type: facet.type,
        value: facet.value,
        confidence: facet.confidence,
        rationale: facet.rationale,
        origin: originOf(facet),
      })),
    ...curatedOnly
      .filter((facet) => isCuratedKept(facet))
      .map((facet) => ({
        type: facet.type,
        value: facet.value,
        confidence: facet.confidence,
        rationale: facet.rationale ?? "",
        origin: "manual" as const,
      })),
    ...added.map((facet) => ({
      type: facet.type,
      value: facet.value,
      confidence: "high" as const,
      rationale: "",
      origin: "manual" as const,
    })),
  ];
  const overCap = selection.length > MAX_ARTIST_FACETS;
  const hasCatalogValues = facets.some(
    (facet) => originOf(facet) === "catalog",
  );
  const missing = catalog?.available ? catalog.missing : [];
  const canRefine =
    !!onRefine &&
    !!model?.available &&
    missing.length > 0 &&
    !proposal?.refine?.length;

  function addFacet() {
    const value = normalizeValue(newValue);
    const type = FACET_DIMENSIONS.find((item) => item === newDimension);
    if (!type || !value) return;
    const existing = facets.find(
      (facet) => facetKey(facet.type, facet.value) === facetKey(type, value),
    );
    const existingCurated = curatedOnly.find(
      (facet) => facetKey(facet.type, facet.value) === facetKey(type, value),
    );
    if (existing) {
      // Proposed already: keep it, with the origin the proposal gave it.
      choose(existing, true);
    } else if (existingCurated) {
      // The artist has it already: keep it as it was curated.
      choose(existingCurated, true);
    } else if (
      !added.some((facet) => facet.type === type && facet.value === value)
    ) {
      setAdded((current) => [...current, { type, value }]);
    }
    setNewValue("");
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="md">
        <DialogHeader>
          <DialogTitle className="font-display">
            Review facets for {artist.name}
          </DialogTitle>
          <DialogDescription>
            Approval saves the ticked values as this artist&apos;s facets, up to{" "}
            {MAX_ARTIST_FACETS}. Facets it already has are listed and kept
            unless you untick them.
          </DialogDescription>
        </DialogHeader>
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
                : "Asking the catalog first, then the model if needed. This can take up to 3 minutes."}
            </p>
            <p className="m-0 text-xs text-text-muted">
              You can close this dialog; Crate will let you know when the
              proposal is ready.
            </p>
          </div>
        ) : null}
        {error && !waiting ? (
          <div
            role="alert"
            className="rounded-md border border-state-warning/25 bg-state-warning/5 p-4 text-sm text-state-warning-text"
          >
            {error}
          </div>
        ) : null}
        {reviewing ? (
          <div className="space-y-4 py-2" data-testid="artist-facet-proposal">
            {approveError ? (
              <div
                role="alert"
                className="rounded-md border border-state-warning/25 bg-state-warning/5 p-4 text-sm text-state-warning-text"
              >
                {approveError}
              </div>
            ) : null}
            {proposal?.summary ? (
              <p className="text-sm text-text-secondary">{proposal.summary}</p>
            ) : null}
            {catalog ? (
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="m-0 text-sm text-text-secondary">
                  {catalogLine(catalog)}
                </p>
                {canRefine ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={saving}
                    onClick={() => onRefine?.(missing)}
                  >
                    Refine with AI
                  </Button>
                ) : null}
              </div>
            ) : null}
            {hasCatalogValues ? (
              <p className="m-0 text-xs text-text-muted">
                Unticking a catalog value of medium or high confidence rejects
                it: the catalog will not offer it again for this artist.
              </p>
            ) : null}
            {facets.length || curatedOnly.length || added.length ? (
              <ul className="divide-y divide-border-quiet">
                {facets.map((facet) => {
                  const origin = originOf(facet);
                  const kept = isKept(facet);
                  const low = isLowCatalog(facet);
                  return (
                    <li
                      key={`${facet.type}:${facet.value}`}
                      aria-label={`${facet.type} ${facet.value}`}
                      className="flex items-start gap-3 py-3 first:pt-0"
                    >
                      <Checkbox
                        aria-label={`Keep ${facet.type} ${facet.value}`}
                        checked={kept}
                        disabled={saving}
                        onCheckedChange={(checked) =>
                          choose(facet, checked === true)
                        }
                        className="mt-0.5 shrink-0"
                      />
                      <MonoLabel tone="accent" className="w-14 shrink-0">
                        {facet.type}
                      </MonoLabel>
                      <div className="min-w-0 space-y-1">
                        <p className="m-0 text-sm font-medium text-text-primary">
                          {facet.value}
                        </p>
                        <div className="flex flex-wrap items-center gap-2 text-xs text-text-muted">
                          <InfoBadge tone={ORIGIN_TONE[origin]}>
                            {ORIGIN_LABEL[origin]}
                          </InfoBadge>
                          {isCurated(facet) ? (
                            <InfoBadge tone="neutral">Curated</InfoBadge>
                          ) : null}
                          {facet.unsupported ? (
                            <InfoBadge tone="warning">Unsupported</InfoBadge>
                          ) : null}
                          <span>{facet.confidence} confidence</span>
                          {facet.sources?.length ? (
                            <span className="font-mono">
                              {facet.sources.join(" · ")}
                            </span>
                          ) : null}
                        </div>
                        {low ? (
                          <p className="m-0 text-xs text-state-warning-text">
                            Low confidence: it does not cover {facet.type}. Left
                            unticked it stays a hidden catalog value and may be
                            offered again; ticked it becomes a visible curated
                            facet.
                          </p>
                        ) : null}
                        {facet.unsupported ? (
                          <p className="m-0 text-xs text-state-warning-text">
                            The catalog does not back this {facet.type}.
                          </p>
                        ) : null}
                        {origin === "ai" && facet.rationale ? (
                          <p className="m-0 text-xs text-text-muted">
                            {facet.rationale}
                          </p>
                        ) : null}
                        {origin === "catalog" && !kept && !low ? (
                          <p className="m-0 text-xs text-state-warning-text">
                            Will be rejected: the catalog will not offer it
                            again.
                          </p>
                        ) : null}
                        {isCurated(facet) && !kept ? (
                          <p className="m-0 text-xs text-state-warning-text">
                            Will be removed from this artist.
                          </p>
                        ) : null}
                      </div>
                    </li>
                  );
                })}
                {curatedOnly.map((facet) => {
                  const kept = isCuratedKept(facet);
                  return (
                    <li
                      key={`curated:${facet.type}:${facet.value}`}
                      aria-label={`${facet.type} ${facet.value}`}
                      className="flex items-start gap-3 py-3 first:pt-0"
                    >
                      <Checkbox
                        aria-label={`Keep ${facet.type} ${facet.value}`}
                        checked={kept}
                        disabled={saving}
                        onCheckedChange={(checked) =>
                          choose(facet, checked === true)
                        }
                        className="mt-0.5 shrink-0"
                      />
                      <MonoLabel tone="accent" className="w-14 shrink-0">
                        {facet.type}
                      </MonoLabel>
                      <div className="min-w-0 space-y-1">
                        <p className="m-0 text-sm font-medium text-text-primary">
                          {facet.value}
                        </p>
                        <div className="flex flex-wrap items-center gap-2 text-xs text-text-muted">
                          <InfoBadge tone="neutral">Curated</InfoBadge>
                          <span>{facet.confidence} confidence</span>
                        </div>
                        {kept ? null : (
                          <p className="m-0 text-xs text-state-warning-text">
                            Will be removed from this artist.
                          </p>
                        )}
                      </div>
                    </li>
                  );
                })}
                {added.map((facet) => (
                  <li
                    key={`manual:${facet.type}:${facet.value}`}
                    aria-label={`${facet.type} ${facet.value}`}
                    className="flex items-start gap-3 py-3 first:pt-0"
                  >
                    <Checkbox
                      aria-label={`Keep ${facet.type} ${facet.value}`}
                      checked
                      disabled={saving}
                      onCheckedChange={() =>
                        setAdded((current) =>
                          current.filter((item) => item !== facet),
                        )
                      }
                      className="mt-0.5 shrink-0"
                    />
                    <MonoLabel tone="accent" className="w-14 shrink-0">
                      {facet.type}
                    </MonoLabel>
                    <div className="min-w-0 space-y-1">
                      <p className="m-0 text-sm font-medium text-text-primary">
                        {facet.value}
                      </p>
                      <InfoBadge tone={ORIGIN_TONE.manual}>
                        {ORIGIN_LABEL.manual}
                      </InfoBadge>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-text-muted">
                No facets had enough support for a proposal.
              </p>
            )}
            <div className="flex flex-wrap items-end gap-2">
              <AdminSelect
                value={newDimension}
                onChange={setNewDimension}
                options={DIMENSION_OPTIONS}
                placeholder="Dimension"
                ariaLabel="New facet dimension"
                allowClear={false}
                disabled={saving}
              />
              <Input
                aria-label="New facet value"
                placeholder="Value"
                maxLength={100}
                value={newValue}
                disabled={saving}
                onChange={(event) => setNewValue(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    addFacet();
                  }
                }}
                className="min-w-0 flex-1"
              />
              <Button
                type="button"
                variant="outline"
                disabled={saving || !newDimension || !normalizeValue(newValue)}
                onClick={addFacet}
              >
                Add facet
              </Button>
            </div>
            {overCap ? (
              <p className="m-0 text-sm text-state-warning-text">
                An artist holds at most {MAX_ARTIST_FACETS} facets:{" "}
                {selection.length} ticked.
              </p>
            ) : (
              <MonoLabel as="p" className="m-0">
                {selection.length} of {MAX_ARTIST_FACETS} ticked
              </MonoLabel>
            )}
          </div>
        ) : null}
        <DialogFooter>
          <Button
            variant="outline"
            onClick={() => onOpenChange(false)}
            disabled={saving}
          >
            Close
          </Button>
          {reviewing ? (
            <Button
              onClick={() => onApprove(selection)}
              disabled={saving || overCap || selection.length === 0}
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
