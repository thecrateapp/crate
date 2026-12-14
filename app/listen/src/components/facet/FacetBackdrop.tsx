import { CrateImage } from "@/components/artwork/CrateImage";
import { artistPhotoApiUrl } from "@/lib/library-routes";

import {
  FacetBackdropView,
  type FacetBackdropImageProps,
} from "./FacetBackdropView";

function renderCrateImage({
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
      decoding="async"
      fetchPriority={priority ? "high" : undefined}
      className={className}
      onError={onError}
    />
  );
}

function renderLowPriorityImage(props: FacetBackdropImageProps) {
  return renderCrateImage({ ...props, priority: false });
}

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
  priority = true,
}: {
  coverUrl: string | null;
  artistIds: number[];
  alt: string;
  className: string;
  /** False below the hero, so a tile cover never competes with it. */
  priority?: boolean;
}) {
  return (
    <FacetBackdropView
      coverUrl={coverUrl}
      photoUrls={artistIds.map((artistId) =>
        artistPhotoApiUrl({ artistId }, { size: 640, format: "webp" }),
      )}
      alt={alt}
      className={className}
      renderImage={priority ? renderCrateImage : renderLowPriorityImage}
    />
  );
}
