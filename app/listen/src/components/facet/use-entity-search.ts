import { useEffect, useMemo, useState } from "react";

import { api } from "@/lib/api";

/** One row of `GET /api/scenes` or `GET /api/labels` (`{ items, total }`). */
export interface EntityListItem {
  slug: string;
  name: string;
  place?: string | null;
  country?: string | null;
  artist_count: number;
}

export interface EntitySearchResults {
  scenes: EntityListItem[];
  labels: EntityListItem[];
}

export interface EntitySearchState extends EntitySearchResults {
  /**
   * False from the moment a new searchable query is given until both requests
   * have finished (a failure counts as finished); true when there is nothing
   * to search for. Callers hold their "no results" state back while it is false.
   */
  settled: boolean;
}

const MIN_QUERY_LENGTH = 2;
const ENTITY_SEARCH_LIMIT = 8;
const NO_ENTITIES: EntitySearchResults = { scenes: [], labels: [] };
const SETTLED_EMPTY: EntitySearchState = { ...NO_ENTITIES, settled: true };
const PENDING_EMPTY: EntitySearchState = { ...NO_ENTITIES, settled: false };

async function searchEntities(
  kind: "scenes" | "labels",
  query: string,
  signal: AbortSignal,
): Promise<EntityListItem[]> {
  try {
    const response = await api<{ items?: EntityListItem[] } | null>(
      `/api/${kind}?q=${encodeURIComponent(
        query,
      )}&reviewed=true&limit=${ENTITY_SEARCH_LIMIT}`,
      "GET",
      undefined,
      { signal },
    );
    if (!Array.isArray(response?.items)) return [];
    // An entity with no artists opens an empty page: leave it out.
    return response.items.filter(
      (item) => typeof item?.artist_count === "number" && item.artist_count > 0,
    );
  } catch {
    // The section is additive: a failed lookup shows nothing, never an error.
    return [];
  }
}

/**
 * Reviewed scenes and labels whose name matches a search query. Runs only for
 * a trimmed query of two or more characters, aborts when the query changes,
 * and never reports a failure.
 */
export function useEntitySearch(query: string): EntitySearchState {
  const trimmed = query.trim();
  const eligible = trimmed.length >= MIN_QUERY_LENGTH;
  const [state, setState] = useState<{
    query: string;
    results: EntitySearchResults;
  }>({ query: "", results: NO_ENTITIES });

  useEffect(() => {
    if (!eligible) return;
    const controller = new AbortController();
    void Promise.all([
      searchEntities("scenes", trimmed, controller.signal),
      searchEntities("labels", trimmed, controller.signal),
    ]).then(([scenes, labels]) => {
      if (!controller.signal.aborted) {
        setState({ query: trimmed, results: { scenes, labels } });
      }
    });
    return () => controller.abort();
  }, [trimmed, eligible]);

  return useMemo(() => {
    if (!eligible) return SETTLED_EMPTY;
    if (state.query !== trimmed) return PENDING_EMPTY;
    return { ...state.results, settled: true };
  }, [eligible, state, trimmed]);
}
