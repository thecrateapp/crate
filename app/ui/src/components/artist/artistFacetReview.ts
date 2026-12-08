import { useState } from "react";
import type { FacetConfidence, FacetDimension } from "@/lib/catalog-facets";
import type { EntityKind } from "@/lib/entities-api";

export type ArtistFacetDimension = FacetDimension | "scene";
export const ARTIST_FACET_DIMENSIONS = ["origin", "era", "scene", "label"] as const;
export const EDITABLE_FACET_DIMENSIONS = ["origin", "era"] as const;
export const DIMENSION_LABEL: Record<ArtistFacetDimension, string> = {
  origin: "Origin", era: "Era", scene: "Scenes", label: "Labels",
};

type NewEntityProposal = {
  name: string;
  kind?: string | null;
  place?: string | null;
  country?: string | null;
  genre?: string | null;
  first_year?: number | null;
  last_year?: number | null;
  aliases?: string[];
  evidence: string;
};

/** An artist holds at most this many approved facets (the API refuses more). */
export const MAX_ARTIST_FACETS = 12;

export type ArtistFacetOrigin = "catalog" | "ai" | "manual";

/** One candidate of an inference result, from the catalog or the AI. */
export interface ArtistFacetProposal {
  type: ArtistFacetDimension;
  value: string;
  confidence: FacetConfidence;
  rationale: string;
  /** Missing on results from before the catalog: those are all AI values. */
  origin?: "catalog" | "ai";
  slug?: string;
  sources?: string[];
  /** A catalog value below medium confidence: it does not cover its dimension. */
  low_confidence?: boolean;
  unsupported?: boolean;
  entity_slug?: string;
  new_entity?: NewEntityProposal;
}

export interface ArtistFacetCatalogValue {
  dimension: ArtistFacetDimension;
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
  covered: ArtistFacetDimension[];
  missing: ArtistFacetDimension[];
}

/** A facet the artist already has (`library_artist_facets`). */
export interface ArtistFacetCuratedValue {
  type: ArtistFacetDimension;
  value: string;
  slug?: string;
  confidence: FacetConfidence;
  rationale: string;
  provenance?: string;
  provenance_model?: string | null;
}

export interface ArtistFacetProposalResult {
  facets?: ArtistFacetProposal[];
  unsupported?: { type: ArtistFacetDimension; value: string; reason: string }[];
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
  refine?: ArtistFacetDimension[] | null;
}

/** One value of an approval request. */
export interface ArtistFacetApprovalItem {
  type: ArtistFacetDimension;
  value: string;
  confidence: FacetConfidence;
  rationale: string;
  /**
   * `catalog` or `ai` only for a value exactly as the reviewed proposal
   * offered it; the API refuses (422) any other claim.
   */
  origin: ArtistFacetOrigin;
  entity_slug?: string;
  new_entity?: NewEntityProposal;
}

interface ManualFacet {
  type: ArtistFacetDimension;
  value: string;
}

/** One value as the review shows it; display only, never sent as is. */
export interface FacetReviewRow {
  key: string;
  type: ArtistFacetDimension;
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
  reason?: string;
  newEntity?: NewEntityProposal;
  blocked?: boolean;
  /** The artist has this value today. */
  onArtist: boolean;
  kept: boolean;
}

export interface FacetReviewGroup {
  id: "curated" | ArtistFacetDimension;
  title: string;
  rows: FacetReviewRow[];
}

export function normalizeFacetValue(value: string): string {
  return value.toLowerCase().split(/\s+/).filter(Boolean).join(" ");
}

function originOf(facet: ArtistFacetProposal): "catalog" | "ai" {
  return facet.origin === "catalog" ? "catalog" : "ai";
}

function facetKey(type: ArtistFacetDimension, value: string): string {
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
  canCreateEntities: boolean,
) {
  const facets = proposal?.facets?.filter((facet) => !facet.unsupported) ?? [];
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
    (!facet.new_entity || canCreateEntities) &&
    (choices[facetKey(facet.type, facet.value)] ??
      (isCurated(facet) || (!facet.new_entity && !isLowCatalog(facet))));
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

  function addFacet(type: ArtistFacetDimension, rawValue: string) {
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
        ...(facet.entity_slug ? { entity_slug: facet.entity_slug } : {}),
        ...(facet.new_entity ? { new_entity: facet.new_entity } : {}),
      })),
    ...curatedOnly
      .filter((facet) => isCuratedKept(facet))
      .map((facet) => ({
        type: facet.type,
        value: facet.value,
        confidence: facet.confidence,
        rationale: facet.rationale ?? "",
        origin: "manual" as const,
        ...(facet.slug && (facet.type === "scene" || facet.type === "label")
          ? { entity_slug: facet.slug } : {}),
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
      unsupported: false,
      newEntity: facet.new_entity,
      blocked: Boolean(facet.new_entity && !canCreateEntities),
      onArtist: isCurated(facet),
      kept: isKept(facet),
    };
  });
  const unsupportedRows: FacetReviewRow[] = [
    ...(proposal?.unsupported ?? []),
    ...(proposal?.facets ?? []).filter((facet) => facet.unsupported).map((facet) => ({
      type: facet.type, value: facet.value, reason: `The catalog does not back this ${facet.type}.`,
    })),
  ].map((item, index) => ({
    ...item, key: `unsupported:${index}:${item.type}:${item.value}`,
    origin: "ai", kind: "proposed", confidence: null, sources: [], rationale: null,
    low: false, unsupported: true, onArtist: false, kept: false,
  }));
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
    ...ARTIST_FACET_DIMENSIONS.map((dimension) => ({
      id: dimension,
      title: DIMENSION_LABEL[dimension],
      rows: [
        ...proposedRows.filter(
          (row) => !row.onArtist && row.type === dimension,
        ),
        ...unsupportedRows.filter((row) => row.type === dimension),
        ...addedRows.filter((row) => row.type === dimension),
      ],
    })),
  ].filter((group) => group.rows.length > 0);

  const removed = [...proposedRows, ...curatedRows].filter((row) => row.onArtist && !row.kept);
  const cleared = removed.map((row) => row.type).filter(
    (type) => !selection.some((item) => item.type === type),
  );
  const clearedEntities = [...new Set(cleared.filter(
    (type): type is EntityKind => type === "scene" || type === "label",
  ))];
  const clearsStored = cleared.some((type) => type === "origin" || type === "era") &&
    !selection.some((item) => item.type === "origin" || item.type === "era");

  return {
    groups,
    canApprove: selection.length > 0 || removed.length > 0,
    clearedEntities,
    clearsStored,
    selection,
    overCap: selection.length > MAX_ARTIST_FACETS,
    hasCatalogValues: facets.some((facet) => originOf(facet) === "catalog"),
    setKept,
    removeAdded,
    addFacet,
  };
}
