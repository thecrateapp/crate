import { useState } from "react";
import { Link } from "react-router";
import { cn } from "@crate/ui/lib/cn";

export interface GenreFacetProfileItem {
  dimension: string;
  slug: string;
  name: string;
  /** When set, the whole pill links there (entities such as scenes and labels). */
  href?: string;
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

  const pillClass = cn(
    "inline-flex min-h-8 min-w-0 max-w-full items-center gap-2 rounded-full border border-border-quiet px-3 py-1 font-mono text-filter-chip font-normal tracking-chip",
    item.href && "transition-colors hover:border-border-subtle hover:text-text-primary",
    className,
  );
  // The pill text itself is the accessible name: "dimension: value".
  // The separator is announced but hidden visually; the divider is the
  // visible separator. sr-only is out of flow, so the flex gap is kept.
  const content = (
    <>
      <span className="min-w-0 truncate">{dimension}</span>
      <span className="sr-only">: </span>
      <span className="crate-facet-pill-value shrink-0 border-l border-border-quiet pl-2">
        {name}
      </span>
    </>
  );

  return item.href ? (
    <Link data-slot="facet-pill" to={item.href} className={pillClass}>
      {content}
    </Link>
  ) : (
    <span data-slot="facet-pill" className={pillClass}>
      {content}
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
  const [expanded, setExpanded] = useState(false);
  if (!items.length) return null;
  const hidden = items.length - max;
  const visible = expanded ? items : items.slice(0, max);
  return (
    <div
      className={cn(
        "flex w-full min-w-0 max-w-full flex-wrap gap-1.5",
        className,
      )}
      data-slot="facet-pill-row"
    >
      {visible.map((item) => (
        <FacetPill key={`${item.dimension}:${item.slug}`} item={item} />
      ))}
      {hidden > 0 ? (
        <button
          type="button"
          data-slot="facet-pill-overflow"
          aria-expanded={expanded}
          onClick={() => setExpanded((open) => !open)}
          className="inline-flex min-h-8 cursor-pointer items-center rounded-full border border-dashed border-border-quiet bg-transparent px-3 py-1 font-mono text-filter-chip font-normal tracking-chip text-inherit transition-colors hover:border-border-subtle hover:text-text-primary"
        >
          {expanded ? (
            <>
              <span aria-hidden="true">−</span>
              <span className="sr-only">Show fewer facets</span>
            </>
          ) : (
            <>
              +{hidden}{" "}
              <span className="sr-only">more facets</span>
            </>
          )}
        </button>
      ) : null}
    </div>
  );
}
