import { useState } from "react";
import { useSearchParams } from "react-router";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { Button } from "@crate/ui/shadcn/button";
import { Input } from "@crate/ui/shadcn/input";
import { toast } from "sonner";
import { OpsPanel } from "@/components/admin/ops-surfaces";
import { FilterChipGroup } from "@/components/genres/FilterChipGroup";
import { GenreRegistryPane } from "@/components/genres/GenreRegistryPane";
import { useAuth } from "@/contexts/AuthContext";
import { useApi } from "@/hooks/use-api";
import { SEARCH_DELAY_MS, useDebouncedValue } from "@/hooks/use-debounced-value";
import { registryUrls, type RegistryStatus } from "@/lib/catalog-registry";
import {
  SCENE_KIND_OPTIONS, entityListUrl, entityUrl, queueEntitySweep,
  type EntityKind, type EntityPage, type MusicEntity,
} from "@/lib/entities-api";
import { EntityEditDrawer } from "./EntityEditDrawer";
import { EntityMergeDialog } from "./EntityMergeDialog";

const PAGE_SIZE = 50;

export function EntityList({ kind }: { kind: EntityKind }) {
  const [params, setParams] = useSearchParams();
  const canEdit = useAuth().hasCapability("curation.genres.write");
  const canSweep = useAuth().hasCapability("library.metadata.write");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [creating, setCreating] = useState(false);
  const [sweeping, setSweeping] = useState(false);
  const selected = params.get(kind);
  const sceneKind = SCENE_KIND_OPTIONS.find((item) => item.value === params.get("sceneKind"))?.value;
  const registry = useApi<RegistryStatus>(registryUrls.status);
  const showRegistry = registry.data?.configured && params.get("catalog_registry") === "1";
  const searchTerm = useDebouncedValue(query, SEARCH_DELAY_MS);
  const list = useApi<EntityPage>(showRegistry ? null : entityListUrl(kind, {
    q: searchTerm, kind: sceneKind, offset,
  }));
  const total = list.data?.total ?? 0;

  function setParam(key: string, value: string) {
    setParams((current) => {
      const next = new URLSearchParams(current);
      if (value) next.set(key, value);
      else next.delete(key);
      return next;
    });
  }

  function close() {
    setCreating(false);
    setParam(kind, "");
  }

  function refresh(item: MusicEntity) {
    setCreating(false);
    setParam(kind, item.slug);
    list.refetch();
  }

  async function sweep() {
    setSweeping(true);
    try {
      await queueEntitySweep(50);
      toast.success("Artist enrichment sweep queued.");
    } catch (failure) {
      toast.error(failure instanceof Error ? failure.message : "Could not queue the sweep.");
    } finally {
      setSweeping(false);
    }
  }

  return (
    <OpsPanel title={kind === "scene" ? "Scenes" : "Labels"}>
      <div className="flex flex-wrap items-center gap-3">
        {registry.data?.configured && <Button variant="outline" onClick={() => setParam("catalog_registry", showRegistry ? "" : "1")}>
          {showRegistry ? `Back to ${kind}s` : "Catalog registry"}
        </Button>}
        {!showRegistry && <>
          <Input className="max-w-72" aria-label={`Search ${kind}s`} placeholder={`Search ${kind}s`}
            value={query} onChange={(event) => { setOffset(0); setQuery(event.currentTarget.value); }} />
          {kind === "scene" && <FilterChipGroup label="Scene kind" value={sceneKind ?? ""}
            options={[{ value: "", label: "All kinds" }, ...SCENE_KIND_OPTIONS]}
            onChange={(value) => { setOffset(0); setParam("sceneKind", value); }} />}
          {canEdit && <Button onClick={() => { setParam(kind, ""); setCreating(true); }}>{`New ${kind}`}</Button>}
          {kind === "scene" && canSweep && <Button variant="outline" disabled={sweeping} onClick={() => void sweep()}>
            {sweeping ? "Queuing…" : "Run artist enrichment"}
          </Button>}
        </>}
      </div>
      {showRegistry ? <GenreRegistryPane kind={kind} /> : <>
        {list.loading && <p role="status" className="py-4 text-sm text-text-secondary">Loading…</p>}
        {list.error && <p role="alert" className="py-4 text-sm text-state-warning-text">{list.error}</p>}
        {!list.loading && !list.error && !list.data?.items.length && <p className="py-4 text-sm text-text-secondary">{`No ${kind}s found.`}</p>}
        <ul className="divide-y divide-border-quiet">
          {list.data?.items.map((item) => <li key={item.slug}>
            <button type="button" className="flex w-full flex-wrap items-center gap-2 px-2 py-3 text-left hover:bg-accent/30"
              onClick={() => setParam(kind, item.slug)}>
              <span className="flex-1 font-medium">{item.name}</span>
              {!item.reviewed && <InfoBadge>Unreviewed</InfoBadge>}
              {item.kind && <span className="text-sm capitalize text-text-secondary">{item.kind}</span>}
              <span className="text-sm text-text-secondary">{item.artist_count} artists</span>
            </button>
          </li>)}
        </ul>
        {total > PAGE_SIZE && <div className="flex gap-2">
          <Button variant="outline" disabled={offset === 0} onClick={() => setOffset(offset - PAGE_SIZE)}>Previous</Button>
          <Button variant="outline" disabled={offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)}>Next</Button>
        </div>}
        {creating && <EntityEditDrawer kind={kind} onClose={close} onSaved={refresh} />}
        {selected && !creating && <EntityDetail key={selected} kind={kind} slug={selected}
          readOnly={!canEdit} onClose={close} onChange={refresh}
          onDeleted={() => { close(); list.refetch(); }} />}
      </>}
    </OpsPanel>
  );
}


function EntityDetail({ kind, slug, readOnly, onClose, onChange, onDeleted }: {
  kind: EntityKind;
  slug: string;
  readOnly: boolean;
  onClose: () => void;
  onChange: (entity: MusicEntity) => void;
  onDeleted: () => void;
}) {
  const { data: entity, loading, error, refetch } = useApi<MusicEntity>(entityUrl(kind, slug));
  const [merging, setMerging] = useState(false);

  function refresh(item: MusicEntity) {
    setMerging(false);
    onChange(item);
    refetch();
  }

  if (!entity) {
    if (error) return <p role="alert" className="text-state-warning-text">{error}</p>;
    return loading ? <p role="status" className="text-sm text-text-secondary">Loading entity…</p> : null;
  }

  return merging ? (
    <EntityMergeDialog kind={kind} entity={entity} onClose={() => setMerging(false)} onMerged={refresh} />
  ) : (
    <EntityEditDrawer kind={kind} entity={entity} readOnly={readOnly} onClose={onClose}
      onSaved={refresh} onDeleted={onDeleted} onMerge={() => setMerging(true)} />
  );
}
