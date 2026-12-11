import { useId, useState } from "react";
import { Link } from "react-router";
import { ChevronRight } from "@crate/ui/icons";
import { ActionButton } from "@crate/ui/primitives/ActionGroup";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { ArtistRow } from "@/components/artist/ArtistRow";
import { assignmentKey, type FacetAssignment } from "./facet-types";

const PROVENANCE_BADGES: Record<FacetAssignment["provenance"], string> = {
  ai_inference: "AI",
  manual: "Manual",
  hybrid_tag: "Hybrid",
  hybrid_mapping: "Hybrid",
  catalog: "Catalog",
  legacy: "Legacy",
};

const PROVENANCE_DESCRIPTIONS: Record<FacetAssignment["provenance"], string> = {
  ai_inference: "AI inference approved",
  manual: "Manually assigned",
  hybrid_tag: "Derived from the artist’s original hybrid tag",
  hybrid_mapping: "Derived from a mapped hybrid tag",
  catalog: "Derived from the music catalog",
  legacy: "Original source not recorded",
};

export function ArtistFacetAssignmentRow({
  name,
  artistId,
  artistSlug,
  facets,
  canManageCatalog = false,
}: {
  name: string;
  artistId?: number;
  artistSlug?: string;
  facets: FacetAssignment[];
  /** Links catalog values to the Crate Brain page, which needs metadata write. */
  canManageCatalog?: boolean;
}) {
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  const detailsId = useId();

  return (
    <div className="grid gap-2">
      <ArtistRow
        name={name}
        artistId={artistId}
        artistSlug={artistSlug}
        trailingAccessory={
          <span className="inline-flex shrink-0 items-center gap-2">
            {facets.map((facet, index) => {
              const key = assignmentKey(facet);
              const expanded = expandedKey === key;
              const badgeTone =
                facet.provenance === "ai_inference"
                  ? "accent"
                  : facet.provenance === "hybrid_tag" ||
                      facet.provenance === "hybrid_mapping"
                    ? "info"
                    : "neutral";

              return (
                <span
                  key={key}
                  className="inline-flex shrink-0 items-center gap-2"
                >
                  <InfoBadge tone={badgeTone}>
                    {PROVENANCE_BADGES[facet.provenance]}
                  </InfoBadge>
                  <ActionButton
                    label={`${
                      expanded ? "Hide" : "Show"
                    } provenance details for ${name}`}
                    aria-expanded={expanded}
                    aria-controls={`${detailsId}-${index}`}
                    onClick={() => {
                      setExpandedKey((current) =>
                        current === key ? null : key,
                      );
                    }}
                  >
                    <ChevronRight
                      aria-hidden="true"
                      className={`transition-transform ${
                        expanded ? "rotate-90" : ""
                      }`}
                    />
                  </ActionButton>
                </span>
              );
            })}
          </span>
        }
      />
      {facets.map((facet, index) =>
        expandedKey === assignmentKey(facet) ? (
          <FacetProvenanceDetails
            key={assignmentKey(facet)}
            facet={facet}
            id={`${detailsId}-${index}`}
            canManageCatalog={canManageCatalog}
          />
        ) : null,
      )}
    </div>
  );
}

function FacetProvenanceDetails({
  facet,
  id,
  canManageCatalog,
}: {
  facet: FacetAssignment;
  id: string;
  canManageCatalog: boolean;
}) {
  return (
    <dl
      id={id}
      className="m-0 ml-14 grid gap-x-3 gap-y-2 border-l border-border-quiet pl-3 text-xs text-text-muted sm:grid-cols-[max-content_minmax(0,1fr)]"
    >
      <MonoLabel as="dt" size="label">
        Source
      </MonoLabel>
      <dd className="m-0">{PROVENANCE_DESCRIPTIONS[facet.provenance]}</dd>
      {facet.confidence ? (
        <>
          <MonoLabel as="dt" size="label">
            Confidence
          </MonoLabel>
          <dd className="m-0">{facet.confidence}</dd>
        </>
      ) : null}
      {facet.provenance_model ? (
        <>
          <MonoLabel as="dt" size="label">
            Model
          </MonoLabel>
          <dd className="m-0 break-words">{facet.provenance_model}</dd>
        </>
      ) : null}
      {facet.source_reference ? (
        <>
          <MonoLabel as="dt" size="label">
            Original tag
          </MonoLabel>
          <dd className="m-0">{facet.source_reference.replace(/-/g, " ")}</dd>
        </>
      ) : null}
      {facet.rationale ? (
        <>
          <MonoLabel as="dt" size="label">
            Rationale
          </MonoLabel>
          <dd className="m-0">{facet.rationale}</dd>
        </>
      ) : null}
      {facet.provenance === "catalog" ? (
        <>
          <MonoLabel as="dt" size="label">
            Changes
          </MonoLabel>
          <dd className="m-0">
            Read-only here. Change catalog values from{" "}
            {canManageCatalog ? (
              <Link
                to="/brain?view=artist-facets"
                className="underline decoration-border-quiet underline-offset-4 hover:decoration-accent-action-hi"
              >
                Crate Brain
              </Link>
            ) : (
              "Crate Brain"
            )}{" "}
            or the artist’s facet review.
          </dd>
        </>
      ) : null}
    </dl>
  );
}
