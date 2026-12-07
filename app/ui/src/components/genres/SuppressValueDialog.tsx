import { useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { AdminSelect } from "@crate/ui/composites/AdminSelect";
import {
  AppModal,
  ModalBody,
  ModalFooter,
} from "@crate/ui/primitives/AppModal";
import { FormField } from "@crate/ui/primitives/FormField";
import { Button } from "@crate/ui/shadcn/button";
import { Input } from "@crate/ui/shadcn/input";
import { apiErrorText } from "@/lib/agent-plan-presentation";
import {
  suppressCatalogFacet,
  type CatalogFacetSuppressionChange,
  type CatalogFacetSuppressionMode,
  type FacetDimension,
} from "@/lib/catalog-facets";

const MODE_OPTIONS = [
  { value: "hidden", label: "Hide for every artist" },
  { value: "min_confidence", label: "Show only above a confidence" },
];
const CONFIDENCE_OPTIONS = [
  { value: "medium", label: "Medium or high" },
  { value: "high", label: "High only" },
];

function artistsText(count: number): string {
  return `${count} ${count === 1 ? "artist" : "artists"}`;
}

/**
 * Hide a catalog facet value in Crate, or demote it to a minimum confidence.
 * Manual values and Hybrid Tags are never touched: only what the catalog gave.
 */
export function SuppressValueDialog({
  dimension,
  slug,
  name,
  affectedArtists,
  hybridTags,
  demote = false,
  onClose,
  onSaved,
}: {
  dimension: FacetDimension;
  slug: string;
  name: string;
  /** Artists that carry the value from the catalog, whatever its confidence. */
  affectedArtists: number;
  /** Hybrid Tags that give the same value; suppressing does not remove them. */
  hybridTags: { slug: string; name: string }[];
  demote?: boolean;
  onClose: () => void;
  onSaved: (change: CatalogFacetSuppressionChange) => void;
}) {
  const [mode, setMode] = useState<CatalogFacetSuppressionMode>(
    demote ? "min_confidence" : "hidden",
  );
  const [minConfidence, setMinConfidence] = useState<"medium" | "high">("high");
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  // The action follows the mode picked: hiding suppresses, a minimum demotes.
  const demoting = mode === "min_confidence";
  const verb = demoting ? "Demote in Crate" : "Suppress in Crate";
  const trimmed = reason.trim();

  async function save() {
    if (!trimmed || saving) return;
    setSaving(true);
    setError("");
    try {
      const change = await suppressCatalogFacet({
        dimension,
        slug,
        mode,
        ...(mode === "min_confidence" ? { min_confidence: minConfidence } : {}),
        reason: trimmed,
      });
      toast.success(
        `${name}: ${change.turned_inactive} turned off, ${change.turned_active} turned on`,
      );
      onSaved(change);
    } catch (failure) {
      setError(apiErrorText(failure, "The value could not be suppressed."));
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
      title={`${demoting ? "Demote" : "Suppress"} ${name}`}
      eyebrow={`Catalog ${dimension}`}
      description="Crate stops showing the value the catalog gave. Values added by hand and Hybrid Tags stay, and you can undo this from Crate Brain."
      size="sm"
    >
      <ModalBody>
        <div className="grid gap-4 p-5">
          <p className="m-0 text-sm text-text-secondary">
            {mode === "hidden"
              ? `${artistsText(affectedArtists)} lose this value from the catalog.`
              : `Up to ${artistsText(affectedArtists)} lose it: the ones whose catalog confidence is below the minimum.`}
          </p>
          {hybridTags.length > 0 ? (
            <div
              role="note"
              className="grid gap-1 rounded-md border border-state-warning/25 bg-state-warning/5 p-3 text-sm text-state-warning-text"
            >
              <span>
                A Hybrid tag gives this value too, so it stays for the artists
                that carry that tag:
              </span>
              <span className="flex flex-wrap gap-3">
                {hybridTags.map((tag) => (
                  <Link
                    key={tag.slug}
                    to={`/genres?view=tags&tagStatus=hybrid&tagQuery=${encodeURIComponent(tag.slug)}`}
                    className="underline"
                  >
                    Hybrid tag: {tag.name}
                  </Link>
                ))}
              </span>
            </div>
          ) : null}
          <FormField label="What to do">
            {(control) => (
              <AdminSelect
                {...control}
                value={mode}
                onChange={(value) =>
                  setMode(value as CatalogFacetSuppressionMode)
                }
                options={MODE_OPTIONS}
                placeholder="Choose what to do"
                allowClear={false}
                disabled={saving}
                triggerClassName="w-full max-w-none"
              />
            )}
          </FormField>
          {mode === "min_confidence" ? (
            <FormField label="Minimum confidence">
              {(control) => (
                <AdminSelect
                  {...control}
                  value={minConfidence}
                  onChange={(value) =>
                    setMinConfidence(value === "medium" ? "medium" : "high")
                  }
                  options={CONFIDENCE_OPTIONS}
                  placeholder="Choose a confidence"
                  allowClear={false}
                  disabled={saving}
                  triggerClassName="w-full max-w-none"
                />
              )}
            </FormField>
          ) : null}
          <FormField label="Reason">
            <Input
              value={reason}
              maxLength={500}
              disabled={saving}
              onChange={(event) => setReason(event.target.value)}
            />
          </FormField>
          {error ? (
            <p role="alert" className="m-0 text-sm text-state-warning-text">
              {error}
            </p>
          ) : null}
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
          disabled={!trimmed}
          loading={saving}
          onClick={() => void save()}
        >
          {verb}
        </Button>
      </ModalFooter>
    </AppModal>
  );
}
