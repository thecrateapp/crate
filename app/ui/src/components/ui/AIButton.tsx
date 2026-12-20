import { type ComponentProps } from "react";
import { Button } from "@crate/ui/shadcn/button";
import { useActionLLMStatus } from "@/hooks/use-llm";
import type { AiActionKind } from "@/lib/ai-actions";
import { AI_BUSY_CONTROL_STYLE, AiThinkingOrb } from "./AiThinkingOrb";

interface AIButtonProps
  extends Omit<ComponentProps<typeof Button>, "variant" | "size"> {
  actionId: string;
  /**
   * Overrides the orb kind derived from `actionId` (see `@/lib/ai-actions`)
   * when this site runs the action for a different verb.
   */
  kind?: AiActionKind;
  loading?: boolean;
}

export function AIButton({
  actionId,
  kind,
  loading = false,
  children,
  className,
  disabled,
  style,
  ...props
}: AIButtonProps) {
  const llmStatus = useActionLLMStatus(actionId);

  if (!llmStatus?.available) return null;

  // While the model runs, the orb replaces the robot and the button stays
  // disabled and busy at full opacity; the built-in spinner stays off.
  return (
    <Button
      {...props}
      size="lg"
      variant="default"
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      style={loading ? { ...style, ...AI_BUSY_CONTROL_STYLE } : style}
      className={className}
      loading={false}
    >
      <AiThinkingOrb
        actionId={actionId}
        kind={kind}
        running={loading}
        label="Generating with AI"
        decorative
      />
      {children}
    </Button>
  );
}
