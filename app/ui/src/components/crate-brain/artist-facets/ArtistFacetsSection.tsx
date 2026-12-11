import { useState } from "react";

import { useAuth } from "@/contexts/AuthContext";
import { useApi } from "@/hooks/use-api";
import {
  CATALOG_FACETS_POLICY_CAPABILITY,
  catalogFacetsUrls,
  type CatalogFacetBatch,
  type CatalogFacetsStatus,
  type Page,
} from "@/lib/catalog-facets";

import { CatalogBatchPanel } from "./CatalogBatchPanel";
import { CatalogPolicyPanel } from "./CatalogPolicyPanel";
import { CatalogRejectionsPanel } from "./CatalogRejectionsPanel";
import { CatalogReviewPanel } from "./CatalogReviewPanel";
import { CatalogStatusPanel } from "./CatalogStatusPanel";
import { CatalogSuppressionsPanel } from "./CatalogSuppressionsPanel";
import { CatalogSweepsPanel } from "./CatalogSweepsPanel";

/** The artist facets section of the Crate Brain page: counts, sweeps,
 * batches, review, rejections and (with settings.manage) the policy. */
export function ArtistFacetsSection() {
  const { hasCapability } = useAuth();
  const canManagePolicy = hasCapability(CATALOG_FACETS_POLICY_CAPABILITY);
  const status = useApi<CatalogFacetsStatus>(catalogFacetsUrls.status);
  const [batchOffset, setBatchOffset] = useState(0);
  const batches = useApi<Page<CatalogFacetBatch>>(
    catalogFacetsUrls.batches(batchOffset),
  );
  const [selected, setSelected] = useState<number | null>(null);

  function refresh() {
    status.refetch();
    batches.refetch();
  }

  return (
    <div className="min-w-0 space-y-6">
      <CatalogStatusPanel state={status} />
      <CatalogSweepsPanel
        state={batches}
        offset={batchOffset}
        onOffset={setBatchOffset}
        selected={selected}
        onSelect={setSelected}
        onSweepFinished={refresh}
      />
      {selected !== null ? (
        <CatalogBatchPanel
          batchId={selected}
          onChanged={refresh}
          onClose={() => setSelected(null)}
        />
      ) : null}
      <CatalogReviewPanel />
      <CatalogRejectionsPanel />
      <CatalogSuppressionsPanel />
      {canManagePolicy ? <CatalogPolicyPanel onSaved={status.refetch} /> : null}
    </div>
  );
}
