import { useState } from "react";
import { cn } from "@crate/ui/lib/cn";

import { CrateImage } from "@/components/artwork/CrateImage";
import { artistPhotoApiUrl } from "@/lib/library-routes";

const MOSAIC_LIMIT = 4;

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
  const [failedCoverUrl, setFailedCoverUrl] = useState<string | null>(null);

  if (coverUrl && failedCoverUrl !== coverUrl) {
    return (
      <CrateImage
        key={coverUrl}
        src={coverUrl}
        alt={alt}
        decoding="async"
        fetchPriority="high"
        className={className}
        onError={() => setFailedCoverUrl(coverUrl)}
      />
    );
  }

  const cells = artistIds.slice(0, MOSAIC_LIMIT);
  if (!cells.length) return null;
  return (
    <div
      aria-hidden="true"
      className={cn(className, "grid grid-cols-2 grid-rows-2")}
    >
      {cells.map((artistId) => (
        <CrateImage
          key={artistId}
          src={artistPhotoApiUrl({ artistId }, { size: 640, format: "webp" })}
          alt=""
          decoding="async"
          className="size-full object-cover"
        />
      ))}
    </div>
  );
}
