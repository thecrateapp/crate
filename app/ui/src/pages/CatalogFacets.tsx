import { useState } from "react";

import { OpsPageHero } from "@/components/admin/ops-surfaces";
import { CatalogBatchPanel } from "@/components/catalog-facets/CatalogBatchPanel";
import { CatalogPolicyPanel } from "@/components/catalog-facets/CatalogPolicyPanel";
import { CatalogRejectionsPanel } from "@/components/catalog-facets/CatalogRejectionsPanel";
import { CatalogReviewPanel } from "@/components/catalog-facets/CatalogReviewPanel";
import { CatalogStatusPanel } from "@/components/catalog-facets/CatalogStatusPanel";
import { CatalogSweepsPanel } from "@/components/catalog-facets/CatalogSweepsPanel";
import { useAuth } from "@/contexts/AuthContext";
import { useApi } from "@/hooks/use-api";
import {
  CATALOG_FACETS_POLICY_CAPABILITY,
  catalogFacetsUrls,
  type CatalogFacetBatch,
  type CatalogFacetsStatus,
  type Page,
} from "@/lib/catalog-facets";

export function CatalogFacets() {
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
      <OpsPageHero
        title="Catalog facets"
        description="Origin, scene, label and era learned from the music catalog: status, policy, sweeps, batches and review."
      />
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
      {canManagePolicy ? <CatalogPolicyPanel onSaved={status.refetch} /> : null}
    </div>
  );
}
