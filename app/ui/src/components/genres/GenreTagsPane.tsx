import { useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { SearchInput } from "@crate/ui/primitives/SearchInput";
import { Button } from "@crate/ui/shadcn/button";
import { OpsRefreshNotice } from "@/components/admin/ops-surfaces";
import { useApi } from "@/hooks/use-api";
import { formatNumber } from "@/lib/utils";
import { TagStatusRows } from "./GenreRawTagRows";
import { useRawTagClassification } from "./use-raw-tag-classification";

export interface GenreRawTag {
  id: number;
  name: string;
  slug: string;
  artist_count: number;
  album_count: number;
  classification: "genre" | "facet" | "hybrid" | "ignore";
  status: "mapped" | "unmapped" | "hybrid" | "facet" | "ignored";
  canonical_slug: string | null;
  canonical_name: string | null;
  facets: { dimension: string; slug: string; name: string }[];
}

interface RawTagPage {
  items: GenreRawTag[];
  next_offset: number | null;
}

const STATUSES = [
  { value: "all", label: "All tags" },
  { value: "unmapped", label: "Unmapped" },
  { value: "hybrid", label: "Hybrid" },
  { value: "mapped", label: "Mapped" },
  { value: "ignored", label: "Ignored" },
] as const;

const PAGE_SIZE = 50;

export function GenreTagsPane({
  canCurate,
  canSuggest,
  busy,
  onChanged,
  onClassify,
  onInfer,
  onDelete,
}: {
  canCurate: boolean;
  canSuggest: boolean;
  busy: Record<string, string>;
  onChanged: () => void;
  onClassify: (tag: GenreRawTag) => void;
  onInfer: (tag: GenreRawTag) => void;
  onDelete: (tag: GenreRawTag) => void;
}) {
  const [params, setParams] = useSearchParams();
  // A link from Scenes or Labels opens the tab with the tag already searched.
  const linkedQuery = params.get("tagQuery") ?? "";
  const [searchText, setSearchText] = useState(linkedQuery);
  const [query, setQuery] = useState(linkedQuery);
  const [offset, setOffset] = useState(0);
  const requestedStatus = params.get("tagStatus") ?? "all";
  const status = STATUSES.some((item) => item.value === requestedStatus)
    ? requestedStatus
    : "all";
  const apiParams = new URLSearchParams({
    q: query,
    limit: String(PAGE_SIZE),
    offset: String(offset),
  });
  if (status !== "all") apiParams.set("status", status);
  const { data, loading, error, refetch } = useApi<RawTagPage>(
    `/api/genres/taxonomy/raw-tags?${apiParams}`,
  );
  const items = data?.items ?? [];
  const nextStatus = useMemo(
    () => (value: string) => {
      const next = new URLSearchParams(params);
      if (value === "all") next.delete("tagStatus");
      else next.set("tagStatus", value);
      setParams(next);
      setOffset(0);
    },
    [params, setParams],
  );

  const { restoreTagAsGenre, ignoreTag } = useRawTagClassification(() => {
    refetch();
    onChanged();
  });

  return (
    <section aria-label="Raw genre tags" className="min-w-0 space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <MonoLabel as="h2" tone="accent" size="eyebrow">
            Library tags
          </MonoLabel>
          <p className="mb-0 mt-2 max-w-3xl text-sm text-text-muted">
            Review original library tags and how each one relates to the
            canonical taxonomy. Hybrid tags keep their original label while
            applying a genre and facet. Ignored tags remain in the library but
            are excluded from taxonomy mapping.
          </p>
        </div>
        <SearchInput
          label="Search tags"
          placeholder="Search raw tags…"
          maxLength={128}
          value={searchText}
          onValueChange={setSearchText}
          onDebouncedChange={(value) => {
            setQuery(value);
            setOffset(0);
          }}
          containerClassName="w-full sm:max-w-sm"
        />
      </header>

      <div
        role="group"
        aria-label="Filter tag classification"
        className="flex flex-wrap gap-2"
      >
        {STATUSES.map((item) => (
          <Button
            key={item.value}
            type="button"
            size="sm"
            variant={status === item.value ? "secondary" : "ghost"}
            aria-pressed={status === item.value}
            onClick={() => nextStatus(item.value)}
          >
            {item.label}
          </Button>
        ))}
      </div>

      {error && !data ? (
        <OpsRefreshNotice
          message="Could not load raw genre tags. Try again."
          onRetry={refetch}
        />
      ) : loading && !data ? (
        <p role="status" className="m-0 py-6 text-sm text-text-muted">
          Loading library tags…
        </p>
      ) : (
        <>
          {error ? (
            <OpsRefreshNotice
              message="Could not refresh library tags. Showing the last successful results."
              onRetry={refetch}
            />
          ) : null}
          {status === "unmapped" ? (
            <section
              aria-labelledby="unmapped-tag-heading"
              className="space-y-4 border-l-2 border-state-warning/60 pl-4"
            >
              <header className="space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <MonoLabel
                    id="unmapped-tag-heading"
                    as="h3"
                    tone="accent"
                    size="eyebrow"
                  >
                    Needs taxonomy mapping
                  </MonoLabel>
                  <InfoBadge tone="warning">
                    {formatNumber(items.length)} shown
                  </InfoBadge>
                </div>
                <p className="m-0 max-w-3xl text-sm text-text-muted">
                  Raw library tags outside the curated graph. Classify them as
                  facets, map them to a genre, or remove tags with no useful
                  meaning.
                </p>
              </header>
              {items.length ? (
                <TagStatusRows
                  items={items}
                  canCurate={canCurate}
                  canSuggest={canSuggest}
                  busy={busy}
                  showStatusHairline={false}
                  onClassify={onClassify}
                  onInfer={onInfer}
                  onDelete={onDelete}
                  onIgnore={ignoreTag}
                  onRestore={restoreTagAsGenre}
                />
              ) : (
                <p className="m-0 py-4 text-sm text-text-muted">
                  All library tags are mapped or classified.
                </p>
              )}
            </section>
          ) : items.length ? (
            <TagStatusRows
              items={items}
              canCurate={canCurate}
              canSuggest={canSuggest}
              busy={busy}
              showStatusHairline
              onClassify={onClassify}
              onInfer={onInfer}
              onDelete={onDelete}
              onIgnore={ignoreTag}
              onRestore={restoreTagAsGenre}
            />
          ) : (
            <div className="border-y border-border-quiet px-5 py-10 text-center">
              <h3 className="m-0 font-display text-lg font-semibold text-text-primary">
                No tags in this view
              </h3>
              <p className="mx-auto mb-0 mt-2 max-w-md text-sm text-text-muted">
                Try another classification filter or a broader search.
              </p>
            </div>
          )}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <MonoLabel as="span">
              {formatNumber(items.length)} tags on this page
            </MonoLabel>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
              >
                Previous
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={data?.next_offset == null}
                onClick={() => {
                  if (data?.next_offset != null) setOffset(data.next_offset);
                }}
              >
                Next
              </Button>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
