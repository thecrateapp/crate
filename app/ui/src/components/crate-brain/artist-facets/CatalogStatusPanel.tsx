import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@crate/ui/shadcn/table";

import { OpsPanel, OpsStatTile } from "@/components/admin/ops-surfaces";
import {
  FACET_CONFIDENCES,
  FACET_DIMENSIONS,
  type CatalogFacetsStatus,
} from "@/lib/catalog-facets";
import { formatNumber } from "@/lib/utils";

import { ReadState, countOf, formatTime, type ReadableState } from "./shared";

export function CatalogStatusPanel({
  state,
}: {
  state: ReadableState<CatalogFacetsStatus>;
}) {
  return (
    <OpsPanel title="Status">
      <ReadState state={state} label="artist facets status">
        {(status) => (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
              <OpsStatTile
                label="Last refresh"
                value={formatTime(status.last_refresh)}
                className="col-span-2 sm:col-span-1"
              />
              <OpsStatTile
                label="Pending"
                value={formatNumber(status.pending)}
              />
              <OpsStatTile
                label="Mismatches"
                value={formatNumber(status.mismatches)}
                tone={status.mismatches ? "warning" : "default"}
              />
              <OpsStatTile
                label="Not found"
                value={formatNumber(status.not_found)}
              />
              <OpsStatTile
                label="Errors"
                value={formatNumber(status.errors)}
                tone={status.errors ? "warning" : "default"}
              />
            </div>
            <div className="space-y-2 pt-3">
              <Table aria-label="Stored catalog facets by confidence">
                <TableHeader>
                  <TableRow>
                    <TableHead scope="col">Dimension</TableHead>
                    {FACET_CONFIDENCES.map((confidence) => (
                      <TableHead
                        key={confidence}
                        scope="col"
                        className="text-right"
                      >
                        {confidence}
                      </TableHead>
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {FACET_DIMENSIONS.map((dimension) => (
                    <TableRow key={dimension}>
                      <TableHead scope="row">{dimension}</TableHead>
                      {FACET_CONFIDENCES.map((confidence) => (
                        <TableCell key={confidence} className="text-right">
                          <span className="font-mono tabular-nums">
                            {formatNumber(
                              countOf(status.counts, dimension, confidence),
                            )}
                          </span>
                        </TableCell>
                      ))}
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <p className="m-0 text-xs text-text-muted">
                Low values are stored inactive: they are only shown in review.
              </p>
            </div>
          </div>
        )}
      </ReadState>
    </OpsPanel>
  );
}
