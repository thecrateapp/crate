import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { AdminSelect } from "@crate/ui/composites/AdminSelect";
import { FacetPill } from "@crate/ui/domain/genres/FacetPill";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { SearchInput } from "@crate/ui/primitives/SearchInput";
import { Button } from "@crate/ui/shadcn/button";
import { OpsPanel, OpsRefreshNotice } from "@/components/admin/ops-surfaces";
import { useAuth } from "@/contexts/AuthContext";
import { useApi } from "@/hooks/use-api";
import { registryUrls, type RegistryEntryDetail } from "@/lib/catalog-registry";
import { FacetAssignmentsEditor } from "./FacetAssignmentsEditor";
import { FacetDuplicateReviewDialog } from "./FacetDuplicateReviewDialog";
import { FACET_PAGE_SIZE, FacetPageControls } from "./FacetPageControls";
import { FacetSourceSections } from "./FacetSourceSections";
import { SuppressValueButton } from "./SuppressValueButton";
import { FacetValueList } from "./FacetValueList";
import {
  FACET_INVENTORY,
  facetKey,
  type FacetSource,
  type InventoryPage,
  type SourcePage,
} from "./facet-types";

const PROVENANCE_OPTIONS = [
  { value: "all", label: "All sources" },
  { value: "curated", label: "Curated" },
  { value: "hybrid", label: "Hybrid tags" },
  { value: "catalog", label: "Catalog" },
];

export function GenreFacetsPane({
  canCurate,
  onInventoryChanged,
}: {
  canCurate: boolean;
  onInventoryChanged?: () => void;
}) {
  const [params, setParams] = useSearchParams();
  const [searchText, setSearchText] = useState("");
  const [query, setQuery] = useState("");
  const [dimension, setDimension] = useState("all");
  const [provenance, setProvenance] = useState("all");
  const canManageCatalog = useAuth().hasCapability("library.metadata.write");
  const [offset, setOffset] = useState(0);
  const [detailOffset, setDetailOffset] = useState(0);
  const [editor, setEditor] = useState<FacetSource | "add" | null>(null);
  const [reviewDuplicates, setReviewDuplicates] = useState(false);
  const selectedKey = params.get("facet") ?? "";
  const parts = selectedKey.split(":");
  const selection =
    parts.length === 2 && parts.every((part) => /^[a-z0-9-]+$/.test(part))
      ? parts
      : null;
  const filters = new URLSearchParams({
    q: query,
    limit: String(FACET_PAGE_SIZE),
    offset: String(offset),
  });
  if (dimension !== "all") filters.set("dimension", dimension);
  if (provenance !== "all") filters.set("provenance", provenance);
  const inventory = useApi<InventoryPage>(`${FACET_INVENTORY}?${filters}`);
  const detail = useApi<SourcePage>(
    selection
      ? `${FACET_INVENTORY}/${selection[0]}/${selection[1]}/sources?limit=${FACET_PAGE_SIZE}&offset=${detailOffset}`
      : null,
  );
  // Scene and label values the catalog publishes have a tab of their own.
  const registryKind =
    selection && (selection[0] === "scene" || selection[0] === "label")
      ? selection[0]
      : null;
  const registryEntry = useApi<RegistryEntryDetail>(
    registryKind && selection?.[1]
      ? registryUrls.detail(registryKind, selection[1])
      : null,
  );
  const values = inventory.data?.items ?? [];
  const sources =
    detail.data?.items.filter((source) =>
      source.facets.some((facet) => facetKey(facet) === selectedKey),
    ) ?? [];
  const selected =
    values.find((item) => facetKey(item) === selectedKey) ??
    sources[0]?.facets.find((item) => facetKey(item) === selectedKey);

  function selectFacet(key: string | null) {
    setDetailOffset(0);
    setParams((current) => {
      const next = new URLSearchParams(current);
      if (key) next.set("facet", key);
      else next.delete("facet");
      return next;
    });
  }

  function afterSave(facet: string | null) {
    setEditor(null);
    if (editor === "add") {
      setSearchText("");
      setQuery("");
      setDimension("all");
      setProvenance("all");
      setOffset(0);
    }
    selectFacet(facet);
    inventory.refetch();
    onInventoryChanged?.();
    if (selection) detail.refetch();
  }

  function afterMerge(dimension: string, slug: string) {
    setReviewDuplicates(false);
    setOffset(0);
    selectFacet(`${dimension}:${slug}`);
    inventory.refetch();
    onInventoryChanged?.();
    detail.refetch();
  }

  return (
    <OpsPanel
      title="Facets"
      description="Review approved and catalog artist facets and manage hybrid tags that add a canonical genre and facet when the original tag is present."
      action={
        canCurate && (
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" onClick={() => setReviewDuplicates(true)}>
              Review similar values
            </Button>
            <Button disabled={!inventory.data} onClick={() => setEditor("add")}>
              Assign hybrid tag
            </Button>
          </div>
        )
      }
    >
      <div className="grid min-w-0 gap-6 lg:grid-cols-[minmax(17rem,0.85fr)_minmax(0,1.15fr)]">
        <section aria-label="Facet values" className="min-w-0">
          {/* Search gets its own row: the column is narrow beside the assignments. */}
          <div className="mb-4 grid gap-2 sm:grid-cols-2">
            <SearchInput
              containerClassName="sm:col-span-2"
              label="Search facets"
              placeholder="Search facets…"
              maxLength={128}
              value={searchText}
              onValueChange={setSearchText}
              onDebouncedChange={(value) => {
                setQuery(value);
                setOffset(0);
              }}
            />
            <AdminSelect
              ariaLabel="Filter by dimension"
              value={dimension}
              onChange={(value) => {
                setDimension(value);
                setOffset(0);
              }}
              options={[
                { value: "all", label: "All dimensions" },
                ...(inventory.data?.dimensions ?? []).map((value) => ({
                  value,
                  label: value.charAt(0).toUpperCase() + value.slice(1),
                })),
              ]}
              placeholder="All dimensions"
              allowClear={false}
              triggerClassName="w-full"
            />
            <AdminSelect
              ariaLabel="Filter by source"
              value={provenance}
              onChange={(value) => {
                setProvenance(value);
                setOffset(0);
              }}
              options={PROVENANCE_OPTIONS}
              placeholder="All sources"
              allowClear={false}
              triggerClassName="w-full"
            />
          </div>
          <div className="mb-2 flex items-center justify-between gap-2">
            <MonoLabel as="h3" tone="accent" size="eyebrow">
              Facet values
            </MonoLabel>
            {inventory.data && (
              <InfoBadge>
                {values.length} {values.length === 1 ? "value" : "values"}
                {offset > 0 || inventory.data.next_offset != null
                  ? " shown"
                  : ""}
              </InfoBadge>
            )}
          </div>
          {inventory.error && (
            <OpsRefreshNotice
              message="Could not load facets."
              onRetry={inventory.refetch}
            />
          )}
          {inventory.loading ? (
            <p role="status" className="py-5 text-sm text-text-muted">
              Loading facets…
            </p>
          ) : values.length > 0 ? (
            <FacetValueList
              values={values}
              selectedKey={selectedKey}
              onSelect={selectFacet}
            />
          ) : (
            !inventory.error && (
              <p
                role="status"
                className="border-t border-border-quiet py-5 text-sm text-text-muted"
              >
                {query || dimension !== "all" || provenance !== "all"
                  ? "No facets match these filters."
                  : "No facets assigned yet."}
              </p>
            )
          )}
          {inventory.data && (
            <FacetPageControls
              offset={offset}
              next={inventory.data.next_offset}
              onChange={setOffset}
            />
          )}
        </section>

        <section
          aria-label="Facet assignments"
          className="min-w-0 border-t border-border-quiet pt-5 lg:border-l lg:border-t-0 lg:pl-6 lg:pt-0"
        >
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <MonoLabel as="h3" tone="accent" size="eyebrow">
              Assignments
            </MonoLabel>
            <div className="flex flex-wrap items-center gap-2">
              {registryEntry.data &&
              registryEntry.data.slug === selection?.[1] ? (
                <SuppressValueButton
                  detail={registryEntry.data}
                  onChanged={() => {
                    registryEntry.refetch();
                    inventory.refetch();
                    onInventoryChanged?.();
                    detail.refetch();
                  }}
                />
              ) : null}
              {selected && <FacetPill item={selected} />}
            </div>
          </div>
          {registryKind &&
          selection &&
          registryEntry.data?.slug === selection[1] ? (
            <p className="mb-4 mt-0 text-sm">
              <Link
                to={`/genres?view=${registryKind}s&${registryKind}=${selection[1]}`}
                className="text-accent-action-hi underline"
              >
                {registryKind === "scene" ? "View in Scenes" : "View in Labels"}
              </Link>
            </p>
          ) : null}
          {!selection ? (
            <p className="m-0 py-5 text-sm text-text-muted">
              Select a facet to see its assignments.
            </p>
          ) : detail.error ? (
            <OpsRefreshNotice
              message="Could not load assignments."
              onRetry={detail.refetch}
            />
          ) : detail.loading || !detail.data ? (
            <p role="status" className="text-sm text-text-muted">
              Loading assignments…
            </p>
          ) : (
            <>
              {selected?.aliases?.length ? (
                <section
                  aria-label="Normalized spellings"
                  className="mb-5 grid gap-2"
                >
                  <MonoLabel as="h3" size="label">
                    Normalized spellings
                  </MonoLabel>
                  <div className="flex flex-wrap gap-2">
                    {selected.aliases.map((alias) => (
                      <InfoBadge key={alias.slug}>{alias.name}</InfoBadge>
                    ))}
                  </div>
                  <p className="m-0 text-sm text-text-muted">
                    These spellings resolve to the selected canonical value.
                  </p>
                </section>
              ) : null}
              <FacetSourceSections
                sources={sources}
                selectedKey={selectedKey}
                canCurate={canCurate}
                canManageCatalog={canManageCatalog}
                onEdit={setEditor}
              />
              <FacetPageControls
                offset={detailOffset}
                next={detail.data.next_offset}
                onChange={setDetailOffset}
              />
            </>
          )}
        </section>
      </div>
      {canCurate && editor && inventory.data && (
        <FacetAssignmentsEditor
          target={editor}
          selected={selected}
          dimensions={inventory.data.dimensions}
          onClose={() => setEditor(null)}
          onSaved={afterSave}
        />
      )}
      {canCurate && reviewDuplicates && (
        <FacetDuplicateReviewDialog
          onClose={() => setReviewDuplicates(false)}
          onMerged={afterMerge}
        />
      )}
    </OpsPanel>
  );
}
