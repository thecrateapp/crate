import { useState } from "react";
import { ImageCropUpload } from "@/components/ImageCropUpload";
import {
  entityUrl,
  getEntity,
  type EntityKind,
  type MusicEntity,
} from "@/lib/entities-api";

type Props = {
  kind: EntityKind;
  entity: Pick<MusicEntity, "slug" | "name" | "cover_url">;
  readOnly?: boolean;
  onChanged: (entity: MusicEntity) => void;
};

/** Cover image of a scene or label: preview and crop-and-upload. */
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

  async function run(operation: () => Promise<MusicEntity>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      onChanged(await operation());
      setBroken(false);
      setVersion((current) => current + 1);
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
            onUploaded={() => void run(() => getEntity(kind, entity.slug))}
            className="absolute bottom-2 right-2 z-10"
          />
        )}
      </div>
    </section>
  );
}
