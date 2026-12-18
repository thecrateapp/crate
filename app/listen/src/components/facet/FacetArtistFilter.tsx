import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { EmptyState } from "@crate/ui/domain/states";
import { SegmentedControl } from "@crate/ui/primitives/SegmentedControl";

import { BrowseReadState } from "@/components/explore/ExploreBrowseViews";

import type { FacetArtistFilter, FacetSummary } from "./facet-types";
import { showsFacetArtistFilter, showsNewToYou } from "./use-facet-artists";

/** A filtered artist read, already adapted to the page's artist cards. */
export interface FacetFilteredArtists<T> {
  items: T[] | null;
  error: string | null;
  refetch: () => void;
}

/** What a facet page needs to render the listening line and the filter. */
export interface FacetListening<T> {
  summary: FacetSummary | null;
  filter: FacetArtistFilter;
  onFilterChange: (filter: FacetArtistFilter) => void;
  filtered: FacetFilteredArtists<T>;
}

/**
 * All, Heard and New to you over the artist list. Heard and New are all time
 * (the group label says so); hidden without plays, and New to you is hidden
 * when every artist has been heard.
 */
export function FacetArtistFilterControl({
  summary,
  value,
  onChange,
}: {
  summary: FacetSummary | null;
  value: FacetArtistFilter;
  onChange: (filter: FacetArtistFilter) => void;
}) {
  const { t } = useTranslation();
  if (!showsFacetArtistFilter(summary)) return null;
  const items: { value: FacetArtistFilter; label: string }[] = [
    { value: "all", label: t("facet.filter.all") },
    { value: "heard", label: t("facet.filter.heard") },
  ];
  if (showsNewToYou(summary)) {
    items.push({ value: "new", label: t("facet.filter.new") });
  }
  return (
    <SegmentedControl<FacetArtistFilter>
      items={items}
      value={value}
      onValueChange={onChange}
      as="radio"
      size="sm"
      label={t("facet.filter.label")}
    />
  );
}

/**
 * The visible all-time note for the artists section header while the filter
 * shows: the line above counts 90 days, the chips count all time.
 */
export function useFacetArtistFilterCaption(
  summary: FacetSummary | null | undefined,
): string | undefined {
  const { t } = useTranslation();
  return summary !== undefined && showsFacetArtistFilter(summary)
    ? t("facet.filter.allTime")
    : undefined;
}

/**
 * The artist grid under the filter: the loaded artists on All, otherwise the
 * filtered read, with its loading, retry and empty states. The loaded artists
 * never stand in for a filtered list that is still loading.
 */
export function FacetFilteredArtistsBody<T>({
  filter,
  all,
  filtered,
  limit,
  renderGrid,
}: {
  filter: FacetArtistFilter;
  all: T[];
  filtered: FacetFilteredArtists<T>;
  limit?: number;
  renderGrid: (items: T[]) => ReactNode;
}) {
  const { t } = useTranslation();
  if (filter === "all") return <>{renderGrid(all)}</>;
  if (!filtered.items) {
    return (
      <BrowseReadState
        loading={!filtered.error}
        error={filtered.error}
        onRetry={filtered.refetch}
      />
    );
  }
  if (!filtered.items.length) {
    return <EmptyState message={t("facet.filter.empty", { filter })} />;
  }
  const items =
    limit === undefined ? filtered.items : filtered.items.slice(0, limit);
  return <>{renderGrid(items)}</>;
}
