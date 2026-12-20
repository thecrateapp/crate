import { ActionButton } from "@crate/ui/primitives/ActionGroup";
import { AiThinkingOrb } from "@/components/ui/AiThinkingOrb";
import { useActionLLMStatus } from "@/hooks/use-llm";

/** The artist workflow supplies model availability; the shared action owns its presentation. */
export function ArtistBioResearchAction({
  onClick,
  disabled,
}: {
  onClick: () => void;
  disabled?: boolean;
}) {
  const model = useActionLLMStatus("artists.bio.research");
  if (!model?.available) return null;
  return (
    <ActionButton
      label="Research with AI"
      tooltip="Research biography with AI"
      disabled={disabled}
      onClick={onClick}
    >
      <AiThinkingOrb
        actionId="artists.bio.research"
        running={false}
        label="Researching biography"
      />
    </ActionButton>
  );
}
