import { CrateImage } from "@/components/artwork/CrateImage";
import { artistPhotoApiUrl } from "@/lib/library-routes";

import {
  FacetBackdropView,
  type FacetBackdropImageProps,
} from "./FacetBackdropView";

export type FacetBackdropVariant = "hero" | "tile";

/**
 * The hero loads its cover eagerly at high priority with large photos. A tile
 * backdrop is decorative and dimmed below the hero: lazy, never high
 * priority, with photos sized for a tile cell. The tile cover keeps the size
 * the API sends, since Listen has no helper for scene and label cover sizes.
 */
const VARIANTS = {
  hero: { photoSize: 640, lazy: false },
  tile: { photoSize: 256, lazy: true },
} as const;

function crateImageRenderer(lazy: boolean) {
  return function renderCrateImage({
    src,
    alt,
    className,
    priority,
    onError,
  }: FacetBackdropImageProps) {
    return (
      <CrateImage
        src={src}
        alt={alt}
        aria-hidden={lazy ? "true" : undefined}
        decoding="async"
        loading={lazy ? "lazy" : undefined}
        fetchPriority={priority && !lazy ? "high" : undefined}
        className={className}
        onError={onError}
      />
    );
  };
}

const RENDERERS = {
  hero: crateImageRenderer(VARIANTS.hero.lazy),
  tile: crateImageRenderer(VARIANTS.tile.lazy),
};

/**
 * Hero artwork for scene and label pages, also dimmed behind context tiles:
 * the managed cover while it loads, and, when it is absent or fails, a mosaic
 * of up to four member photos.
 */
export function FacetBackdrop({
  coverUrl,
  artistIds,
  alt,
  className,
  variant = "hero",
}: {
  coverUrl: string | null;
  artistIds: number[];
  alt: string;
  className: string;
  variant?: FacetBackdropVariant;
}) {
  const { photoSize } = VARIANTS[variant];
  return (
    <FacetBackdropView
      coverUrl={coverUrl}
      photoUrls={artistIds.map((artistId) =>
        artistPhotoApiUrl({ artistId }, { size: photoSize, format: "webp" }),
      )}
      alt={alt}
      className={className}
      renderImage={RENDERERS[variant]}
    />
  );
}
