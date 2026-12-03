import { useMemo } from "react";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { OpsRefreshNotice } from "@/components/admin/ops-surfaces";
import { useApi } from "@/hooks/use-api";
import { formatNumber } from "@/lib/utils";
import type { TaxonomyTree } from "./GenreTaxonomyTree";

export function GenreTaxonomyGrid({
  filter,
  hideEmpty,
  onSelectGenre,
}: {
  filter: string;
  hideEmpty: boolean;
  onSelectGenre: (slug: string) => void;
}) {
  const { data, loading, error, refetch } = useApi<TaxonomyTree>(
    "/api/genres/taxonomy/tree",
  );
  const nodes = useMemo(() => {
    const query = filter.trim().toLocaleLowerCase();
    return (data?.nodes ?? [])
      .filter((node) => {
        const matches =
          !query ||
          node.name.toLocaleLowerCase().includes(query) ||
          node.slug.toLocaleLowerCase().includes(query) ||
          node.alias_names.some((alias) =>
            alias.toLocaleLowerCase().includes(query),
          );
        return (
          matches &&
          (!hideEmpty || node.artist_count > 0 || node.album_count > 0)
        );
      })
      .sort((left, right) => left.name.localeCompare(right.name));
  }, [data?.nodes, filter, hideEmpty]);
  const nodesBySlug = useMemo(
    () => new Map((data?.nodes ?? []).map((node) => [node.slug, node])),
    [data?.nodes],
  );

  if (error && !data) {
    return (
      <OpsRefreshNotice
        message="Could not load canonical taxonomy genres. Try again."
        onRetry={refetch}
      />
    );
  }
  if (loading && !data) {
    return (
      <p role="status" className="m-0 py-6 text-sm text-text-muted">
        Loading taxonomy genres…
      </p>
    );
  }

  return (
    <section
      aria-label="Canonical taxonomy genres"
      className="min-w-0 space-y-4"
    >
      {error ? (
        <OpsRefreshNotice
          message="Could not refresh taxonomy genres. Showing the last successful results."
          onRetry={refetch}
        />
      ) : null}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <MonoLabel as="p" className="m-0">
          {formatNumber(nodes.length)} canonical genres
        </MonoLabel>
      </div>
      {nodes.length ? (
        <div className="grid grid-cols-1 gap-x-5 md:grid-cols-2 xl:grid-cols-3">
          {nodes.map((node) => (
            <button
              key={node.slug}
              type="button"
              onClick={() => onSelectGenre(node.slug)}
              className="group flex h-full min-w-0 flex-col items-start border-b border-border-quiet py-3 text-left transition-colors"
            >
              <span className="flex w-full min-w-0 items-center justify-between gap-3">
                <span className="min-w-0 truncate font-display text-sm font-semibold text-accent-action-hi">
                  {node.name}
                </span>
                {node.origin === "core" ? <InfoBadge>core</InfoBadge> : null}
              </span>
              {node.parent_slugs.length || node.alias_names.length ? (
                <span className="mt-3 flex min-w-0 flex-col gap-1 text-xs text-text-muted">
                  {node.parent_slugs.length ? (
                    <span className="min-w-0">
                      <MonoLabel as="span" size="label">
                        {node.parent_slugs.length === 1 ? "Parent" : "Parents"}
                      </MonoLabel>
                      <span className="ml-2">
                        {node.parent_slugs
                          .map((slug) => nodesBySlug.get(slug)?.name ?? slug)
                          .join(" · ")}
                      </span>
                    </span>
                  ) : null}
                  {node.alias_names.length ? (
                    <span
                      className="min-w-0 truncate"
                      title={node.alias_names.join(" · ")}
                    >
                      <MonoLabel as="span" size="label">
                        Aliases
                      </MonoLabel>
                      <span className="ml-2">
                        {node.alias_names.slice(0, 3).join(" · ")}
                        {node.alias_names.length > 3
                          ? ` · +${node.alias_names.length - 3}`
                          : ""}
                      </span>
                    </span>
                  ) : null}
                </span>
              ) : null}
              <MonoLabel as="span" className="mt-3">
                {formatNumber(node.artist_count)} artists ·{" "}
                {formatNumber(node.album_count)} albums
              </MonoLabel>
            </button>
          ))}
        </div>
      ) : (
        <div className="border-y border-border-quiet px-5 py-10 text-center">
          <h3 className="m-0 font-display text-lg font-semibold text-text-primary">
            No canonical genres match this search
          </h3>
          <p className="mx-auto mb-0 mt-2 max-w-md text-sm text-text-muted">
            Raw library tags are managed in the Tags tab.
          </p>
        </div>
      )}
    </section>
  );
}
