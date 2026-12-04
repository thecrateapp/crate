import { Bot, Minus, TagHorizontal, Trash2 } from "@crate/ui/icons";
import { ActionButton, ActionGroup } from "@crate/ui/primitives/ActionGroup";
import { ActionIconButton } from "@crate/ui/primitives/ActionIconButton";
import {
  AI_BUSY_CONTROL_STYLE,
  AiThinkingOrb,
} from "@/components/ui/AiThinkingOrb";
import type { GenreRawTag } from "./GenreTagsPane";

/** Curator actions for one raw tag; unmapped tags add facet, AI and ignore. */
export function RawTagActions({
  tag,
  canSuggest,
  busy,
  onClassify,
  onInfer,
  onDelete,
  onIgnore,
}: {
  tag: GenreRawTag;
  canSuggest: boolean;
  busy?: string;
  onClassify: (tag: GenreRawTag) => void;
  onInfer: (tag: GenreRawTag) => void;
  onDelete: (tag: GenreRawTag) => void;
  onIgnore: (tag: GenreRawTag) => void;
}) {
  const actionBusy = busy != null;
  // With a model, the facet action is AI inference and runs as an orb; the
  // manual facet picker keeps the shared loading spinner.
  const inferringFacet = canSuggest && busy === "facet";
  const inferringTaxonomy = busy === "enrich";
  return (
    <ActionGroup label={`Actions for ${tag.name}`}>
      {tag.status === "unmapped" ? (
        <>
          <ActionButton
            label={
              busy === "facet"
                ? `Inferring facet for ${tag.name}`
                : canSuggest
                  ? `Infer facet for ${tag.name}`
                  : `Set facet for ${tag.name}`
            }
            tooltip={canSuggest ? "Infer facet with AI" : "Set facet manually"}
            loading={!canSuggest && busy === "facet"}
            disabled={inferringFacet || (actionBusy && busy !== "facet")}
            aria-busy={inferringFacet || undefined}
            style={inferringFacet ? AI_BUSY_CONTROL_STYLE : undefined}
            onClick={() => onClassify(tag)}
          >
            {inferringFacet ? (
              <AiThinkingOrb
                kind="facet-inference"
                label={`Inferring facet for ${tag.name}`}
              />
            ) : (
              <TagHorizontal
                aria-hidden="true"
                className={canSuggest ? "size-4 text-white" : undefined}
              />
            )}
          </ActionButton>
          {canSuggest ? (
            <ActionButton
              label={
                busy === "enrich"
                  ? `Inferring taxonomy for ${tag.name}`
                  : `Infer taxonomy for ${tag.name}`
              }
              tooltip="Infer taxonomy"
              disabled={actionBusy}
              aria-busy={inferringTaxonomy || undefined}
              style={inferringTaxonomy ? AI_BUSY_CONTROL_STYLE : undefined}
              onClick={() => onInfer(tag)}
            >
              {inferringTaxonomy ? (
                <AiThinkingOrb
                  kind="taxonomy-inference"
                  label={`Inferring taxonomy for ${tag.name}`}
                />
              ) : (
                <Bot aria-hidden="true" className="size-4 text-white" />
              )}
            </ActionButton>
          ) : null}
          <ActionButton
            label={`Ignore ${tag.name}`}
            tooltip="Ignore for taxonomy mapping"
            disabled={actionBusy}
            onClick={() => onIgnore(tag)}
          >
            <Minus aria-hidden="true" />
          </ActionButton>
        </>
      ) : null}
      <ActionIconButton
        variant="row"
        tone="danger"
        title={`Delete ${tag.name}`}
        disabled={actionBusy}
        onClick={() => onDelete(tag)}
      >
        <Trash2 aria-hidden="true" />
      </ActionIconButton>
    </ActionGroup>
  );
}
