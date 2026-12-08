import { useState } from "react";
import { AdminSelect } from "@crate/ui/composites/AdminSelect";
import { AppModal, ModalBody, ModalFooter } from "@crate/ui/primitives/AppModal";
import { FormField } from "@crate/ui/primitives/FormField";
import { Button } from "@crate/ui/shadcn/button";
import { Input } from "@crate/ui/shadcn/input";
import { useApi } from "@/hooks/use-api";
import { SEARCH_DELAY_MS, useDebouncedValue } from "@/hooks/use-debounced-value";
import { entityListUrl, mergeEntity, type EntityKind, type EntityPage, type MusicEntity } from "@/lib/entities-api";

export function EntityMergeDialog({ kind, entity, onClose, onMerged }: {
  kind: EntityKind; entity: MusicEntity; onClose: () => void; onMerged: (entity: MusicEntity) => void;
}) {
  const [target, setTarget] = useState("");
  const [query, setQuery] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const searchTerm = useDebouncedValue(query, SEARCH_DELAY_MS);
  const choices = useApi<EntityPage>(entityListUrl(kind, { q: searchTerm, limit: 100 }));
  const options = (choices.data?.items ?? []).filter((item) => item.slug !== entity.slug);
  const selected = options.find((item) => item.slug === target);

  async function merge() {
    if (!selected || saving) return;
    setSaving(true);
    setError("");
    try {
      onMerged(await mergeEntity(kind, entity.slug, selected.slug));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not merge the entities.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <AppModal open onClose={onClose} closeDisabled={saving} title={`Merge ${entity.name}`}
      description="Members, aliases and anchors move to the destination.">
      <ModalBody className="space-y-4">
        <FormField label="Find destination" id="merge-entity-search">
          <Input id="merge-entity-search" value={query} onChange={(event) => setQuery(event.currentTarget.value)} />
        </FormField>
        <FormField label="Merge into" id="merge-entity-target">
          <AdminSelect id="merge-entity-target" placeholder="Choose an entity" value={target} onChange={setTarget}
            options={options.map((item) => ({ value: item.slug, label: item.name }))} />
        </FormField>
        {(error || choices.error) && <p role="alert" className="text-sm text-state-warning-text">{error || "Could not load destinations."}</p>}
      </ModalBody>
      <ModalFooter>
        <Button variant="outline" disabled={saving} onClick={onClose}>Cancel</Button>
        <Button disabled={!selected || saving} onClick={() => void merge()}>
          {saving ? "Merging…" : `Merge ${kind}`}
        </Button>
      </ModalFooter>
    </AppModal>
  );
}
