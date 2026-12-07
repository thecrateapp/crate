import { useState } from "react";
import { DIMENSION_LABEL } from "@/components/crate-brain/artist-facets/shared";
import {
  FACET_DIMENSIONS,
  type FacetConfidence,
  type FacetDimension,
} from "@/lib/catalog-facets";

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
   * they are listed (on) and kept unless turned off. Missing on results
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

/** One value as the review shows it; display only, never sent as is. */
export interface FacetReviewRow {
  key: string;
  type: FacetDimension;
  value: string;
  /** Proposed by the catalog or AI, already on the artist, or typed here. */
  kind: "proposed" | "curated" | "added";
  origin: ArtistFacetOrigin;
  confidence: FacetConfidence | null;
  sources: string[];
  /** The AI's reason, shown for AI values only. */
  rationale: string | null;
  /**
   * A catalog value of low confidence. It starts off unless the artist has
   * it already.
   */
  low: boolean;
  unsupported: boolean;
  /** The artist has this value today. */
  onArtist: boolean;
  kept: boolean;
}

export interface FacetReviewGroup {
  id: "curated" | FacetDimension;
  title: string;
  rows: FacetReviewRow[];
}

export { DIMENSION_LABEL };

export function normalizeFacetValue(value: string): string {
  return value.toLowerCase().split(/\s+/).filter(Boolean).join(" ");
}

function originOf(facet: ArtistFacetProposal): "catalog" | "ai" {
  return facet.origin === "catalog" ? "catalog" : "ai";
}

function facetKey(type: FacetDimension, value: string): string {
  return `${type}:${normalizeFacetValue(value)}`;
}

function isLowCatalog(facet: ArtistFacetProposal): boolean {
  return originOf(facet) === "catalog" && !!facet.low_confidence;
}

export function catalogCoverageLine(catalog: ArtistFacetCatalogBlock): string {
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

/**
 * The curator's choices over one proposal. The approval payload keeps the
 * proposal's order (proposed, then curated only, then added) whatever the
 * display grouping is.
 */
export function useArtistFacetReview(
  proposal: ArtistFacetProposalResult | null,
) {
  const facets = proposal?.facets ?? [];
  const curated = proposal?.curated ?? [];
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
  const isCurated = (facet: ManualFacet) =>
    curatedKeys.has(facetKey(facet.type, facet.value));

  // The curator's choices, by value. A value without a choice starts on,
  // except a low-confidence catalog value: one click on Approve must not
  // promote it past the policy into a visible curated facet. Left off, a
  // low value is not rejected: it stays in the catalog, shown only if the
  // policy accepts low confidence. A value the
  // artist already has always starts on: approving must not drop it.
  const [reviewed, setReviewed] = useState(proposal);
  const [choices, setChoices] = useState<Record<string, boolean>>({});
  const [added, setAdded] = useState<ManualFacet[]>([]);
  if (reviewed !== proposal) {
    setReviewed(proposal);
    if (proposal?.refine?.length) {
      // A refinement extends the same review: choices carry over by value
      // and an added value the AI now proposes becomes that proposed row.
      const merged = { ...choices };
      for (const facet of added) {
        const key = facetKey(facet.type, facet.value);
        if (proposedKeys.has(key)) merged[key] = true;
      }
      setChoices(merged);
      setAdded(
        added.filter(
          (facet) => !proposedKeys.has(facetKey(facet.type, facet.value)),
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
  const isCuratedKept = (facet: ManualFacet) =>
    choices[facetKey(facet.type, facet.value)] ?? true;

  function setKept(row: Pick<FacetReviewRow, "type" | "value">, keep: boolean) {
    setChoices((current) => ({
      ...current,
      [facetKey(row.type, row.value)]: keep,
    }));
  }

  function removeAdded(row: Pick<FacetReviewRow, "type" | "value">) {
    setAdded((current) =>
      current.filter(
        (facet) => !(facet.type === row.type && facet.value === row.value),
      ),
    );
  }

  function addFacet(type: FacetDimension, rawValue: string) {
    const value = normalizeFacetValue(rawValue);
    if (!value) return;
    const key = facetKey(type, value);
    const existing = facets.find(
      (facet) => facetKey(facet.type, facet.value) === key,
    );
    const existingCurated = curatedOnly.find(
      (facet) => facetKey(facet.type, facet.value) === key,
    );
    if (existing) {
      // Proposed already: keep it, with the origin the proposal gave it.
      setKept(existing, true);
    } else if (existingCurated) {
      // The artist has it already: keep it as it was curated.
      setKept(existingCurated, true);
    } else if (
      !added.some((facet) => facet.type === type && facet.value === value)
    ) {
      setAdded((current) => [...current, { type, value }]);
    }
  }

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

  const proposedRows: FacetReviewRow[] = facets.map((facet) => {
    const origin = originOf(facet);
    return {
      key: `proposed:${facet.type}:${facet.value}`,
      type: facet.type,
      value: facet.value,
      kind: "proposed",
      origin,
      confidence: facet.confidence,
      sources: facet.sources ?? [],
      rationale: origin === "ai" && facet.rationale ? facet.rationale : null,
      low: isLowCatalog(facet),
      unsupported: !!facet.unsupported,
      onArtist: isCurated(facet),
      kept: isKept(facet),
    };
  });
  const curatedRows: FacetReviewRow[] = curatedOnly.map((facet) => ({
    key: `curated:${facet.type}:${facet.value}`,
    type: facet.type,
    value: facet.value,
    kind: "curated",
    origin: "manual",
    confidence: facet.confidence,
    sources: [],
    rationale: null,
    low: false,
    unsupported: false,
    onArtist: true,
    kept: isCuratedKept(facet),
  }));
  const addedRows: FacetReviewRow[] = added.map((facet) => ({
    key: `added:${facet.type}:${facet.value}`,
    type: facet.type,
    value: facet.value,
    kind: "added",
    origin: "manual",
    confidence: null,
    sources: [],
    rationale: null,
    low: false,
    unsupported: false,
    onArtist: false,
    kept: true,
  }));

  const groups: FacetReviewGroup[] = [
    {
      id: "curated" as const,
      title: "Already on this artist",
      rows: [...proposedRows.filter((row) => row.onArtist), ...curatedRows],
    },
    ...FACET_DIMENSIONS.map((dimension) => ({
      id: dimension,
      title: DIMENSION_LABEL[dimension],
      rows: [
        ...proposedRows.filter(
          (row) => !row.onArtist && row.type === dimension,
        ),
        ...addedRows.filter((row) => row.type === dimension),
      ],
    })),
  ].filter((group) => group.rows.length > 0);

  return {
    groups,
    selection,
    overCap: selection.length > MAX_ARTIST_FACETS,
    hasCatalogValues: facets.some((facet) => originOf(facet) === "catalog"),
    setKept,
    removeAdded,
    addFacet,
  };
}
