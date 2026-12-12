import { Fragment, useState, type ReactNode } from "react";
import { cn } from "@crate/ui/lib/cn";

const MOSAIC_LIMIT = 4;

export interface FacetBackdropImageProps {
  src: string;
  alt: string;
  className: string;
  /** True for the cover, which is the hero's largest image. */
  priority: boolean;
  onError?: () => void;
}

/**
 * The cover, else a 2x2 mosaic of up to four member photos, else nothing.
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
      className={cn(className, "grid grid-cols-2 grid-rows-2")}
    >
      {cells.map((src, index) => (
        <Fragment key={`${index}:${src}`}>
          {renderImage({
            src,
            alt: "",
            className: "size-full object-cover",
            priority: false,
          })}
        </Fragment>
      ))}
    </div>
  );
}
