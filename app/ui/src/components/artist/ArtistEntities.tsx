import { useState } from "react";
import { Link } from "react-router";
import { AppModal, ModalBody } from "@crate/ui/primitives/AppModal";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { Button } from "@crate/ui/shadcn/button";
import { Input } from "@crate/ui/shadcn/input";
import { useApi } from "@/hooks/use-api";
import { SEARCH_DELAY_MS, useDebouncedValue } from "@/hooks/use-debounced-value";
import { apiErrorText } from "@/lib/agent-plan-presentation";
import {
  changeArtistEntity, entityAdminPath, entityListUrl,
  type ArtistEntity, type EntityKind, type EntityPage,
} from "@/lib/entities-api";

export function ArtistEntities({ artistId, scenes = [], labels = [], canEdit, onChanged }: {
  artistId?: number;
  scenes?: ArtistEntity[];
  labels?: ArtistEntity[];
  canEdit: boolean;
  onChanged: () => void;
}) {
  const [editing, setEditing] = useState<EntityKind>();
  const groups = [
    { kind: "scene" as const, entities: scenes },
    { kind: "label" as const, entities: labels },
  ];

  return (
    <div className="flex flex-wrap gap-x-6 gap-y-2">
      {groups.map(({ kind, entities }) => (entities.length > 0 || canEdit) && (
        <div key={kind} className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-medium">{kind === "scene" ? "Scenes" : "Labels"}</span>
          {entities.map((entity) => (
            <InfoBadge key={entity.slug}>
              <Link to={entityAdminPath(kind, entity.slug)}>{entity.name}</Link>
            </InfoBadge>
          ))}
          {canEdit && <Button type="button" size="sm" variant="outline" onClick={() => setEditing(kind)}>
            Edit {kind}s
          </Button>}
        </div>
      ))}
      {editing && artistId != null && (
        <ArtistEntityPicker kind={editing} artistId={artistId} assigned={editing === "scene" ? scenes : labels}
          onChanged={onChanged} onClose={() => setEditing(undefined)} />
      )}
    </div>
  );
}

function ArtistEntityPicker({ kind, artistId, assigned, onClose, onChanged }: {
  kind: EntityKind;
  artistId: number;
  assigned: ArtistEntity[];
  onClose: () => void;
  onChanged: () => void;
}) {
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const searchTerm = useDebouncedValue(query.trim(), SEARCH_DELAY_MS);
  const results = useApi<EntityPage>(entityListUrl(kind, { q: searchTerm, limit: 25 }));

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
    <AppModal open onClose={onClose} closeDisabled={busy} title={`Edit ${kind}s`}>
      <ModalBody className="space-y-4">
        {assigned.length > 0 && <ul aria-label={`Assigned ${kind}s`} className="space-y-2">
          {assigned.map((entity) => <li key={entity.slug} className="flex items-center justify-between gap-2">
            <span>{entity.name}{entity.role ? ` · ${entity.role}` : ""}</span>
            {entity.source === "tag" || entity.source === "catalog" ? (
              <InfoBadge>{entity.source === "tag" ? "Raw tag" : "Catalog"}</InfoBadge>
            ) : (
              <Button type="button" variant="ghost" size="sm" disabled={busy}
                aria-label={`Remove ${entity.name}`} onClick={() => void change(entity.slug, "DELETE")}>Remove</Button>
            )}
          </li>)}
        </ul>}
        <Input aria-label={`Search ${kind}s`} placeholder={`Search ${kind}s`} value={query}
          onChange={(event) => setQuery(event.currentTarget.value)} />
        {(error || results.error) && <p role="alert" className="text-sm text-state-warning-text">{error || results.error}</p>}
        <ul aria-label={`Available ${kind}s`} className="space-y-2">
          {results.data?.items.filter((item) => !assigned.some((entity) => entity.slug === item.slug)).map((item) => (
            <li key={item.slug} className="flex items-center justify-between gap-2">
              <span>{item.name}</span>
              <Button type="button" variant="outline" size="sm" disabled={busy}
                aria-label={`Add ${item.name}`} onClick={() => void change(item.slug, "PUT")}>Add</Button>
            </li>
          ))}
        </ul>
      </ModalBody>
    </AppModal>
  );
}
