import { useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@crate/ui/composites/ConfirmDialog";
import { Button } from "@crate/ui/shadcn/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@crate/ui/shadcn/table";

import { OpsPanel } from "@/components/admin/ops-surfaces";
import { useAuth } from "@/contexts/AuthContext";
import { useApi } from "@/hooks/use-api";
import { apiErrorText } from "@/lib/agent-plan-presentation";
import {
  CATALOG_FACETS_CAPABILITY,
  catalogFacetsUrls,
  clearCatalogFacetSuppression,
  type CatalogFacetSuppression,
} from "@/lib/catalog-facets";

import { DIMENSION_LABEL, EmptyNote, ReadState, formatTime } from "./shared";

function modeLabel(item: CatalogFacetSuppression): string {
  if (item.mode === "hidden") return "Hidden";
  return item.min_confidence === "high"
    ? "Only high confidence"
    : "Only medium or high confidence";
}

/**
 * Catalog values Crate hides or demotes. Each row keeps who, when and why, so
 * a forgotten suppression can be found and undone.
 */
export function CatalogSuppressionsPanel() {
  const canManage = useAuth().hasCapability(CATALOG_FACETS_CAPABILITY);
  const state = useApi<{ items: CatalogFacetSuppression[] }>(
    catalogFacetsUrls.suppressions,
  );
  const [undoing, setUndoing] = useState<CatalogFacetSuppression | null>(null);

  async function undo(item: CatalogFacetSuppression) {
    const change = await clearCatalogFacetSuppression(
      item.dimension,
      item.slug,
    );
    toast.success(
      `${item.slug} is back: ${change.turned_active} turned on, ${change.turned_inactive} turned off`,
    );
    setUndoing(null);
    state.refetch();
  }

  return (
    <OpsPanel
      title="Suppressions"
      description="Catalog values Crate hides or shows only above a confidence. Values added by hand and Hybrid Tags are never touched. Undo one to let the catalog offer the value again."
    >
      <ReadState state={state} label="suppressions">
        {(data) =>
          data.items.length ? (
            <Table aria-label="Suppressed catalog values">
              <TableHeader>
                <TableRow>
                  <TableHead scope="col">Value</TableHead>
                  <TableHead scope="col">Mode</TableHead>
                  <TableHead scope="col">Reason</TableHead>
                  <TableHead scope="col">Artists</TableHead>
                  <TableHead scope="col">Since</TableHead>
                  {canManage ? (
                    <TableHead scope="col">
                      <span className="sr-only">Actions</span>
                    </TableHead>
                  ) : null}
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.items.map((item) => (
                  <TableRow key={`${item.dimension}:${item.slug}`}>
                    <TableCell>
                      <span className="font-mono text-xs text-text-primary">
                        {DIMENSION_LABEL[item.dimension]} · {item.slug}
                      </span>
                    </TableCell>
                    <TableCell>{modeLabel(item)}</TableCell>
                    <TableCell className="min-w-[14rem]">
                      {item.reason}
                    </TableCell>
                    <TableCell>
                      <span className="font-mono text-xs">
                        {item.affected_artists}
                      </span>
                    </TableCell>
                    <TableCell className="whitespace-nowrap">
                      <span className="font-mono text-xs">
                        {formatTime(item.created_at)}
                      </span>
                    </TableCell>
                    {canManage ? (
                      <TableCell>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          aria-label={`Undo suppression of ${item.slug}`}
                          onClick={() => setUndoing(item)}
                        >
                          Undo
                        </Button>
                      </TableCell>
                    ) : null}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <EmptyNote>No catalog values are suppressed.</EmptyNote>
          )
        }
      </ReadState>
      <ConfirmDialog
        open={undoing !== null}
        onOpenChange={(open) => {
          if (!open) setUndoing(null);
        }}
        title={`Undo the suppression of ${undoing?.slug ?? ""}?`}
        description="The catalog value comes back for the artists whose confidence the policy allows."
        confirmLabel="Undo suppression"
        onConfirm={() => (undoing ? undo(undoing) : undefined)}
        onError={(error) =>
          toast.error(
            apiErrorText(error, "The suppression could not be undone"),
          )
        }
      />
    </OpsPanel>
  );
}
