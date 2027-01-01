import type { InfoBadgeTone } from "@crate/ui/primitives/InfoBadge";

import type { BatchStatus, ItemStatus } from "./discographyTypes";

export const DISCOGRAPHY_ITEM_STATUS: Record<
  ItemStatus,
  { label: string; tone: InfoBadgeTone }
> = {
  pending: { label: "Pending", tone: "neutral" },
  searching: { label: "Searching", tone: "info" },
  found: { label: "Found", tone: "success" },
  doubtful: { label: "Doubtful", tone: "warning" },
  not_found: { label: "Not found", tone: "neutral" },
  queued: { label: "Queued", tone: "info" },
  downloading: { label: "Downloading", tone: "info" },
  completed: { label: "Downloaded", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
  skipped: { label: "Skipped", tone: "neutral" },
};

/** Items whose Soulseek search has a final outcome. */
const SETTLED_FOR_SEARCH: ReadonlySet<ItemStatus> = new Set([
  "found",
  "doubtful",
  "not_found",
  "queued",
  "downloading",
  "completed",
  "failed",
  "skipped",
]);

/** Items that finished their download phase, successfully or not. */
const SETTLED_FOR_DOWNLOAD: ReadonlySet<ItemStatus> = new Set([
  "completed",
  "failed",
  "skipped",
]);

export function isSearchSettled(status: ItemStatus): boolean {
  return SETTLED_FOR_SEARCH.has(status);
}

export function isDownloadSettled(status: ItemStatus): boolean {
  return SETTLED_FOR_DOWNLOAD.has(status);
}

/** Items with candidates the admin can pick in review. */
export function hasCandidates(status: ItemStatus): boolean {
  return status === "found" || status === "doubtful";
}

/** A batch whose driver task is expected to be alive. */
export function isActiveBatchStatus(status: BatchStatus): boolean {
  return status === "searching" || status === "downloading";
}

export const BATCH_STATUS_LABEL: Record<BatchStatus, string> = {
  searching: "Searching",
  review: "Review",
  downloading: "Downloading",
  done: "Done",
  cancelled: "Cancelled",
  interrupted: "Interrupted",
};

export const MB_OUTAGE_COPY =
  "MusicBrainz is not responding. Try again in a minute.";

export interface ParsedApiError {
  status: number | null;
  detail: string;
  batchId: string | null;
}

/** Reads the status and JSON body of an ApiError (its message is the raw body). */
export function parseApiError(error: unknown): ParsedApiError {
  const status =
    typeof (error as { status?: unknown })?.status === "number"
      ? (error as { status: number }).status
      : null;
  const message = error instanceof Error ? error.message : String(error ?? "");
  try {
    const body = JSON.parse(message) as {
      detail?: unknown;
      batch_id?: unknown;
    };
    return {
      status,
      detail: typeof body.detail === "string" ? body.detail : message,
      batchId: typeof body.batch_id === "string" ? body.batch_id : null,
    };
  } catch {
    return { status, detail: message, batchId: null };
  }
}

export function formatCandidate(candidate: {
  username: string;
  quality: string;
  audio_count: number;
  expected_track_count: number;
}): string {
  return `${candidate.username} · ${candidate.quality} · ${candidate.audio_count}/${candidate.expected_track_count} tracks`;
}

export const INCOMPLETE_CANDIDATE_COPY =
  "This folder has fewer audio files than the album needs. It would download in full and then fail as incomplete.";

const UNKNOWN_STATUS_TONE: InfoBadgeTone = "neutral";

/** Never throws: a status the UI does not know renders as a neutral badge. */
export function itemStatusInfo(status: string): {
  label: string;
  tone: InfoBadgeTone;
} {
  return (
    (
      DISCOGRAPHY_ITEM_STATUS as Record<
        string,
        { label: string; tone: InfoBadgeTone }
      >
    )[status] ?? { label: status || "Unknown", tone: UNKNOWN_STATUS_TONE }
  );
}
