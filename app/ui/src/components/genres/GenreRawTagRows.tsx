import { Link } from "react-router";
import { FacetPill } from "@crate/ui/domain/genres/FacetPill";
import { GenrePill } from "@crate/ui/domain/genres/GenrePill";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Button } from "@crate/ui/shadcn/button";
import { formatNumber } from "@/lib/utils";
import type { GenreRawTag } from "./GenreTagsPane";
import { RawTagActions } from "./RawTagActions";

const TAG_STATUS_LABEL: Record<GenreRawTag["status"], string> = {
  mapped: "mapped",
  unmapped: "unmapped",
  hybrid: "hybrid",
  facet: "facet-only",
  ignored: "ignored",
};

const TAG_STATUS_TONE = {
  mapped: "accent",
  unmapped: "warning",
  hybrid: "accent",
  facet: "neutral",
  ignored: "neutral",
} as const;

const TAG_STATUS_HAIRLINE: Record<GenreRawTag["status"], string> = {
  mapped: "before:bg-accent-action-hi",
  unmapped: "before:bg-state-warning",
  hybrid: "before:bg-accent-action-hi",
  facet: "before:bg-text-subtle",
  ignored: "before:bg-border-quiet",
};

export function TagStatusRows({
  items,
  canCurate,
  canSuggest,
  busy,
  showStatusHairline,
  onClassify,
  onInfer,
  onDelete,
  onIgnore,
  onRestore,
}: {
  items: GenreRawTag[];
  canCurate: boolean;
  canSuggest: boolean;
  busy: Record<string, string>;
  showStatusHairline: boolean;
  onClassify: (tag: GenreRawTag) => void;
  onInfer: (tag: GenreRawTag) => void;
  onDelete: (tag: GenreRawTag) => void;
  onIgnore: (tag: GenreRawTag) => void;
  onRestore: (tag: GenreRawTag) => void;
}) {
  return (
    <div className="grid grid-cols-1 gap-x-5 md:grid-cols-2 2xl:grid-cols-3">
      {items.map((tag) => (
        <GenreRawTagRow
          key={tag.id}
          tag={tag}
          canCurate={canCurate}
          canSuggest={canSuggest}
          busy={busy[tag.slug]}
          showStatusHairline={showStatusHairline}
          onClassify={onClassify}
          onInfer={onInfer}
          onDelete={onDelete}
          onIgnore={onIgnore}
          onRestore={onRestore}
        />
      ))}
    </div>
  );
}

function GenreRawTagRow({
  tag,
  canCurate,
  canSuggest,
  busy,
  showStatusHairline,
  onClassify,
  onInfer,
  onDelete,
  onIgnore,
  onRestore,
}: {
  tag: GenreRawTag;
  canCurate: boolean;
  canSuggest: boolean;
  busy?: string;
  showStatusHairline: boolean;
  onClassify: (tag: GenreRawTag) => void;
  onInfer: (tag: GenreRawTag) => void;
  onDelete: (tag: GenreRawTag) => void;
  onIgnore: (tag: GenreRawTag) => void;
  onRestore: (tag: GenreRawTag) => void;
}) {
  const hairline = showStatusHairline
    ? `relative pl-3 before:absolute before:inset-y-2 before:left-0 before:w-0.5 before:content-[''] ${TAG_STATUS_HAIRLINE[tag.status]}`
    : "";
  const hasAssignment =
    Boolean(tag.canonical_slug && tag.canonical_name) || tag.facets.length > 0;

  return (
    <article
      className={`flex min-h-[92px] min-w-0 flex-col justify-between gap-2 border-b border-border-quiet py-2.5 ${hairline}`}
    >
      <div className="min-w-0">
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2">
            <h3 className="m-0 truncate font-display text-sm font-semibold text-text-primary">
              {tag.name}
            </h3>
            <InfoBadge tone={TAG_STATUS_TONE[tag.status]}>
              {TAG_STATUS_LABEL[tag.status]}
            </InfoBadge>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {canCurate ? (
              <RawTagActions
                tag={tag}
                canSuggest={canSuggest}
                busy={busy}
                onClassify={onClassify}
                onInfer={onInfer}
                onDelete={onDelete}
                onIgnore={onIgnore}
              />
            ) : null}
            {canCurate &&
            (tag.status === "facet" || tag.status === "ignored") ? (
              <Button
                size="sm"
                variant="outline"
                onClick={() => onRestore(tag)}
              >
                {tag.status === "facet"
                  ? "Restore as genre tag"
                  : "Restore as unmapped"}
              </Button>
            ) : null}
          </div>
        </div>
        {hasAssignment ? (
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            {tag.canonical_slug && tag.canonical_name ? (
              <Link
                to={{
                  pathname: "/genres",
                  search: `?view=taxonomy&genre=${encodeURIComponent(tag.canonical_slug)}`,
                }}
                aria-label={`Open canonical genre ${tag.canonical_name}`}
                className="rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-action"
              >
                <GenrePill
                  item={{
                    slug: tag.canonical_slug,
                    name: tag.canonical_name,
                  }}
                />
              </Link>
            ) : null}
            {tag.facets.map((facet) => (
              <Link
                key={`${facet.dimension}:${facet.slug}`}
                to={{
                  pathname: "/genres",
                  search: `?view=facets&facet=${facet.dimension}:${facet.slug}`,
                }}
                aria-label={`Review ${facet.dimension} facet ${facet.name}`}
                className="rounded-full focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent-action"
              >
                <FacetPill item={facet} />
              </Link>
            ))}
          </div>
        ) : null}
      </div>
      <div className="flex min-w-0 items-center justify-between gap-3">
        <MonoLabel as="p" className="mb-0 truncate">
          {formatNumber(tag.artist_count)} artists ·{" "}
          {formatNumber(tag.album_count)} albums
        </MonoLabel>
      </div>
    </article>
  );
}
