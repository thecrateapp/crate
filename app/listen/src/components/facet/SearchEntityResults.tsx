import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";
import { MediaGrid, SectionHeader } from "@crate/ui/domain/lists";

import { GenreTileView } from "@/components/explore/GenreTileView";
import { facetPagePath } from "@/lib/facet-routes";

import type { EntityKind } from "./facet-types";
import type { EntityListItem, EntitySearchResults } from "./use-entity-search";

function EntitySection({
  kind,
  title,
  items,
}: {
  kind: EntityKind;
  title: string;
  items: EntityListItem[];
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();

  if (items.length === 0) return null;
  return (
    <section className="space-y-3">
      <SectionHeader title={title} />
      <MediaGrid>
        {items.map((item) => (
          <GenreTileView
            key={item.slug}
            variant="related"
            kicker={t(`facet.kind.${kind}`)}
            name={item.name}
            detail={t("common.artistCountLabel", { count: item.artist_count })}
            onOpen={() => void navigate(facetPagePath(kind, item.slug))}
          />
        ))}
      </MediaGrid>
    </section>
  );
}

/** Scenes and labels matching a search, each as a row of related-style tiles. */
export function SearchEntityResults({ scenes, labels }: EntitySearchResults) {
  const { t } = useTranslation();

  return (
    <>
      <EntitySection
        kind="scene"
        title={t("search.sections.scenes")}
        items={scenes}
      />
      <EntitySection
        kind="label"
        title={t("search.sections.labels")}
        items={labels}
      />
    </>
  );
}
