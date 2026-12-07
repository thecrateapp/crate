import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { toast } from "sonner";
import { AdminSelect } from "@crate/ui/composites/AdminSelect";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { SearchInput } from "@crate/ui/primitives/SearchInput";
import { OpsPanel, OpsRefreshNotice } from "@/components/admin/ops-surfaces";
import { useAuth } from "@/contexts/AuthContext";
import { useApi } from "@/hooks/use-api";
import {
  REGISTRY_PAGE_SIZE,
  REGISTRY_SLUG,
  REGISTRY_SYNC_CAPABILITY,
  registryUrls,
  startRegistrySync,
  type RegistryEntryDetail,
  type RegistryEntryPage,
  type RegistryKind,
  type RegistryStatus,
} from "@/lib/catalog-registry";
import { FacetPageControls } from "./FacetPageControls";
import { RegistryEntryList } from "./RegistryEntryList";
import { RegistryEvidencePanel } from "./RegistryEvidencePanel";
import { RegistryStatusHeader } from "./RegistryStatusHeader";

const COPY: Record<
  RegistryKind,
  { title: string; description: string; param: string; noun: string }
> = {
  label: {
    title: "Labels",
    description:
      "The featured record labels the music catalog publishes, with the evidence behind each one and how Crate uses it.",
    param: "label",
    noun: "labels",
  },
  scene: {
    title: "Scenes",
    description:
      "The scenes the music catalog publishes, with their years and artists and how Crate uses each one.",
    param: "scene",
    noun: "scenes",
  },
};

const STATE_OPTIONS = [
  { value: "all", label: "All entries" },
  { value: "published", label: "Published" },
  { value: "candidate", label: "Candidates" },
];

const MARK_OPTIONS = [
  { value: "all", label: "All marks" },
  { value: "reviewed", label: "Reviewed" },
  { value: "fixed", label: "Fixed" },
  { value: "tag_only", label: "Tag only" },
];

/**
 * The Labels and Scenes tabs of Genres: read-only views of what the catalog
 * publishes. The data is the registry mirror in Crate's database, filled by a
 * background sync; nothing here asks the catalog.
 */
export function GenreRegistryPane({ kind }: { kind: RegistryKind }) {
  const copy = COPY[kind];
  const [params, setParams] = useSearchParams();
  const canSync = useAuth().hasCapability(REGISTRY_SYNC_CAPABILITY);
  const [searchText, setSearchText] = useState("");
  const [query, setQuery] = useState("");
  const [state, setState] = useState<"all" | "published" | "candidate">("all");
  const [mark, setMark] = useState<"all" | "reviewed" | "fixed" | "tag_only">(
    "all",
  );
  const [offset, setOffset] = useState(0);
  const [queued, setQueued] = useState(false);
  const requested = params.get(copy.param) ?? "";
  const selectedKey = REGISTRY_SLUG.test(requested) ? requested : null;

  const status = useApi<RegistryStatus>(registryUrls.status);
  const list = useApi<RegistryEntryPage>(
    registryUrls.list(kind, { q: query, state, mark, offset }),
  );
  const detail = useApi<RegistryEntryDetail>(
    selectedKey ? registryUrls.detail(kind, selectedKey) : null,
  );
  const syncing = queued || status.data?.syncing === true;

  // While a sync runs, look at its state every few seconds; when it ends,
  // reread what it stored.
  const wasSyncing = useRef(false);
  useEffect(() => {
    if (!syncing) {
      if (wasSyncing.current) {
        wasSyncing.current = false;
        list.refetch();
        detail.refetch();
      }
      return;
    }
    wasSyncing.current = true;
    const timer = window.setInterval(() => status.refetch(), 3000);
    return () => window.clearInterval(timer);
    // The refetch functions are stable per URL; only the flag matters here.
  }, [syncing]);
  useEffect(() => {
    if (queued && status.data?.syncing === false && !status.loading) {
      // The task finished before the first poll saw it running.
      const timer = window.setTimeout(() => setQueued(false), 6000);
      return () => window.clearTimeout(timer);
    }
  }, [queued, status.data?.syncing, status.loading]);

  const items = list.data?.items ?? [];
  const total = list.data?.total ?? 0;
  const next =
    offset + REGISTRY_PAGE_SIZE < total ? offset + REGISTRY_PAGE_SIZE : null;

  function select(key: string | null) {
    setParams((current) => {
      const nextParams = new URLSearchParams(current);
      if (key) nextParams.set(copy.param, key);
      else nextParams.delete(copy.param);
      return nextParams;
    });
  }

  function sync() {
    setQueued(true);
    startRegistrySync()
      .then(() => {
        toast.success("Sync queued");
        status.refetch();
      })
      .catch(() => {
        setQueued(false);
        toast.error("Could not queue the sync");
      });
  }

  return (
    <OpsPanel title={copy.title} description={copy.description}>
      <RegistryStatusHeader
        status={status.data}
        loading={status.loading}
        canSync={canSync}
        syncing={syncing}
        onSync={sync}
        onRetry={status.refetch}
      />
      <div className="grid min-w-0 gap-6 lg:grid-cols-[minmax(17rem,0.85fr)_minmax(0,1.15fr)]">
        <section aria-label={`${copy.title} list`} className="min-w-0">
          <div className="mb-4 grid gap-2 sm:grid-cols-2">
            <SearchInput
              containerClassName="sm:col-span-2"
              label={`Search ${copy.noun}`}
              placeholder={`Search ${copy.noun}…`}
              maxLength={100}
              value={searchText}
              onValueChange={setSearchText}
              onDebouncedChange={(value) => {
                setQuery(value);
                setOffset(0);
              }}
            />
            <AdminSelect
              ariaLabel="Filter by state"
              value={state}
              onChange={(value) => {
                setState(value as typeof state);
                setOffset(0);
              }}
              options={STATE_OPTIONS}
              placeholder="All entries"
              allowClear={false}
              triggerClassName="w-full"
            />
            {kind === "scene" ? (
              <AdminSelect
                ariaLabel="Filter by mark"
                value={mark}
                onChange={(value) => {
                  setMark(value as typeof mark);
                  setOffset(0);
                }}
                options={MARK_OPTIONS}
                placeholder="All marks"
                allowClear={false}
                triggerClassName="w-full"
              />
            ) : null}
          </div>
          <div className="mb-2 flex items-center justify-between gap-2">
            <MonoLabel as="h3" tone="accent" size="eyebrow">
              {copy.title}
            </MonoLabel>
            {list.data ? <InfoBadge>{total} in catalog</InfoBadge> : null}
          </div>
          {list.error ? (
            <OpsRefreshNotice
              message={`Could not load ${copy.noun}.`}
              onRetry={list.refetch}
            />
          ) : list.loading && !list.data ? (
            <p role="status" className="py-5 text-sm text-text-muted">
              Loading {copy.noun}…
            </p>
          ) : items.length > 0 ? (
            <RegistryEntryList
              items={items}
              selectedKey={selectedKey}
              onSelect={select}
            />
          ) : (
            <p
              role="status"
              className="border-t border-border-quiet py-5 text-sm text-text-muted"
            >
              {query || state !== "all" || mark !== "all"
                ? `No ${copy.noun} match these filters.`
                : list.data?.catalog_version
                  ? `No ${copy.noun} in catalog ${list.data.catalog_version}.`
                  : `No ${copy.noun} yet: nothing has been synced from a catalog.`}
            </p>
          )}
          {list.data ? (
            <FacetPageControls
              offset={offset}
              next={next}
              onChange={setOffset}
            />
          ) : null}
        </section>

        <section
          aria-label={`${copy.title} evidence`}
          className="min-w-0 border-t border-border-quiet pt-5 lg:border-l lg:border-t-0 lg:pl-6 lg:pt-0"
        >
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <MonoLabel as="h3" tone="accent" size="eyebrow">
              Evidence
            </MonoLabel>
            {detail.data ? <InfoBadge>{detail.data.name}</InfoBadge> : null}
          </div>
          {!selectedKey ? (
            <p className="m-0 py-5 text-sm text-text-muted">
              Select a {kind} to see what the catalog says about it.
            </p>
          ) : detail.error ? (
            <OpsRefreshNotice
              message={`${copy.title.slice(0, -1)} ${selectedKey} is not in the synced catalog.`}
              onRetry={detail.refetch}
            />
          ) : detail.loading || !detail.data ? (
            <p role="status" className="text-sm text-text-muted">
              Loading evidence…
            </p>
          ) : (
            <RegistryEvidencePanel
              detail={detail.data}
              catalogVersion={list.data?.catalog_version ?? null}
              onChanged={() => {
                detail.refetch();
                list.refetch();
              }}
            />
          )}
        </section>
      </div>
    </OpsPanel>
  );
}
