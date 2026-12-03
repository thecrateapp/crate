import { Loader2 } from "@crate/ui/icons";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Button } from "@crate/ui/shadcn/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@crate/ui/shadcn/dialog";
import { AiThinkingOrb } from "@/components/ui/AiThinkingOrb";
import type { ArtistData } from "./artistPageTypes";

export interface ArtistFacetProposal {
  type: "scene" | "era" | "origin" | "label";
  value: string;
  confidence: "high" | "medium" | "low";
  rationale: string;
}

export interface ArtistFacetProposalResult {
  facets?: ArtistFacetProposal[];
  summary?: string;
  abstained?: boolean;
}

export function ArtistFacetInferenceDialog({
  open,
  onOpenChange,
  artist,
  proposal,
  waiting = false,
  error = null,
  saving,
  onApprove,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  artist: Pick<ArtistData, "id" | "entity_uid" | "name">;
  proposal: ArtistFacetProposalResult | null;
  /** The inference task is queued or running; the proposal is not ready yet. */
  waiting?: boolean;
  /** The inference failed; shown in place of the proposal. */
  error?: string | null;
  saving: boolean;
  onApprove: () => void;
}) {
  const facets = proposal?.facets ?? [];
  const reviewing = !waiting && !error && proposal !== null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="md">
        <DialogHeader>
          <DialogTitle className="font-display">
            Review facets for {artist.name}
          </DialogTitle>
          <DialogDescription>
            Review the proposed facets. Approval replaces this artist’s
            previously approved AI facets.
          </DialogDescription>
        </DialogHeader>
        {waiting ? (
          <div
            data-testid="artist-facet-waiting"
            aria-live="polite"
            className="grid justify-items-center gap-3 py-6 text-center"
          >
            <AiThinkingOrb
              kind="facet-inference"
              size={64}
              label={`Inferring facets for ${artist.name}`}
            />
            <p className="m-0 text-sm text-text-secondary">
              Waiting for the model. This can take up to 3 minutes.
            </p>
            <p className="m-0 text-xs text-text-muted">
              You can close this dialog; Crate will let you know when the
              proposal is ready.
            </p>
          </div>
        ) : null}
        {error && !waiting ? (
          <div
            role="alert"
            className="rounded-md border border-state-warning/25 bg-state-warning/5 p-4 text-sm text-state-warning-text"
          >
            {error}
          </div>
        ) : null}
        {reviewing ? (
          <div className="space-y-4 py-2" data-testid="artist-facet-proposal">
            {proposal?.summary ? (
              <p className="text-sm text-text-secondary">{proposal.summary}</p>
            ) : null}
            {facets.length ? (
              <ul className="divide-y divide-border-quiet">
                {facets.map((facet) => (
                  <li
                    key={`${facet.type}:${facet.value}`}
                    className="flex items-baseline gap-3 py-3 first:pt-0"
                  >
                    <MonoLabel tone="accent" className="shrink-0">
                      {facet.type}
                    </MonoLabel>
                    <div className="min-w-0">
                      <p className="text-sm font-medium text-text-primary">
                        {facet.value}
                      </p>
                      <p className="mt-1 text-xs text-text-muted">
                        {facet.rationale}
                      </p>
                      <p className="mt-1 text-[11px] text-text-muted">
                        {facet.confidence} confidence
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-text-muted">
                No facets had enough support for a proposal.
              </p>
            )}
          </div>
        ) : null}
        <DialogFooter>
          <Button
            variant="outline"
            onClick={() => onOpenChange(false)}
            disabled={saving}
          >
            Close
          </Button>
          {reviewing && facets.length > 0 ? (
            <Button onClick={onApprove} disabled={saving}>
              {saving ? (
                <Loader2
                  data-admin-ux="artist-infer-facets-loading"
                  className="mr-2 size-4 animate-spin"
                  aria-hidden="true"
                />
              ) : null}
              Approve facets
            </Button>
          ) : null}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
