/**
 * The registry mirror: the featured labels and scenes the music catalog
 * (crate-brain) publishes, read from Crate's own database. The API lives under
 * /api/admin/brain/registry; reading needs `library.view`, a sync
 * `curation.genres.write`.
 */
import { api } from "@/lib/api";

export const CATALOG_REGISTRY_API = "/api/admin/brain/registry";
export const REGISTRY_SYNC_CAPABILITY = "curation.genres.write";
export const REGISTRY_PAGE_SIZE = 30;

export type RegistryKind = "label" | "scene";
export type RegistryState = "published" | "candidate";
export type RegistryMark =
  | "reviewed"
  | "draft"
  | "fixed"
  | "fixed_unreviewed"
  | "tag_only";
export type RegistrySyncStatus =
  | "never"
  | "ok"
  | "unconfigured"
  | "unsupported"
  | "error"
  | "cancelled";

export interface RegistryStatus {
  configured: boolean;
  status: RegistrySyncStatus;
  catalog_version: string | null;
  registry_hash: string | null;
  attempted_version: string | null;
  synced_at: string | null;
  error_code: string | null;
  counts: Record<string, number> | null;
  supports_candidates: boolean;
  syncing: boolean;
}

export interface RegistryUsage {
  catalog_active: number;
  catalog_inactive: number;
  curated: Record<string, number>;
  hybrid_tag: number;
}

export interface RegistryTopArtist {
  id?: string;
  name?: string;
  albums?: number;
  confidence?: "high" | "medium" | "low";
}

/** What the catalog counts for an entry; every key may be missing. */
export interface RegistryEvidence {
  albums?: { original?: number; reissue?: number; undated?: number };
  artists?: number | null;
  relations?: { high?: number; medium?: number; low?: number };
  first_year?: number | null;
  last_year?: number | null;
  top_artists?: RegistryTopArtist[];
}

export interface RegistryEntry {
  kind: RegistryKind;
  entry_key: string;
  catalog_version: string;
  state: RegistryState;
  slug: string | null;
  name: string;
  mark: RegistryMark | null;
  record: Record<string, unknown>;
  evidence: RegistryEvidence;
  synced_at: string;
  crate_usage: RegistryUsage | null;
}

export interface RegistryEntryPage {
  items: RegistryEntry[];
  total: number;
  catalog_version: string | null;
}

export interface RegistryEntryDetail extends RegistryEntry {
  hybrid_tags: { slug: string; name: string }[];
  facets_href: string | null;
}

export interface RegistryFilters {
  q: string;
  state: "all" | RegistryState;
  mark: "all" | RegistryMark;
  offset: number;
}

const COLLECTION: Record<RegistryKind, string> = {
  label: "labels",
  scene: "scenes",
};

export const registryUrls = {
  status: `${CATALOG_REGISTRY_API}/status`,
  list: (kind: RegistryKind, filters: RegistryFilters) => {
    const params = new URLSearchParams({
      q: filters.q,
      limit: String(REGISTRY_PAGE_SIZE),
      offset: String(filters.offset),
    });
    if (filters.state !== "all") params.set("state", filters.state);
    if (kind === "scene" && filters.mark !== "all")
      params.set("mark", filters.mark);
    return `${CATALOG_REGISTRY_API}/${COLLECTION[kind]}?${params}`;
  },
  detail: (kind: RegistryKind, entryKey: string) =>
    `${CATALOG_REGISTRY_API}/${COLLECTION[kind]}/${encodeURIComponent(entryKey)}`,
};

/** Queue a sync of the mirror; the task runs in the background. */
export function startRegistrySync(): Promise<{ task_id: string }> {
  return api<{ task_id: string }>(`${CATALOG_REGISTRY_API}/sync`, "POST");
}

/** The slug shape every registry value has; anything else is not a link. */
export const REGISTRY_SLUG = /^[a-z0-9]+(-[a-z0-9]+)*$/;
