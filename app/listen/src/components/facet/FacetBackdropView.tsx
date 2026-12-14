import { Fragment, useState, type ReactNode } from "react";
import { cn } from "@crate/ui/lib/cn";

const MOSAIC_LIMIT = 4;

/**
 * Grid template per cell count, so every photo fills its area. Three photos
 * give the first one the whole left column. Written out in full so Tailwind
 * sees each class.
 */
const MOSAIC_LAYOUT: Record<number, string> = {
  1: "grid-cols-1 grid-rows-1",
  2: "grid-cols-2 grid-rows-1",
  3: "grid-cols-2 grid-rows-2",
  4: "grid-cols-2 grid-rows-2",
};

export interface FacetBackdropImageProps {
  src: string;
  alt: string;
  className: string;
  /** True for the cover, which is the hero's largest image. */
  priority: boolean;
  onError?: () => void;
}

/**
 * The cover, else a mosaic of up to four member photos that fills the area
 * (one photo, two columns, a tall photo beside two, or 2x2), else nothing.
 * Image loading and photo URLs are injected so the showcase mounts the same
 * view without the artwork manager or `/api` URLs.
 */
export function FacetBackdropView({
  coverUrl,
  photoUrls,
  alt,
  className,
  renderImage,
}: {
  coverUrl: string | null;
  photoUrls: string[];
  alt: string;
  className: string;
  renderImage: (props: FacetBackdropImageProps) => ReactNode;
}) {
  const [failedCoverUrl, setFailedCoverUrl] = useState<string | null>(null);

  if (coverUrl && failedCoverUrl !== coverUrl) {
    return (
      <Fragment key={coverUrl}>
        {renderImage({
          src: coverUrl,
          alt,
          className,
          priority: true,
          onError: () => setFailedCoverUrl(coverUrl),
        })}
      </Fragment>
    );
  }

  const cells = photoUrls.slice(0, MOSAIC_LIMIT);
  if (!cells.length) return null;
  return (
    <div
      aria-hidden="true"
      data-mosaic-count={cells.length}
      className={cn(className, "grid", MOSAIC_LAYOUT[cells.length])}
    >
      {cells.map((src, index) => (
        <Fragment key={`${index}:${src}`}>
          {renderImage({
            src,
            alt: "",
            className: cn(
              "size-full object-cover",
              cells.length === 3 && index === 0 && "row-span-2",
            ),
            priority: false,
          })}
        </Fragment>
      ))}
    </div>
  );
}
