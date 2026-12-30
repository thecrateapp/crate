import { useNavigate } from "react-router";

import { MB_OUTAGE_COPY } from "@/components/acquisition/discography/discographyStatus";
import {
  formatCandidateMeta,
  useMusicBrainzArtistSearch,
} from "@/components/acquisition/discography/useMusicBrainzArtistSearch";
import { LoadingState } from "@crate/ui/domain/states/LoadingState";
import { ErrorState } from "@crate/ui/primitives/ErrorState";
import { HairlineList, HairlineRow } from "@crate/ui/primitives/HairlineList";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Button } from "@crate/ui/shadcn/button";

/**
 * MusicBrainz artist candidates for the Acquisition search, each one the entry
 * point of a full-discography Soulseek batch. Independent of the Tidal search.
 */
export function MusicBrainzArtistResults({ query }: { query: string }) {
  const navigate = useNavigate();
  const { state, retry } = useMusicBrainzArtistSearch(query);
  const artist = query.trim();

  if (state.kind === "idle") return null;

  return (
    <section aria-label="MusicBrainz artists" className="space-y-3">
      <MonoLabel as="h2" tone="accent">
        MusicBrainz artists
      </MonoLabel>
      {state.kind === "loading" ? (
        <LoadingState label="Searching MusicBrainz" />
      ) : state.kind === "unavailable" ? (
        <ErrorState
          variant="compact"
          message={MB_OUTAGE_COPY}
          onRetry={retry}
        />
      ) : state.kind === "error" ? (
        <ErrorState variant="compact" message={state.message} onRetry={retry} />
      ) : state.items.length === 0 ? (
        <p className="text-sm text-text-muted">
          No MusicBrainz artists match this search.
        </p>
      ) : (
        <HairlineList label="MusicBrainz artists">
          {state.items.map((candidate) => (
            <HairlineRow key={candidate.mbid} truncate={false}>
              <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
                <div className="min-w-0">
                  <div className="truncate text-sm font-semibold text-text-primary">
                    {candidate.name}
                  </div>
                  <div className="text-xs text-text-muted">
                    {formatCandidateMeta(candidate)}
                  </div>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() =>
                    navigate(
                      `/download/discography/new?mbid=${encodeURIComponent(candidate.mbid)}&artist=${encodeURIComponent(artist)}`,
                    )
                  }
                >
                  Download full artist (Soulseek)
                </Button>
              </div>
            </HairlineRow>
          ))}
        </HairlineList>
      )}
    </section>
  );
}
