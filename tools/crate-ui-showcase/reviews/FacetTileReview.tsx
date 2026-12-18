import { useTranslation } from "react-i18next";
import { GenreTileView } from "../../../app/listen/src/components/explore/GenreTileView";
import { FacetBackdropView } from "../../../app/listen/src/components/facet/FacetBackdropView";
import type { FacetTileData } from "../../../app/listen/src/components/facet/facet-types";
import { IMAGE_SAMPLES } from "../fixtures/image-identity";

/**
 * Mirrors Listen's FacetTile: kicker, name, artist count above zero, and the
 * cover, else a mosaic of the top artists, dimmed behind. The Explore and Home
 * reviews share it because review hosts do not resolve Listen's `@/` alias, so
 * the real FacetTile (navigation, `/api` photo URLs) cannot mount here. Fixture
 * photos replace the artist photo URLs; tiles with neither a cover nor artists
 * show no backdrop.
 */
export function FacetTileReview({
  tile,
  kicker,
  variant = "room",
  onOpen,
}: {
  tile: FacetTileData;
  kicker: string;
  variant?: "room" | "related";
  onOpen: () => void;
}) {
  const { t } = useTranslation();
  const hasBackdrop = Boolean(tile.cover_url) || tile.top_artist_ids.length > 0;

  return (
    <GenreTileView
      variant={variant}
      name={tile.name}
      kicker={kicker}
      detail={
        tile.artist_count > 0
          ? t("common.artistCountLabel", { count: tile.artist_count })
          : null
      }
      renderImage={
        hasBackdrop
          ? (className) => (
              <FacetBackdropView
                coverUrl={tile.cover_url}
                photoUrls={tile.top_artist_ids.map(
                  (artistId) => IMAGE_SAMPLES[artistId % IMAGE_SAMPLES.length]!,
                )}
                alt=""
                className={className}
                renderImage={({ src, alt, className: imageClassName }) => (
                  <img
                    src={src}
                    alt={alt}
                    aria-hidden="true"
                    decoding="async"
                    loading="lazy"
                    className={imageClassName}
                  />
                )}
              />
            )
          : undefined
      }
      onOpen={onOpen}
    />
  );
}

/** Fixture tile shaped like the API's `EntityTileResponse`; never fetched. */
export function facetTile(
  kind: FacetTileData["kind"],
  name: string,
  artist_count: number,
  backdrop: {
    cover?: number;
    artists?: number[];
    reason?: FacetTileData["reason"];
  } = {},
): FacetTileData {
  return {
    kind,
    slug: name.toLowerCase().replace(/[^a-z0-9]+/g, "-"),
    name,
    artist_count,
    cover_url:
      backdrop.cover == null
        ? null
        : IMAGE_SAMPLES[backdrop.cover % IMAGE_SAMPLES.length]!,
    top_artist_ids: backdrop.artists ?? [],
    ...(backdrop.reason ? { reason: backdrop.reason } : {}),
  };
}
