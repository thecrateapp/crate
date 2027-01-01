import { useEffect, useState } from "react";

import { api } from "@/lib/api";

import { parseApiError } from "./discographyStatus";
import type {
  MusicBrainzArtistCandidate,
  MusicBrainzArtistSearchResponse,
} from "./discographyTypes";

export type MusicBrainzArtistSearchState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "unavailable" }
  | { kind: "error"; message: string }
  | { kind: "ready"; items: MusicBrainzArtistCandidate[] };

/**
 * Searches MusicBrainz artists by name. Owns its AbortController, so it never
 * depends on (or waits for) another provider's search.
 */
export function useMusicBrainzArtistSearch(query: string, enabled = true) {
  const term = query.trim();
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<MusicBrainzArtistSearchState>({
    kind: "idle",
  });

  useEffect(() => {
    if (!enabled || term.length < 2) {
      setState({ kind: "idle" });
      return;
    }
    const controller = new AbortController();
    setState({ kind: "loading" });
    api<MusicBrainzArtistSearchResponse>(
      `/api/acquisition/musicbrainz/artists?q=${encodeURIComponent(term)}`,
      "GET",
      undefined,
      { signal: controller.signal },
    )
      .then((response) => {
        if (controller.signal.aborted) return;
        setState({ kind: "ready", items: response?.items ?? [] });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        const parsed = parseApiError(error);
        setState(
          parsed.status === 503
            ? { kind: "unavailable" }
            : { kind: "error", message: parsed.detail || "Request failed" },
        );
      });
    return () => controller.abort();
  }, [term, enabled, attempt]);

  return { state, retry: () => setAttempt((n) => n + 1) };
}

export function formatCandidateMeta(candidate: MusicBrainzArtistCandidate) {
  const years =
    candidate.begin || candidate.end
      ? `${candidate.begin || "?"}\u2013${candidate.end || "present"}`
      : "";
  return [candidate.disambiguation, candidate.country, years]
    .filter(Boolean)
    .join(" \u00b7 ");
}
