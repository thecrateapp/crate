import { useState } from "react";
import { toast } from "sonner";

import { FormField } from "@crate/ui/primitives/FormField";
import { Button } from "@crate/ui/shadcn/button";
import { Input } from "@crate/ui/shadcn/input";

import { OpsPanel } from "@/components/admin/ops-surfaces";
import { AdminSelect } from "@/components/ui/AdminSelect";
import { apiErrorText } from "@/lib/agent-plan-presentation";
import {
  FACET_DIMENSIONS,
  apiErrorStatus,
  clearCatalogFacetRejection,
} from "@/lib/catalog-facets";

import { NOTICE_CLASS } from "./shared";

const DIMENSION_OPTIONS = FACET_DIMENSIONS.map((value) => ({
  value,
  label: value,
}));

export function CatalogRejectionsPanel() {
  const [artistId, setArtistId] = useState("");
  const [dimension, setDimension] = useState("");
  const [slug, setSlug] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const id = Number(artistId);
  const chosen = FACET_DIMENSIONS.find((item) => item === dimension);
  const ready = Number.isInteger(id) && id > 0 && !!chosen && !!slug.trim();

  async function clear() {
    if (!ready || !chosen) return;
    setBusy(true);
    setMessage(null);
    const value = slug.trim();
    try {
      await clearCatalogFacetRejection({
        artist_id: id,
        dimension: chosen,
        slug: value,
      });
      toast.success(
        `Rejection undone: the catalog may offer ${chosen} ${value} again`,
      );
      setSlug("");
    } catch (error) {
      setMessage(
        apiErrorStatus(error) === 404
          ? "No rejection matches that artist, dimension and slug."
          : apiErrorText(error, "The rejection could not be undone"),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <OpsPanel
      title="Rejections"
      description="A catalog value a curator removed while reviewing an artist is rejected for good: sweeps and reviews leave it out. Undo a rejection to let the catalog offer it again."
    >
      <div className="space-y-3">
        <form
          className="grid gap-3 sm:grid-cols-[minmax(0,8rem)_minmax(0,11rem)_minmax(0,16rem)_auto] sm:items-end"
          onSubmit={(event) => {
            event.preventDefault();
            void clear();
          }}
        >
          <FormField label="Artist ID">
            <Input
              type="number"
              min={1}
              inputMode="numeric"
              value={artistId}
              onChange={(event) => setArtistId(event.target.value)}
            />
          </FormField>
          <FormField label="Dimension">
            {(control) => (
              <AdminSelect
                {...control}
                value={dimension}
                onChange={setDimension}
                options={DIMENSION_OPTIONS}
                placeholder="Dimension"
                allowClear={false}
                triggerClassName="w-full max-w-none"
              />
            )}
          </FormField>
          <FormField label="Slug">
            <Input
              value={slug}
              maxLength={200}
              onChange={(event) => setSlug(event.target.value)}
            />
          </FormField>
          <Button
            type="submit"
            variant="outline"
            disabled={!ready || busy}
            className="sm:justify-self-start"
          >
            Undo rejection
          </Button>
        </form>
        {message ? (
          <p role="alert" className={NOTICE_CLASS}>
            {message}
          </p>
        ) : null}
      </div>
    </OpsPanel>
  );
}
