import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@crate/ui/shadcn/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@crate/ui/shadcn/dropdown-menu";
import { api } from "@/lib/api";

type SilenceDuration = "24h" | "7d" | "until_change";

const DURATIONS: { duration: SilenceDuration; label: string }[] = [
  { duration: "24h", label: "For 24 hours" },
  { duration: "7d", label: "For 7 days" },
  { duration: "until_change", label: "Until it changes" },
];

function silenceUrl(problemKey: string) {
  return `/api/admin/ops/problems/${encodeURIComponent(problemKey)}/silence`;
}

/**
 * Silence or unsilence one overview problem. No optimistic change: the ops stream
 * pushes the updated snapshot, and `onDone` asks for it explicitly.
 */
export function SilenceMenu({
  problemKey,
  title,
  silenced = false,
  onDone,
}: {
  problemKey: string;
  title: string;
  silenced?: boolean;
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);

  async function send(
    request: () => Promise<unknown>,
    failure: string,
  ): Promise<void> {
    if (busy) return;
    setBusy(true);
    try {
      await request();
    } catch {
      toast.error(failure);
      return;
    } finally {
      setBusy(false);
    }
    onDone();
  }

  if (silenced)
    return (
      <Button
        type="button"
        variant="ghost"
        disabled={busy}
        aria-busy={busy || undefined}
        aria-label={`Unsilence: ${title}`}
        onClick={() =>
          void send(
            () => api(silenceUrl(problemKey), "DELETE"),
            "Could not unsilence the problem",
          )
        }
      >
        Unsilence
      </Button>
    );

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          disabled={busy}
          aria-busy={busy || undefined}
          aria-label={`Silence: ${title}`}
        >
          Silence
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {DURATIONS.map(({ duration, label }) => (
          <DropdownMenuItem
            key={duration}
            onSelect={() =>
              void send(
                () => api(silenceUrl(problemKey), "POST", { duration }),
                "Could not silence the problem",
              )
            }
          >
            {label}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
