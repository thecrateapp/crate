import { useState } from "react";
import { ImageCropUpload } from "@/components/ImageCropUpload";
import {
  entityUrl,
  getEntity,
  removeEntityCover,
  type EntityKind,
  type MusicEntity,
} from "@/lib/entities-api";

type Props = {
  kind: EntityKind;
  entity: Pick<MusicEntity, "slug" | "name" | "cover_url">;
  readOnly?: boolean;
  onChanged: (entity: MusicEntity) => void;
};

/** Cover image of a scene or label: preview, crop-and-upload, and remove. */
export function EntityCoverField({
  kind,
  entity,
  readOnly = false,
  onChanged,
}: Props) {
  const [version, setVersion] = useState(0);
  const [broken, setBroken] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const showImage = Boolean(entity.cover_url) && !broken;

  function apply(updated: MusicEntity) {
    onChanged(updated);
    setBroken(false);
    setVersion((current) => current + 1);
  }

  async function reloadAfterUpload() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      apply(await getEntity(kind, entity.slug));
    } catch (failure) {
      setError(
        failure instanceof Error
          ? failure.message
          : "Could not update the cover.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="space-y-3 border-t border-border pt-4">
      <h3 className="font-display font-semibold">Cover image</h3>
      {error && (
        <p role="alert" className="text-sm text-state-warning-text">
          {error}
        </p>
      )}
      <div className="relative aspect-[2/1] overflow-hidden rounded-md border border-border-quiet bg-card">
        {showImage ? (
          <img
            key={version}
            src={`${entity.cover_url}${
              entity.cover_url?.includes("?") ? "&" : "?"
            }v=${version}`}
            alt={`${entity.name} cover`}
            className="h-full w-full object-cover"
            onError={() => setBroken(true)}
          />
        ) : (
          <p className="flex h-full items-center justify-center text-sm text-text-secondary">
            No cover image
          </p>
        )}
        {!readOnly && (
          <ImageCropUpload
            endpoint={`${entityUrl(kind, entity.slug)}/cover`}
            aspect={2}
            label={entity.cover_url ? "Replace cover" : "Upload cover"}
            onUploaded={() => void reloadAfterUpload()}
            onRemove={
              entity.cover_url
                ? async () => apply(await removeEntityCover(kind, entity.slug))
                : undefined
            }
            removeLabel="Remove cover"
            className="absolute bottom-2 right-2 z-10"
          />
        )}
      </div>
    </section>
  );
}
