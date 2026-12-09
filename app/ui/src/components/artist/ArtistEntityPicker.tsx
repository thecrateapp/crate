import { useState } from "react";
import { AppModal, ModalBody, ModalFooter } from "@crate/ui/primitives/AppModal";
import { HairlineList, HairlineRow } from "@crate/ui/primitives/HairlineList";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { SearchInput } from "@crate/ui/primitives/SearchInput";
import { Button } from "@crate/ui/shadcn/button";
import { OpsRefreshNotice } from "@/components/admin/ops-surfaces";
import { useApi } from "@/hooks/use-api";
import { apiErrorText } from "@/lib/agent-plan-presentation";
import {
  changeArtistEntity, entityListUrl,
  type ArtistEntity, type EntityKind, type EntityPage,
} from "@/lib/entities-api";

const RESULT_LIMIT = 25;

export function ArtistEntityPicker({ kind, artistId, assigned, onClose, onChanged }: {
  kind: EntityKind;
  artistId: number;
  assigned: ArtistEntity[];
  onClose: () => void;
  onChanged: () => void;
}) {
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const searching = query.trim().length > 0;
  // The list is fetched even with an empty search so the hint can say how many exist.
  const results = useApi<EntityPage>(entityListUrl(kind, { q: query.trim(), limit: RESULT_LIMIT }));
  const available = (results.data?.items ?? []).filter((item) => !assigned.some((entity) => entity.slug === item.slug));

  async function change(slug: string, method: "PUT" | "DELETE") {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await changeArtistEntity(kind, slug, artistId, method);
      onChanged();
    } catch (failure) {
      setError(apiErrorText(failure, "Could not update the artist."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AppModal open onClose={onClose} size="md" title={`Edit ${kind}s`}
      description={`Choose which ${kind}s this artist belongs to.`}
      closeDisabled={busy} closeOnEscape={!busy} closeOnOverlay={!busy}>
      <ModalBody>
        <div className="grid gap-6 p-5">
          <section aria-label={`Assigned ${kind}s`} className="grid gap-2">
            <MonoLabel as="h3" size="label">Assigned</MonoLabel>
            {assigned.length === 0 ? (
              <p role="status" className="m-0 text-sm text-text-muted">No {kind}s assigned yet.</p>
            ) : (
              <HairlineList as="ul" label={`Assigned ${kind}s`}>
                {assigned.map((entity) => (
                  <HairlineRow key={entity.slug} trailing={
                    entity.source === "tag" || entity.source === "catalog" ? (
                      <InfoBadge>{entity.source === "tag" ? "Raw tag" : "Catalog"}</InfoBadge>
                    ) : (
                      <Button type="button" variant="ghost" size="sm" disabled={busy}
                        aria-label={`Remove ${entity.name}`} onClick={() => void change(entity.slug, "DELETE")}>
                        Remove
                      </Button>
                    )}>
                    {entity.name}{entity.role ? ` · ${entity.role}` : ""}
                  </HairlineRow>
                ))}
              </HairlineList>
            )}
          </section>
          <section aria-label={`Add a ${kind}`} className="grid gap-2">
            <MonoLabel as="h3" size="label">Add</MonoLabel>
            <SearchInput label={`Search ${kind}s`} placeholder={`Search ${kind}s…`} maxLength={128}
              onDebouncedChange={setQuery} disabled={busy} />
            {error ? <p role="alert" className="m-0 text-sm text-state-warning-text">{error}</p> : null}
            {results.error ? (
              <OpsRefreshNotice message={`Could not load ${kind}s.`} onRetry={results.refetch} />
            ) : !searching ? (
              <p role="status" className="m-0 text-sm text-text-muted">
                {results.data ? `Search ${results.data.total} ${kind}s by name.` : `Loading ${kind}s…`}
              </p>
            ) : results.loading && !results.data ? (
              <p role="status" className="m-0 text-sm text-text-muted">Searching…</p>
            ) : available.length === 0 ? (
              <p role="status" className="m-0 text-sm text-text-muted">No {kind}s match this search.</p>
            ) : (
              <HairlineList as="ul" label={`Available ${kind}s`}>
                {available.map((item) => (
                  <HairlineRow key={item.slug} trailing={
                    <Button type="button" variant="outline" size="sm" disabled={busy}
                      aria-label={`Add ${item.name}`} onClick={() => void change(item.slug, "PUT")}>
                      Add
                    </Button>}>
                    {item.name}
                  </HairlineRow>
                ))}
              </HairlineList>
            )}
          </section>
        </div>
      </ModalBody>
      <ModalFooter>
        <Button type="button" disabled={busy} onClick={onClose}>Done</Button>
      </ModalFooter>
    </AppModal>
  );
}
