export type FacetPageKind = "genre" | "scene" | "label";

const FACET_PAGE_SEGMENT: Record<FacetPageKind, string> = {
  genre: "genres",
  scene: "scenes",
  label: "labels",
};

export function facetPagePath(kind: FacetPageKind, slug: string): string {
  return `/${FACET_PAGE_SEGMENT[kind]}/${encodeURIComponent(slug)}`;
}

const FACET_PAGE_PATTERN = new RegExp(
  `^/(?:${Object.values(FACET_PAGE_SEGMENT).join("|")})/[^/]+/?$`,
);

/** True for a genre, scene or label page path (`/genres/:slug`, ...). */
export function isFacetPagePath(pathname: string): boolean {
  return FACET_PAGE_PATTERN.test(pathname);
}
