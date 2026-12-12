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

/**
 * Hero artwork for scene and label pages: the managed cover while it loads,
 * and, when it is absent or fails, a mosaic of up to four member photos.
 */
export function FacetBackdrop({
  coverUrl,
  artistIds,
  alt,
  className,
}: {
  coverUrl: string | null;
  artistIds: number[];
  alt: string;
  className: string;
}) {
  return (
    <FacetBackdropView
      coverUrl={coverUrl}
      photoUrls={artistIds.map((artistId) =>
        artistPhotoApiUrl({ artistId }, { size: 640, format: "webp" }),
      )}
      alt={alt}
      className={className}
      renderImage={renderCrateImage}
    />
  );
}
