import { useCallback, useState } from "react";

import { useApi } from "@/hooks/use-api";
import type { FacetPageKind } from "@/lib/facet-routes";

import type { FacetArtistFilter, FacetSummary } from "./facet-types";
import {
  facetListeningPath,
  useCanReadOwnListening,
} from "./use-facet-summary";

/** Matches the member page the scene and label routes load (`limit=50`). */
export const FACET_FILTERED_ARTISTS_LIMIT = 50;

/** The filter control shows only when the user has plays in the facet. */
export function showsFacetArtistFilter(summary: FacetSummary | null): boolean {
  return Boolean(summary && summary.plays > 0);
}

/** "New to you" shows only when some artist has never been heard. */
export function showsNewToYou(summary: FacetSummary | null): boolean {
  return Boolean(summary && summary.new_artists > 0);
}

/** The filter the page applies: All whenever the chosen chip is not shown. */
export function effectiveFacetArtistFilter(
  summary: FacetSummary | null,
  filter: FacetArtistFilter,
): FacetArtistFilter {
  if (filter === "all" || !showsFacetArtistFilter(summary)) return "all";
  if (filter === "new" && !showsNewToYou(summary)) return "all";
  return filter;
}

/**
 * The chosen artist filter of one facet page. The choice belongs to the facet,
 * so opening another facet (same component, new slug) starts from All.
 */
export function useFacetArtistFilter(
  kind: FacetPageKind,
  slug: string,
  summary: FacetSummary | null,
) {
  const facetKey = `${kind}:${slug}`;
  const [state, setState] = useState<{
    facetKey: string;
    filter: FacetArtistFilter;
  }>({ facetKey, filter: "all" });
  const chosen = state.facetKey === facetKey ? state.filter : "all";
  const setFilter = useCallback(
    (filter: FacetArtistFilter) => setState({ facetKey, filter }),
    [facetKey],
  );
  return {
    filter: effectiveFacetArtistFilter(summary, chosen),
    setFilter,
  };
}

/**
 * The facet's artists the user has heard (`heard`) or never heard (`new`), all
 * time. All reads nothing: the page already has its members. Scene and label
 * items are entity members; genre items have the genre page's artist shape.
 */
export function useFacetArtists<T>(
  kind: FacetPageKind,
  slug: string,
  filter: FacetArtistFilter,
) {
  const canRead = useCanReadOwnListening();
  // `useApi` serves only the current URL's data (or its cache) on the render
  // where the URL changes, so one read covers both filters.
  const url =
    canRead && slug !== "" && filter !== "all"
      ? `${facetListeningPath(
          kind,
          slug,
        )}/artists?filter=${filter}&limit=${FACET_FILTERED_ARTISTS_LIMIT}`
      : null;
  const { data, loading, error, refetch } = useApi<T[]>(url);
  return {
    artists: url ? data : null,
    loading: url ? loading : false,
    error: url ? error : null,
    refetch,
  };
}
