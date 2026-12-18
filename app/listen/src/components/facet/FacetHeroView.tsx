import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { PageHero } from "@crate/ui/domain/hero";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";

export interface FacetHeroCounts {
  artists?: number;
  albums?: number;
  tracks?: number;
}

/**
 * The editorial hero shared by genre, scene and label pages; managed artwork
 * and action authority are injected. A count renders only when its key is
 * present, so zero still shows while an unknown count stays out.
 */
export function FacetHeroView({
  name,
  eyebrow,
  subtitle,
  description,
  counts,
  renderImage,
  actions,
}: {
  name: string;
  eyebrow?: string;
  subtitle?: string | null;
  description?: string | null;
  counts: FacetHeroCounts;
  renderImage?: (className: string) => ReactNode;
  actions?: ReactNode;
}) {
  const { t } = useTranslation();
  const meta: ReactNode[] = [];
  if (counts.artists !== undefined)
    meta.push(
      <MonoLabel as="span" key="artists">
        {t("common.artistCountLabel", { count: counts.artists })}
      </MonoLabel>,
    );
  if (counts.albums !== undefined)
    meta.push(
      <MonoLabel as="span" key="albums">
        {t("common.albumCountLabel", { count: counts.albums })}
      </MonoLabel>,
    );
  if (counts.tracks !== undefined)
    meta.push(
      <MonoLabel as="span" key="tracks">
        {t("common.trackCountLabel", { count: counts.tracks })}
      </MonoLabel>,
    );

  return (
    <PageHero
      variant="editorial"
      bleed
      title={name}
      eyebrow={eyebrow}
      subtitle={subtitle}
      description={description}
      meta={meta}
      background={{
        treatment: "vivid",
        render: (className) => renderImage?.(className) ?? null,
        overlay: (
          <>
            <div className="explore-genre-hero-scrim absolute inset-0" />
            <div className="explore-genre-hero-gradient absolute inset-0" />
          </>
        ),
      }}
      actions={actions}
    />
  );
}
