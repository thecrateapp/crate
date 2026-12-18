import { useMemo } from "react";
import { useNavigate, useParams } from "react-router";
import { useTranslation } from "react-i18next";
import { BackLink } from "@crate/ui/domain/navigation/BackLink";
import { ErrorState } from "@crate/ui/domain/states";

import { BrowseReadState } from "@/components/explore/ExploreBrowseViews";
import { FacetPage } from "@/components/facet/FacetPage";
import { buildFacetPageModel } from "@/components/facet/facet-page-model";
import type { EntityKind } from "@/components/facet/facet-types";
import { useEntityPage } from "@/components/facet/use-entity-page";
import { useFacetPageActions } from "@/components/facet/use-facet-page-actions";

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
      <FacetPage model={model} actions={actions} />
    </div>
  );
}
