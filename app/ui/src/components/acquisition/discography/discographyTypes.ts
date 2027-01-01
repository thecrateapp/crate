// Hand-written mirror of app/crate/api/schemas/acquisition_discography.py.
// Keep the field names identical to the Pydantic models.

export type ItemStatus =
  | "pending"
  | "searching"
  | "found"
  | "doubtful"
  | "not_found"
  | "queued"
  | "downloading"
  | "completed"
  | "failed"
  | "skipped";

export type BatchStatus =
  "searching" | "review" | "downloading" | "done" | "cancelled" | "interrupted";

export interface DiscographyLocalQuality {
  format: string | null;
  bit_depth: number | null;
}

export interface DiscographyReleaseGroup {
  release_group_mbid: string;
  title: string;
  primary_type: string;
  secondary_types: string[];
  first_release_date: string;
  year: string;
  in_library: boolean;
  local_album_id: number | null;
  local_quality: DiscographyLocalQuality | null;
  default_selected: boolean;
}

export interface DiscographyView {
  artist_mbid: string;
  artist_name: string;
  local_artist_name: string | null;
  release_groups: DiscographyReleaseGroup[];
  /** Largest batch the create endpoint accepts (setting soulseek_discography_max_albums). */
  max_albums: number;
}

export interface DiscographyBatchItemRequest {
  release_group_mbid: string;
  upgrade: boolean;
}

export interface DiscographyBatchCreateRequest {
  artist_mbid: string;
  artist_name: string;
  library_artist_id: number | null;
  items: DiscographyBatchItemRequest[];
}

export interface DiscographyBatchCreateResponse {
  batch_id: string;
  task_id: string;
}

export interface DiscographySelection {
  item_id: number;
  candidate_index: number;
}

export interface DiscographyDownloadRequest {
  selections: DiscographySelection[];
}

export interface TaskEnqueueResponse {
  task_id: string;
  status: string;
  deduplicated: boolean;
}

/** One Soulseek folder proposed for an album (see soulseek_discography_matching). */
export interface DiscographyCandidate {
  username: string;
  folder: string;
  audio_count: number;
  expected_track_count: number;
  quality: string;
  quality_rank?: number;
  track_match?: string;
  name_match?: string;
  free_slot?: boolean;
  speed?: number;
  /** The folder has fewer audio files than the album needs: it would download and then fail. */
  cannot_complete?: boolean;
}

export interface DiscographyItem {
  id: number;
  batch_id: string;
  position: number;
  release_group_mbid: string;
  title: string;
  primary_type: string | null;
  secondary_types: string[];
  first_release_date: string | null;
  local_album_id: number | null;
  upgrade: boolean;
  status: ItemStatus;
  edition_track_counts: unknown;
  search_id: string | null;
  search_started_at: string | null;
  search_query_index: number;
  candidates: DiscographyCandidate[];
  selected_candidate: number | null;
  download_task_id: string | null;
  result: Record<string, unknown> | null;
  error: string | null;
  updated_at: string | null;
}

export interface DiscographyBatch {
  id: string;
  artist_name: string;
  artist_mbid: string;
  library_artist_id: number | null;
  status: BatchStatus;
  task_id: string | null;
  created_by: number | null;
  next_search_at: string | null;
  last_dispatched_at: string | null;
  error: string | null;
  created_at: string | null;
  updated_at: string | null;
  items: DiscographyItem[];
}

export interface MusicBrainzArtistCandidate {
  mbid: string;
  name: string;
  disambiguation: string;
  country: string;
  begin: string;
  end: string;
  score: number;
}

export interface MusicBrainzArtistSearchResponse {
  items: MusicBrainzArtistCandidate[];
}

export interface ArtistMbidUpdateResponse {
  saved: boolean;
  mbid: string | null;
}
