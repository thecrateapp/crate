import { useState } from "react";
import { toast } from "sonner";

import {
  formatCandidateMeta,
  useMusicBrainzArtistSearch,
} from "@/components/acquisition/discography/useMusicBrainzArtistSearch";
import {
  MB_OUTAGE_COPY,
  parseApiError,
} from "@/components/acquisition/discography/discographyStatus";
import type { ArtistMbidUpdateResponse } from "@/components/acquisition/discography/discographyTypes";
import { api } from "@/lib/api";
import { LoadingState } from "@crate/ui/domain/states/LoadingState";
import { ErrorState } from "@crate/ui/primitives/ErrorState";
import { HairlineList, HairlineRow } from "@crate/ui/primitives/HairlineList";
import { Button } from "@crate/ui/shadcn/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@crate/ui/shadcn/dialog";

export function MusicBrainzArtistConfirmDialog({
  open,
  artistId,
  artistName,
  onOpenChange,
  onConfirmed,
}: {
  open: boolean;
  artistId: number;
  artistName: string;
  onOpenChange: (open: boolean) => void;
  onConfirmed: (mbid: string) => void;
}) {
  const { state, retry } = useMusicBrainzArtistSearch(artistName, open);
  const [savingMbid, setSavingMbid] = useState<string | null>(null);

  async function confirm(mbid: string) {
    if (savingMbid) return;
    setSavingMbid(mbid);
    try {
      const saved = await api<ArtistMbidUpdateResponse>(
        `/api/acquisition/discography/artists/${artistId}/mbid`,
        "PUT",
        { mbid },
      );
      // An MBID already stored on the artist is never overwritten: the API
      // returns the one in force.
      onConfirmed(saved.mbid ?? mbid);
    } catch (error) {
      const parsed = parseApiError(error);
      toast.error(parsed.detail || "Could not save the MusicBrainz artist");
    } finally {
      setSavingMbid(null);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle className="font-display">
            Is this the artist?
          </DialogTitle>
          <DialogDescription>
            {artistName} has no MusicBrainz ID yet. Pick the matching artist to
            save it and open the discography.
          </DialogDescription>
        </DialogHeader>
        <div className="max-h-[320px] overflow-y-auto">
          {state.kind === "idle" || state.kind === "loading" ? (
            <LoadingState label="Searching MusicBrainz" />
          ) : state.kind === "unavailable" ? (
            <ErrorState
              variant="compact"
              message={MB_OUTAGE_COPY}
              onRetry={retry}
            />
          ) : state.kind === "error" ? (
            <ErrorState
              variant="compact"
              message={state.message}
              onRetry={retry}
            />
          ) : state.items.length === 0 ? (
            <p className="py-4 text-sm text-text-muted">
              No MusicBrainz artists match this name.
            </p>
          ) : (
            <HairlineList label="MusicBrainz candidates">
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
                      disabled={savingMbid !== null}
                      loading={savingMbid === candidate.mbid}
                      onClick={() => void confirm(candidate.mbid)}
                    >
                      Use this artist
                    </Button>
                  </div>
                </HairlineRow>
              ))}
            </HairlineList>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
