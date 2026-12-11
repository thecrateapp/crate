import { useState } from "react";
import { Button } from "@crate/ui/shadcn/button";
import { useAuth } from "@/contexts/AuthContext";
import {
  CATALOG_FACETS_CAPABILITY,
  type CatalogFacetSuppressionChange,
} from "@/lib/catalog-facets";
import {
  REGISTRY_SLUG,
  type RegistryEntryDetail,
} from "@/lib/catalog-registry";
import { SuppressValueDialog } from "./SuppressValueDialog";

/**
 * The «Suppress in Crate…» button of a registry entry. It stays out of the
 * way without `library.metadata.write` and for an entry Crate cannot use yet.
 */
export function SuppressValueButton({
  detail,
  onChanged,
}: {
  detail: RegistryEntryDetail;
  onChanged: (change: CatalogFacetSuppressionChange) => void;
}) {
  const canManage = useAuth().hasCapability(CATALOG_FACETS_CAPABILITY);
  const [open, setOpen] = useState(false);
  const slug = detail.slug;
  if (detail.kind !== "label" || !canManage || !slug || !detail.crate_usage || !REGISTRY_SLUG.test(slug)) {
    return null;
  }

  return (
    <>
      <Button type="button" variant="outline" onClick={() => setOpen(true)}>
        Suppress in Crate…
      </Button>
      {open ? (
        <SuppressValueDialog
          dimension={detail.kind}
          slug={slug}
          name={detail.name}
          affectedArtists={
            detail.crate_usage.catalog_active +
            detail.crate_usage.catalog_inactive
          }
          hybridTags={detail.hybrid_tags}
          onClose={() => setOpen(false)}
          onSaved={(change) => {
            setOpen(false);
            onChanged(change);
          }}
        />
      ) : null}
    </>
  );
}
