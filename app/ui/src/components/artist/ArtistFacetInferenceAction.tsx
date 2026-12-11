import { TagHorizontal } from "@crate/ui/icons";
import { ActionButton } from "@crate/ui/primitives/ActionGroup";
import {
  AI_BUSY_CONTROL_STYLE,
  AiThinkingOrb,
} from "@/components/ui/AiThinkingOrb";

export function ArtistFacetInferenceAction({
  onClick,
  loading = false,
}: {
  onClick: () => void;
  loading?: boolean;
}) {
  // The first pass reads the catalog, so it needs no AI model: the model is
  // asked only from the review dialog, behind its own button.
  return (
    <ActionButton
      label={loading ? "Inferring facets" : "Infer facets"}
      tooltip={
        loading
          ? "Inferring artist facets"
          : "Infer artist facets from the catalog"
      }
      disabled={loading}
      aria-busy={loading || undefined}
      style={loading ? AI_BUSY_CONTROL_STYLE : undefined}
      onClick={onClick}
    >
      {loading ? (
        <AiThinkingOrb kind="facet-inference" label="Inferring facets" />
      ) : (
        <TagHorizontal
          data-admin-ux="artist-infer-facets"
          aria-hidden="true"
          className="text-white"
        />
      )}
    </ActionButton>
  );
}
