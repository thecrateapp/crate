import { GenrePill } from "@crate/ui/domain/genres/GenrePill";
import { HairlineList, HairlineRow } from "@crate/ui/primitives/HairlineList";
import { Button } from "@crate/ui/shadcn/button";
import { ArtistFacetAssignmentRow } from "./ArtistFacetAssignmentRow";
import { GenreManagementSection } from "./GenreManagementSection";
import { facetKey, sourceKey, type FacetSource } from "./facet-types";

const SOURCE_SECTIONS = [
  { kind: "artist", title: "Artists" },
  { kind: "hybrid", title: "Hybrid tags" },
] as const;

/**
 * Artist and hybrid-tag sources of the selected facet value, one section each.
 * Artist rows (curated, hybrid-tag and catalog values) are read-only here; only
 * hybrid tags open the assignment editor.
 */
export function FacetSourceSections({
  sources,
  selectedKey,
  canCurate,
  canManageCatalog = false,
  onEdit,
}: {
  sources: FacetSource[];
  selectedKey: string;
  canCurate: boolean;
  canManageCatalog?: boolean;
  onEdit: (source: FacetSource) => void;
}) {
  return (
    <div className="space-y-5">
      {SOURCE_SECTIONS.map(({ kind, title }) => {
        const rows = sources.filter((source) => source.kind === kind);
        return (
          <GenreManagementSection key={kind} title={title}>
            {rows.length ? (
              <HairlineList as="ul" label={title}>
                {rows.map((source) =>
                  source.kind === "artist" ? (
                    <li
                      key={sourceKey(source)}
                      className="list-none border-b border-border-quiet-subtle"
                    >
                      <ArtistFacetAssignmentRow
                        name={source.name}
                        artistId={source.artist_id ?? undefined}
                        artistSlug={source.artist_slug ?? undefined}
                        facets={source.facets.filter(
                          (facet) => facetKey(facet) === selectedKey,
                        )}
                        canManageCatalog={canManageCatalog}
                      />
                    </li>
                  ) : (
                    <HairlineRow
                      key={sourceKey(source)}
                      truncate={false}
                      trailing={
                        canCurate && (
                          <Button
                            variant="ghost"
                            size="sm"
                            aria-label={`Edit facets for ${source.name}`}
                            onClick={() => onEdit(source)}
                          >
                            Edit facets
                          </Button>
                        )
                      }
                    >
                      <span className="flex flex-wrap items-center gap-2">
                        <GenrePill item={source} />
                        {source.canonical_name && (
                          <span className="text-sm text-text-muted">
                            Hybrid mapping · mapped to {source.canonical_name}
                          </span>
                        )}
                      </span>
                    </HairlineRow>
                  ),
                )}
              </HairlineList>
            ) : (
              <p className="m-0 text-sm text-text-muted">
                No {title.toLowerCase()} assigned on this page.
              </p>
            )}
          </GenreManagementSection>
        );
      })}
    </div>
  );
}
