import type { GenreFacetProfileItem } from "@crate/ui/domain/genres/FacetPill";

export type Facet = GenreFacetProfileItem;
export type FacetAssignment = Facet & {
  provenance:
    | "legacy"
    | "manual"
    | "ai_inference"
    | "hybrid_tag"
    | "hybrid_mapping"
    | "catalog";
  provenance_model: string | null;
  confidence: string | null;
  rationale: string | null;
  source_reference: string | null;
  aliases?: { slug: string; name: string }[];
};
export type FacetValue = Facet & {
  artist_count: number;
  hybrid_count: number;
  aliases?: { slug: string; name: string }[];
};
export type FacetSource = {
  slug: string;
  name: string;
  kind: "artist" | "hybrid";
  artist_id: number | null;
  artist_slug: string | null;
  canonical_slug: string | null;
  canonical_name: string | null;
  facets: FacetAssignment[];
  revision: string;
};
export type Page<T> = { items: T[]; next_offset: number | null };
export type SourcePage = Page<FacetSource>;
export type InventoryPage = Page<FacetValue> & { dimensions: string[] };
export type DuplicatePair = {
  dimension: string;
  left: FacetValue;
  right: FacetValue;
  similarity: number;
};
export type DuplicatePage = { items: DuplicatePair[] };

export const FACET_INVENTORY = "/api/genres/taxonomy/facets";
export const FACET_SOURCES = "/api/genres/taxonomy/facet-sources";
export const FACET_DUPLICATES = "/api/genres/taxonomy/facet-duplicates";
export const facetKey = (facet: Facet) => `${facet.dimension}:${facet.slug}`;
/** Stable identity of one approved assignment of a facet value to a source. */
export const assignmentKey = (facet: FacetAssignment) =>
  `${facetKey(facet)}:${facet.provenance}:${facet.source_reference ?? ""}`;
export const sourceKey = (source: FacetSource) =>
  source.kind === "artist"
    ? `artist:${source.artist_id ?? source.slug}`
    : `${source.kind}:${source.slug}`;
