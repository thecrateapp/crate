import type { InfoBadgeTone } from "@crate/ui/primitives/InfoBadge";

import type {
  BatchStatus,
  DiscographyAbandonedPeer,
  DiscographyDownloadStatus,
  DiscographyFileState,
  DiscographyItem,
  ItemStatus,
} from "./discographyTypes";

export const DISCOGRAPHY_ITEM_STATUS: Record<
  ItemStatus,
  { label: string; tone: InfoBadgeTone }
> = {
  pending: { label: "Pending", tone: "neutral" },
  searching: { label: "Searching", tone: "info" },
  found: { label: "Found", tone: "success" },
  doubtful: { label: "Doubtful", tone: "warning" },
  not_found: { label: "Not found", tone: "neutral" },
  queued: { label: "Queued", tone: "neutral" },
  downloading: { label: "Downloading", tone: "info" },
  completed: { label: "Completed", tone: "success" },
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

/** The worker's status of an item's download, if it reported one. */
export function downloadStatusOf(
  item: DiscographyItem,
): DiscographyDownloadStatus | null {
  const status = item.result?.download_status;
  return status && typeof status === "object"
    ? (status as DiscographyDownloadStatus)
    : null;
}

/**
 * Peers the item's download abandoned: reported live while it downloads, and
 * kept in the final result once it finishes.
 */
export function abandonedPeersOf(
  item: DiscographyItem,
): DiscographyAbandonedPeer[] {
  const live = downloadStatusOf(item)?.abandoned;
  const kept = item.result?.abandoned;
  const peers = live ?? (Array.isArray(kept) ? kept : []);
  return peers.filter(
    (peer): peer is DiscographyAbandonedPeer =>
      typeof peer === "object" && peer !== null && "username" in peer,
  );
}

/** Accessible name of an album row's disclosure button. */
export function disclosureLabel(open: boolean, title: string): string {
  return `${open ? "Hide" : "Show"} details for ${title}`;
}

/** "Peer 2 of 4" for the peer being tried, or null when unknown. */
export function peerPosition(
  status: { attempt?: number | null; attempts?: number | null } | null,
): string | null {
  if (!status?.attempt || !status.attempts) return null;
  return `Peer ${status.attempt} of ${status.attempts}`;
}

const ABANDON_REASON_LABEL: Record<string, string> = {
  stalled: "Stalled",
  impossible: "Cannot complete",
  queued_timeout: "Queued too long",
  mostly_failed: "Most files failed",
  partial: "Incomplete",
  vanished: "Files vanished",
  timeout: "Timed out",
  rejected: "Rejected",
  missing_on_disk: "Missing on disk",
};

export function abandonReasonLabel(reason: string): string {
  return ABANDON_REASON_LABEL[reason] ?? (reason || "Unknown");
}

export const FILE_STATE_INFO: Record<
  DiscographyFileState,
  { label: string; tone: InfoBadgeTone }
> = {
  completed: { label: "Completed", tone: "success" },
  downloading: { label: "Downloading", tone: "info" },
  queued: { label: "Queued", tone: "neutral" },
  pending: { label: "Pending", tone: "neutral" },
  failed: { label: "Failed", tone: "danger" },
};

// slskd may be down, slow past the timeout or send an unreadable payload: the
// copy states what the admin loses, not a cause the API cannot tell apart.
export const SLSKD_DOWN_COPY =
  "Live Soulseek progress is unavailable. Showing album status only.";

export const SLSKD_DOWN_DETAIL_COPY = "Live file progress is unavailable.";
