import { useState } from "react";
import { toast } from "sonner";
import { ConfirmDialog } from "@crate/ui/composites/ConfirmDialog";
import { AdminSelect } from "@crate/ui/composites/AdminSelect";
import { FormField } from "@crate/ui/primitives/FormField";
import { Input } from "@crate/ui/shadcn/input";
import { ApiError, api } from "@/lib/api";

const FACET_DIMENSION_OPTIONS = [
  "era",
  "instrumentation",
  "language",
  "mood",
  "origin",
  "rhythm",
  "scene",
  "sound",
  "vocals",
].map((value) => ({
  value,
  label: value.charAt(0).toUpperCase() + value.slice(1),
}));

export function RawTagFacetDialog({
  genre,
  onClose,
  onSaved,
}: {
  genre: { slug: string; name: string };
  onClose: () => void;
  onSaved: () => void;
}) {
  const [dimension, setDimension] = useState("");
  const [value, setValue] = useState(genre.name);

  async function save() {
    const name = value.trim();
    if (!dimension || !name)
      throw new Error("Choose a facet dimension and enter a value");
    await api(
      `/api/genres/taxonomy/raw-tags/${encodeURIComponent(genre.slug)}/classification`,
      "PUT",
      {
        classification: "facet",
        facets: [{ dimension, name }],
      },
    );
    toast.success(`${genre.name} marked as a facet`);
    onSaved();
  }

  return (
    <ConfirmDialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={`Set ${genre.name} as a facet`}
      description="Choose the dimension and normalized value for this raw tag. No changes are applied until you save."
      eyebrow="Manual tag classification"
      confirmLabel="Save facet"
      initialFocus="cancel"
      body={
        <div className="grid gap-4">
          <FormField label="Dimension">
            {(control) => (
              <AdminSelect
                {...control}
                ariaLabel="Facet dimension"
                value={dimension}
                onChange={setDimension}
                options={FACET_DIMENSION_OPTIONS}
                placeholder="Select dimension"
                allowClear={false}
                triggerClassName="w-full max-w-none"
              />
            )}
          </FormField>
          <FormField label="Facet value">
            <Input
              aria-label="Facet value"
              value={value}
              onChange={(event) => setValue(event.target.value)}
              maxLength={64}
            />
          </FormField>
        </div>
      }
      onConfirm={save}
      onError={(error) =>
        toast.error(
          error instanceof ApiError || error instanceof Error
            ? error.message
            : "Failed to classify facet",
        )
      }
    />
  );
}
