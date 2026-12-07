import { useState } from "react";

import { FilterChip } from "@crate/ui/primitives/FilterChip";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@crate/ui/shadcn/table";

import { OpsPanel } from "@/components/admin/ops-surfaces";
import { useApi } from "@/hooks/use-api";
import {
  CATALOG_FACET_REVIEW_STATUSES,
  catalogFacetsUrls,
  type CatalogFacetReviewItem,
  type CatalogFacetReviewStatus,
  type Page,
} from "@/lib/catalog-facets";

import { EmptyNote, Pager, ReadState, formatTime } from "./shared";

const REVIEW_STATUS_LABEL: Record<CatalogFacetReviewStatus, string> = {
  mismatch: "Mismatch",
  not_found: "Not found",
  pending: "Pending",
  error: "Error",
};
const REVIEW_STATUS_HINT: Record<CatalogFacetReviewStatus, string> = {
  mismatch:
    "The catalog knows the MBID under another name: nothing was applied.",
  not_found: "The catalog does not know these artists.",
  pending: "The lookup waits for a retry.",
  error: "The lookup failed.",
};

export function CatalogReviewPanel() {
  const [status, setStatus] = useState<CatalogFacetReviewStatus>("mismatch");
  const [offset, setOffset] = useState(0);
  const state = useApi<Page<CatalogFacetReviewItem>>(
    catalogFacetsUrls.review(status, offset),
  );
  return (
    <OpsPanel
      title="Review"
      description="Artists whose catalog lookup applied nothing."
    >
      <div className="space-y-4">
        <div className="space-y-2">
          <div
            role="group"
            aria-label="Review status"
            className="flex flex-wrap gap-2"
          >
            {CATALOG_FACET_REVIEW_STATUSES.map((item) => (
              <FilterChip
                key={item}
                active={item === status}
                onClick={() => {
                  setStatus(item);
                  setOffset(0);
                }}
              >
                {REVIEW_STATUS_LABEL[item]}
              </FilterChip>
            ))}
          </div>
          <p className="m-0 text-xs text-text-muted">
            {REVIEW_STATUS_HINT[status]}
          </p>
        </div>
        <ReadState state={state} label="review list">
          {(review) =>
            review.items.length ? (
              <div className="space-y-3">
                <Table aria-label="Artists to review">
                  <TableHeader>
                    <TableRow>
                      <TableHead scope="col">Artist</TableHead>
                      <TableHead scope="col">MBID</TableHead>
                      <TableHead scope="col">Catalog</TableHead>
                      <TableHead scope="col">Error</TableHead>
                      <TableHead scope="col">Checked</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {review.items.map((item) => (
                      <TableRow key={item.artist_id}>
                        <TableCell>
                          <span className="text-text-primary">{item.name}</span>
                        </TableCell>
                        <TableCell className="min-w-[18rem] break-all">
                          <span className="font-mono text-xs">
                            {item.mbid ?? "—"}
                          </span>
                        </TableCell>
                        <TableCell>
                          <span className="font-mono text-xs">
                            {item.catalog_version ?? "—"}
                          </span>
                        </TableCell>
                        <TableCell>
                          <span className="font-mono text-xs">
                            {item.error_code ?? "—"}
                          </span>
                        </TableCell>
                        <TableCell className="whitespace-nowrap">
                          <span className="font-mono text-xs">
                            {formatTime(item.checked_at)}
                          </span>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                <Pager
                  label="Review"
                  offset={offset}
                  hasMore={review.has_more}
                  onOffset={setOffset}
                />
              </div>
            ) : (
              <EmptyNote>No artists with this status.</EmptyNote>
            )
          }
        </ReadState>
      </div>
    </OpsPanel>
  );
}
