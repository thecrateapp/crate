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

/** Scenes the catalog publishes without review, and tag-only ones: loosening
 * them is a demotion more than a removal. */
const DEMOTED_MARKS = new Set(["fixed", "fixed_unreviewed", "tag_only"]);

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
  if (!canManage || !slug || !detail.crate_usage || !REGISTRY_SLUG.test(slug)) {
    return null;
  }
  const demote =
    detail.kind === "scene" && !!detail.mark && DEMOTED_MARKS.has(detail.mark);

  return (
    <>
      <Button type="button" variant="outline" onClick={() => setOpen(true)}>
        {demote ? "Demote in Crate…" : "Suppress in Crate…"}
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
          demote={demote}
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
