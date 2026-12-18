import { useMemo } from "react";
import { useNavigate, useParams } from "react-router";
import { useTranslation } from "react-i18next";
import { BackLink } from "@crate/ui/domain/navigation/BackLink";
import { ErrorState } from "@crate/ui/domain/states";

import { BrowseReadState } from "@/components/explore/ExploreBrowseViews";
import { FacetPage } from "@/components/facet/FacetPage";
import {
  buildFacetPageModel,
  toFacetMembers,
} from "@/components/facet/facet-page-model";
import type { EntityKind, EntityMember } from "@/components/facet/facet-types";
import { useEntityPage } from "@/components/facet/use-entity-page";
import {
  useFacetArtistFilter,
  useFacetArtists,
} from "@/components/facet/use-facet-artists";
import { useFacetPageActions } from "@/components/facet/use-facet-page-actions";
import { useFacetSummary } from "@/components/facet/use-facet-summary";

/** `/scenes/:slug` and `/labels/:slug`; the slug may be an alias. */
export function FacetEntityPage({ kind }: { kind: EntityKind }) {
  const { slug = "" } = useParams();
  const navigate = useNavigate();
  const { t } = useTranslation();
  const page = useEntityPage(kind, slug);
  const model = useMemo(
    () => (page.data ? buildFacetPageModel(kind, page.data, t) : null),
    [kind, page.data, t],
  );
  const actions = useFacetPageActions({
    kind,
    slug: model?.slug ?? slug,
    name: model?.name ?? "",
    imageUrl: model?.coverUrl ?? null,
  });
  // The canonical slug once the page resolves an alias; nothing before that.
  const facetSlug = model?.slug ?? "";
  const { summary } = useFacetSummary(kind, facetSlug);
  const { filter, setFilter } = useFacetArtistFilter(kind, facetSlug, summary);
  const filtered = useFacetArtists<EntityMember>(kind, facetSlug, filter);
  const filteredMembers = useMemo(
    () => (filtered.artists ? toFacetMembers(filtered.artists) : null),
    [filtered.artists],
  );

  if (!model && (page.loading || (page.error && page.status !== 404))) {
    return (
      <BrowseReadState
        loading={page.loading}
        error={page.error}
        onRetry={page.refetch}
      />
    );
  }
  if (!model) {
    return (
      <ErrorState
        kind="notFound"
        title={t("facet.notFound", { kind })}
        action={
          <BackLink
            variant="icon"
            label={t("common.back")}
            onClick={() => navigate("/explore")}
          />
        }
      />
    );
  }

  return (
    <div className="space-y-6">
      <BrowseReadState error={page.error} onRetry={page.refetch} />
      <FacetPage
        model={model}
        actions={actions}
        listening={{
          summary,
          filter,
          onFilterChange: setFilter,
          filtered: {
            items: filteredMembers,
            error: filtered.error,
            refetch: filtered.refetch,
          },
        }}
      />
    </div>
  );
}
