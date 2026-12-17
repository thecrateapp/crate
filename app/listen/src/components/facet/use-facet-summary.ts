import { useAuth } from "@/contexts/AuthContext";
import { useApi } from "@/hooks/use-api";
import type { FacetPageKind } from "@/lib/facet-routes";

import type { FacetSummary } from "./facet-types";

/** Whether per-user `/api/me` reads can run: a signed-in, online session. */
export function useCanReadOwnListening(): boolean {
  const { user, accessMode } = useAuth();
  return Boolean(user) && accessMode === "authenticated";
}

/** The base path of the per-user facet routes; the slug is encoded once. */
export function facetListeningPath(kind: FacetPageKind, slug: string): string {
  return `/api/me/facets/${kind}/${encodeURIComponent(slug)}`;
}

/**
 * The signed-in user's listening on a genre, scene or label. Skipped without
 * a session; a failed read yields no summary, so the page shows nothing.
 */
export function useFacetSummary(kind: FacetPageKind, slug: string) {
  const enabled = useCanReadOwnListening() && slug !== "";
  const { data, loading } = useApi<FacetSummary>(
    enabled ? `${facetListeningPath(kind, slug)}/summary` : null,
  );
  return {
    summary: enabled ? data ?? null : null,
    loading: enabled && loading,
  };
}
