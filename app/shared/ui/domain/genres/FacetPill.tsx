import { cn } from "@crate/ui/lib/cn";

export interface GenreFacetProfileItem {
  dimension: string;
  slug: string;
  name: string;
}

export function FacetPill({
  item,
  className,
}: {
  item: GenreFacetProfileItem;
  className?: string;
}) {
  const dimension = item.dimension.trim().toLowerCase();
  const name = item.name.trim().toLowerCase();
  if (!dimension || !name) return null;

  return (
    <span
      data-slot="facet-pill"
      className={cn(
        "inline-flex min-h-8 min-w-0 max-w-full items-center gap-2 rounded-full border border-border-quiet px-3 py-1 font-mono text-filter-chip font-normal tracking-chip",
        className,
      )}
    >
      {/* The pill text itself is the accessible name: "dimension: value".
          The separator is announced but hidden visually; the divider is the
          visible separator. sr-only is out of flow, so the flex gap is kept. */}
      <span className="min-w-0 truncate">{dimension}</span>
      <span className="sr-only">: </span>
      <span className="crate-facet-pill-value shrink-0 border-l border-border-quiet pl-2">
        {name}
      </span>
    </span>
  );
}

export function FacetPillRow({
  items,
  max = 6,
  className,
}: {
  items: GenreFacetProfileItem[];
  max?: number;
  className?: string;
}) {
  if (!items.length) return null;
  const hidden = items.length - max;
  return (
    <div
      className={cn(
        "flex w-full min-w-0 max-w-full flex-wrap gap-1.5",
        className,
      )}
      data-slot="facet-pill-row"
    >
      {items.slice(0, max).map((item) => (
        <FacetPill key={`${item.dimension}:${item.slug}`} item={item} />
      ))}
      {hidden > 0 ? (
        <span
          data-slot="facet-pill-overflow"
          className="inline-flex min-h-8 items-center rounded-full border border-dashed border-border-quiet px-3 py-1 font-mono text-filter-chip font-normal tracking-chip"
        >
          +{hidden}
          <span className="sr-only"> more facets</span>
        </span>
      ) : null}
    </div>
  );
}
