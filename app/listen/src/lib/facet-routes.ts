export type FacetPageKind = "genre" | "scene" | "label";

const FACET_PAGE_SEGMENT: Record<FacetPageKind, string> = {
  genre: "genres",
  scene: "scenes",
  label: "labels",
};

export function facetPagePath(kind: FacetPageKind, slug: string): string {
  return `/${FACET_PAGE_SEGMENT[kind]}/${encodeURIComponent(slug)}`;
}
