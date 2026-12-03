import { Bot, Minus, TagHorizontal, Trash2 } from "@crate/ui/icons";
import { ActionButton, ActionGroup } from "@crate/ui/primitives/ActionGroup";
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
            loading={busy === "facet"}
            disabled={actionBusy && busy !== "facet"}
            onClick={() => onClassify(tag)}
          >
            <TagHorizontal
              aria-hidden="true"
              className={canSuggest ? "size-4 text-white" : undefined}
            />
          </ActionButton>
          {canSuggest ? (
            <ActionButton
              label={
                busy === "enrich"
                  ? `Inferring taxonomy for ${tag.name}`
                  : `Infer taxonomy for ${tag.name}`
              }
              tooltip="Infer taxonomy"
              loading={busy === "enrich"}
              disabled={actionBusy && busy !== "enrich"}
              onClick={() => onInfer(tag)}
            >
              <Bot aria-hidden="true" className="size-4 text-white" />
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
      <ActionButton
        label={`Delete ${tag.name}`}
        tooltip="Delete"
        disabled={actionBusy}
        onClick={() => onDelete(tag)}
      >
        <Trash2 aria-hidden="true" className="text-state-danger-text" />
      </ActionButton>
    </ActionGroup>
  );
}
