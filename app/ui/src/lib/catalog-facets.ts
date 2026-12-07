/**
 * Artist facets section of the Crate Brain page: API shapes and calls for the
 * facets Crate learns from the music catalog service. The API lives under
 * /api/admin/brain/artist-facets. Status, sweeps, batches, review and rejections
 * need `library.metadata.write`; the policy needs `settings.manage`.
 */
import { api } from "@/lib/api";

export const CATALOG_FACETS_API = "/api/admin/brain/artist-facets";
export const CATALOG_FACETS_CAPABILITY = "library.metadata.write";
export const CATALOG_FACETS_POLICY_CAPABILITY = "settings.manage";

export type FacetDimension = "origin" | "scene" | "label" | "era";
export const FACET_DIMENSIONS: readonly FacetDimension[] = [
  "origin",
  "scene",
  "label",
  "era",
];
export type FacetConfidence = "low" | "medium" | "high";
export const FACET_CONFIDENCES: readonly FacetConfidence[] = [
  "low",
  "medium",
  "high",
];
export type CatalogFacetTrigger = "sweep" | "refresh" | "enrichment";
export const CATALOG_FACET_TRIGGERS: readonly CatalogFacetTrigger[] = [
  "sweep",
  "refresh",
  "enrichment",
];
export type CatalogFacetPolicyMode = "auto" | "review";
export type CatalogFacetReviewStatus =
  "mismatch" | "not_found" | "pending" | "error";
export const CATALOG_FACET_REVIEW_STATUSES: readonly CatalogFacetReviewStatus[] =
  ["mismatch", "not_found", "pending", "error"];
export type CatalogFacetChangeAction = "add" | "update" | "remove";
export const CATALOG_FACET_CHANGE_ACTIONS: readonly CatalogFacetChangeAction[] =
  ["add", "update", "remove"];

/** Counts by dimension, then by confidence (status) or action (batches). */
export type NestedCounts = Record<string, Record<string, number>>;

/** The artist facets' own status; the catalog's is `BrainStatus` (crate-brain.ts). */
export interface CatalogFacetsStatus {
  last_refresh: string | null;
  counts: NestedCounts;
  pending: number;
  mismatches: number;
  not_found: number;
  errors: number;
}

export interface CatalogFacetPolicy {
  min_confidence: Partial<Record<FacetDimension, FacetConfidence>>;
  modes: Partial<Record<CatalogFacetTrigger, CatalogFacetPolicyMode>>;
}

export interface CatalogFacetPolicyUpdate {
  min_confidence?: Partial<Record<FacetDimension, FacetConfidence>>;
  modes?: Partial<Record<CatalogFacetTrigger, CatalogFacetPolicyMode>>;
}

export interface CatalogFacetPolicyUpdateResponse extends CatalogFacetPolicy {
  change: {
    batch_id: number;
    turned_active: number;
    turned_inactive: number;
  } | null;
}

export type CatalogFacetBatchKind =
  "sweep" | "refresh" | "enrichment" | "policy";
export type CatalogFacetBatchStatus =
  "previewed" | "applied" | "undone" | "failed";

export interface CatalogFacetBatch {
  id: number;
  kind: CatalogFacetBatchKind;
  mode: CatalogFacetPolicyMode;
  status: CatalogFacetBatchStatus;
  catalog_version: string;
  created_at: string;
  applied_at?: string | null;
  undone_at?: string | null;
  counts: NestedCounts;
  summary: Record<string, unknown>;
}

export interface Page<T> {
  items: T[];
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface CatalogFacetChange {
  artist_id: number;
  artist_name: string | null;
  dimension: FacetDimension;
  slug: string;
  action: CatalogFacetChangeAction;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
}

export interface CatalogFacetBatchDetail {
  batch: CatalogFacetBatch;
  changes: Page<CatalogFacetChange>;
}

export interface CatalogFacetApplyResult {
  total: number;
  by_dimension: NestedCounts;
  active: number;
  inactive: number;
  skipped: number;
  rejected: number;
  curated: number;
  stale: number;
  dropped_count: number;
}

export interface CatalogFacetUndoResult {
  deleted: number;
  restored: number;
  skipped: number;
  superseded: number;
  rejected: number;
  missing_artist: number;
}

export interface CatalogFacetReviewItem {
  artist_id: number;
  name: string;
  mbid: string | null;
  status: CatalogFacetReviewStatus;
  name_match: boolean | null;
  catalog_version: string | null;
  error_code: string | null;
  checked_at: string;
}

export interface CatalogFacetRejection {
  artist_id: number;
  dimension: FacetDimension;
  slug: string;
}

export type CatalogFacetSuppressionMode = "hidden" | "min_confidence";

export interface CatalogFacetSuppressionRequest {
  dimension: FacetDimension;
  slug: string;
  mode: CatalogFacetSuppressionMode;
  min_confidence?: "medium" | "high";
  reason: string;
}

/** A catalog value Crate hides, or shows only above a confidence. */
export interface CatalogFacetSuppression {
  dimension: FacetDimension;
  slug: string;
  mode: CatalogFacetSuppressionMode;
  min_confidence: "medium" | "high" | null;
  reason: string;
  created_by: number | null;
  created_at: string;
  /** Artists carrying the value from the catalog, whatever its confidence. */
  affected_artists: number;
}

/** The policy batch a suppression change recorded, and what it turned. */
export interface CatalogFacetSuppressionChange {
  batch_id: number;
  turned_active: number;
  turned_inactive: number;
}

export const CATALOG_FACETS_PAGE_SIZE = 50;

function pageQuery(offset: number, limit = CATALOG_FACETS_PAGE_SIZE): string {
  return `limit=${limit}&offset=${offset}`;
}

export const catalogFacetsUrls = {
  status: `${CATALOG_FACETS_API}/status`,
  policy: `${CATALOG_FACETS_API}/policy`,
  batches: (offset: number) =>
    `${CATALOG_FACETS_API}/batches?${pageQuery(offset)}`,
  batch: (id: number, offset: number) =>
    `${CATALOG_FACETS_API}/batches/${id}?${pageQuery(offset)}`,
  suppressions: `${CATALOG_FACETS_API}/suppressions`,
  review: (status: CatalogFacetReviewStatus, offset: number) =>
    `${CATALOG_FACETS_API}/review?status=${status}&${pageQuery(offset)}`,
};

/** Queue a full-library sweep that leaves a batch for review. */
export function previewCatalogSweep(): Promise<{ task_id: string }> {
  return api<{ task_id: string }>(`${CATALOG_FACETS_API}/sweeps`, "POST", {
    mode: "preview",
  });
}

export function applyCatalogBatch(
  id: number,
): Promise<CatalogFacetApplyResult> {
  return api<CatalogFacetApplyResult>(
    `${CATALOG_FACETS_API}/batches/${id}/apply`,
    "POST",
  );
}

export function undoCatalogBatch(id: number): Promise<CatalogFacetUndoResult> {
  return api<CatalogFacetUndoResult>(
    `${CATALOG_FACETS_API}/batches/${id}/undo`,
    "POST",
  );
}

/** Partial update: only the given dimensions and triggers change. */
export function updateCatalogFacetPolicy(
  update: CatalogFacetPolicyUpdate,
): Promise<CatalogFacetPolicyUpdateResponse> {
  return api<CatalogFacetPolicyUpdateResponse>(
    `${CATALOG_FACETS_API}/policy`,
    "PUT",
    update,
  );
}

/** Forget a rejected value so the catalog may offer it again. */
export function clearCatalogFacetRejection(
  rejection: CatalogFacetRejection,
): Promise<{ cleared: boolean }> {
  return api<{ cleared: boolean }>(
    `${CATALOG_FACETS_API}/rejections`,
    "DELETE",
    rejection,
  );
}

export function suppressCatalogFacet(
  request: CatalogFacetSuppressionRequest,
): Promise<CatalogFacetSuppressionChange> {
  return api<CatalogFacetSuppressionChange>(
    catalogFacetsUrls.suppressions,
    "PUT",
    request,
  );
}

/** Undo a suppression: the value comes back exactly as the policy allows. */
export function clearCatalogFacetSuppression(
  dimension: FacetDimension,
  slug: string,
): Promise<CatalogFacetSuppressionChange> {
  return api<CatalogFacetSuppressionChange>(
    `${catalogFacetsUrls.suppressions}?dimension=${encodeURIComponent(dimension)}&slug=${encodeURIComponent(slug)}`,
    "DELETE",
  );
}

/** HTTP status of a failed admin API call, when the error carries one. */
export function apiErrorStatus(error: unknown): number | undefined {
  if (typeof error !== "object" || error === null) return undefined;
  const status = (error as { status?: unknown }).status;
  return typeof status === "number" ? status : undefined;
}
