import { useState } from "react";
import { toast } from "sonner";
import { AdminSelect } from "@crate/ui/composites/AdminSelect";
import {
  AppModal,
  ModalBody,
  ModalFooter,
} from "@crate/ui/primitives/AppModal";
import { FormField } from "@crate/ui/primitives/FormField";
import { Button } from "@crate/ui/shadcn/button";
import { ApiError, api } from "@/lib/api";

type GenreOption = { slug: string; name: string };

export function GenreMergeDialog({
  source,
  genres,
  initialTargetSlug,
  onClose,
  onMerged,
}: {
  source: GenreOption;
  genres: GenreOption[];
  initialTargetSlug?: string;
  onClose: () => void;
  onMerged: (targetSlug: string) => void;
}) {
  const [targetSlug, setTargetSlug] = useState(initialTargetSlug ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const target = genres.find((genre) => genre.slug === targetSlug);

  async function merge() {
    if (!target || saving) return;
    setSaving(true);
    setError("");
    try {
      await api(
        `/api/genres/taxonomy/${encodeURIComponent(source.slug)}/merge`,
        "POST",
        { target_slug: target.slug },
      );
      toast.success(`${source.name} merged into ${target.name}`);
      onMerged(target.slug);
    } catch (failure) {
      setError(
        failure instanceof ApiError
          ? failure.message
          : "Could not merge these genres.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <AppModal
      open
      onClose={onClose}
      closeDisabled={saving}
      closeOnEscape={!saving}
      closeOnOverlay={!saving}
      title={`Merge ${source.name}`}
      eyebrow="Genre taxonomy"
      description="Choose the genre to keep. The source becomes an alias, and its tags, facets, and relationships move to the destination."
      size="sm"
    >
      <ModalBody>
        <div className="grid gap-4 p-5">
          <FormField label="Destination genre">
            <AdminSelect
              searchable
              searchPlaceholder="Search genres…"
              placeholder="Choose a genre"
              value={targetSlug}
              onChange={(value) => {
                setTargetSlug(value);
                setError("");
              }}
              options={genres
                .filter((genre) => genre.slug !== source.slug)
                .sort((a, b) => a.name.localeCompare(b.name))
                .map((genre) => ({
                  value: genre.slug,
                  label: genre.name,
                  searchText: genre.slug,
                }))}
              allowClear={false}
              disabled={saving}
              triggerClassName="w-full max-w-none"
            />
          </FormField>
          <p className="m-0 text-sm text-text-muted">
            The destination keeps its existing metadata. This merge cannot be
            undone.
          </p>
          {error && (
            <p role="alert" className="m-0 text-sm text-state-warning-text">
              {error}
            </p>
          )}
        </div>
      </ModalBody>
      <ModalFooter>
        <Button
          type="button"
          variant="outline"
          disabled={saving}
          onClick={onClose}
        >
          Cancel
        </Button>
        <Button
          type="button"
          disabled={!target}
          loading={saving}
          onClick={() => void merge()}
        >
          Merge genres
        </Button>
      </ModalFooter>
    </AppModal>
  );
}
