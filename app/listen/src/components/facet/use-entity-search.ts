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

const MIN_QUERY_LENGTH = 2;
const ENTITY_SEARCH_LIMIT = 8;
const NO_ENTITIES: EntitySearchResults = { scenes: [], labels: [] };

async function searchEntities(
  kind: "scenes" | "labels",
  query: string,
  signal: AbortSignal,
): Promise<EntityListItem[]> {
  try {
    const response = await api<{ items?: EntityListItem[] } | null>(
      `/api/${kind}?q=${encodeURIComponent(
        query,
      )}&limit=${ENTITY_SEARCH_LIMIT}`,
      "GET",
      undefined,
      { signal },
    );
    return Array.isArray(response?.items) ? response.items : [];
  } catch {
    // The section is additive: a failed lookup shows nothing, never an error.
    return [];
  }
}

/**
 * Scenes and labels whose name matches a search query. Runs only for a trimmed
 * query of two or more characters, aborts when the query changes, and never
 * reports a failure.
 */
export function useEntitySearch(query: string): EntitySearchResults {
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

  return useMemo(
    () => (eligible && state.query === trimmed ? state.results : NO_ENTITIES),
    [eligible, state, trimmed],
  );
}
