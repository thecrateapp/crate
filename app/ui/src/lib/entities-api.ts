import { api } from "@/lib/api";
import { apiErrorText } from "@/lib/agent-plan-presentation";
import { apiErrorStatus } from "@/lib/catalog-facets";
import { apiErrorCode } from "@/lib/error-inbox";

export type EntityKind = "scene" | "label";
export type SceneKind = "city" | "region" | "national" | "collective" | "translocal";
export type EntityRef = { slug: string; name: string };
export type ArtistEntity = EntityRef & {
  source: string;
  role?: string | null;
  kind?: SceneKind;
  place?: string | null;
};
export type EntityMember = {
  artist_id: number;
  name: string;
  slug?: string | null;
  source: string;
  role?: string | null;
  top_albums: { id: number; slug?: string | null; name: string; year?: string | null }[];
};
export type MusicEntity = EntityRef & {
  kind?: SceneKind;
  place?: string | null;
  country?: string | null;
  genre_slug?: string | null;
  first_year?: number | null;
  last_year?: number | null;
  broader?: EntityRef | null;
  narrower?: EntityRef[];
  anchors?: EntityRef[];
  anchored_scenes?: EntityRef[];
  description?: string;
  description_source?: string;
  description_model?: string | null;
  cover_url?: string | null;
  musicbrainz_mbid?: string | null;
  discogs_ids?: (number | string)[];
  source: "seed" | "manual" | "ai" | "migrated";
  reviewed: boolean;
  artist_count: number;
  aliases?: string[];
  raw_tags?: EntityRef[];
  members?: EntityMember[];
};

export type EntityPage = { items: MusicEntity[]; total: number };
export type EntityListParams = {
  q?: string;
  kind?: SceneKind;
  reviewed?: boolean;
  limit?: number;
  offset?: number;
};

export const SCENE_KIND_OPTIONS: { value: SceneKind; label: string }[] = [
  { value: "city", label: "City" },
  { value: "region", label: "Region" },
  { value: "national", label: "National" },
  { value: "collective", label: "Collective" },
  { value: "translocal", label: "Translocal" },
];

export function entityUrl(kind: EntityKind, slug?: string) {
  const base = `/api/${kind}s`;
  return slug ? `${base}/${encodeURIComponent(slug)}` : base;
}

export function entityListUrl(kind: EntityKind, params: EntityListParams = {}) {
  const search = new URLSearchParams({ limit: String(params.limit ?? 50) });
  if (params.q) search.set("q", params.q);
  if (params.kind && kind === "scene") search.set("kind", params.kind);
  if (params.reviewed !== undefined) search.set("reviewed", String(params.reviewed));
  if (params.offset) search.set("offset", String(params.offset));
  return `${entityUrl(kind)}?${search}`;
}

export function entityAdminPath(kind: EntityKind, slug?: string) {
  const params = new URLSearchParams({ view: `${kind}s` });
  if (slug) params.set(kind, slug);
  return `/genres?${params}`;
}

export function listEntities(kind: EntityKind, params?: EntityListParams) {
  return api<EntityPage>(entityListUrl(kind, params));
}
export function getEntity(kind: EntityKind, slug: string) {
  return api<MusicEntity>(entityUrl(kind, slug));
}

export function removeEntityCover(kind: EntityKind, slug: string) {
  return api<MusicEntity>(`${entityUrl(kind, slug)}/cover`, "DELETE");
}
export function saveEntity(kind: EntityKind, slug: string, body: Record<string, unknown>) {
  return api<MusicEntity>(entityUrl(kind, slug), "PATCH", body);
}
export function createEntity(kind: EntityKind, body: Record<string, unknown>) {
  return api<MusicEntity>(entityUrl(kind), "POST", body);
}
export function deleteEntity(kind: EntityKind, slug: string) {
  return api<{ ok: boolean }>(entityUrl(kind, slug), "DELETE");
}
export function addAlias(kind: EntityKind, slug: string, alias: string) {
  return api<MusicEntity>(`${entityUrl(kind, slug)}/aliases`, "POST", { alias });
}
export function removeAlias(kind: EntityKind, slug: string, alias: string) {
  return api<MusicEntity>(`${entityUrl(kind, slug)}/aliases/${encodeURIComponent(alias)}`, "DELETE");
}
export function mergeEntity(kind: EntityKind, slug: string, into: string) {
  return api<MusicEntity>(`${entityUrl(kind, slug)}/merge`, "POST", { into });
}
export function setAnchors(slug: string, labelSlugs: string[]) {
  return api<MusicEntity>(`${entityUrl("scene", slug)}/anchors`, "PUT", { label_slugs: labelSlugs });
}
export function generateDescription(kind: EntityKind, slug: string) {
  return api<{ task_id: string }>(`${entityUrl(kind, slug)}/description/generate`, "POST");
}
export function saveDescription(kind: EntityKind, slug: string, description: string, aiTaskId?: string) {
  return saveEntity(kind, slug, { description, ...(aiTaskId ? { ai_task_id: aiTaskId } : {}) });
}
export function queueEntitySweep(limit: number) {
  return api<{ task_id: string }>("/api/scenes/enrichment/sweep", "POST", { limit });
}


export function changeArtistEntity(kind: EntityKind, slug: string, artistId: number, method: "PUT" | "DELETE") {
  return api(`${entityUrl(kind, slug)}/artists/${artistId}`, method);
}

export function setRawTagLinks(kind: EntityKind, slug: string, genreSlugs: string[]) {
  return api<MusicEntity>(`${entityUrl(kind, slug)}/raw-tags`, "PUT", { genre_slugs: genreSlugs });
}

// --- AI refinement (scenes.refine, labels.refine) ----------------------------
// Hand-written from app/crate/entity_refinement.py (EntityRefinementResult) and
// app/crate/api/schemas/entity_refinement.py: the proposal is a task result, so
// it is not in the OpenAPI spec.

export type RefinementConfidence = "high" | "medium" | "low";
export type RefinementDerivedVia = "tag" | "catalog";
export type RefinableField =
  | "kind" | "place" | "country" | "first_year" | "last_year" | "genre_slug" | "broader" | "anchors";
export type RefinementFieldValue = number | string | string[] | null;

export type RefinementRemoval = {
  artist_id: number;
  name: string;
  source: "ai" | "seed";
  reason: string;
  confidence: RefinementConfidence;
  /** The artist stays listed through these after its stored row is removed. */
  also_derived: RefinementDerivedVia[];
};
export type RefinementAddition = {
  artist_id: number;
  name: string;
  reason: string;
  confidence: RefinementConfidence;
};
export type RefinementDerivedFinding = {
  artist_id: number;
  name: string;
  via: RefinementDerivedVia[];
  reason: string;
  confidence: RefinementConfidence;
};
export type RefinementChange = {
  field: RefinableField;
  current: RefinementFieldValue;
  proposed: RefinementFieldValue;
  reason: string;
};
export type RefinementAlias = { alias: string; reason: string };
export type RefinementDrop = { item: string; why: string };

export type EntityRefinementResult = {
  entity: { kind: EntityKind; slug: string; name: string; entity_uid: string };
  members: {
    remove: RefinementRemoval[];
    add: RefinementAddition[];
    derived: RefinementDerivedFinding[];
  };
  metadata: { changes: RefinementChange[]; aliases: RefinementAlias[] };
  summary: string;
  dropped: RefinementDrop[];
  context: { members: number; member_total: number; candidates: number; truncated: boolean };
  model: string | null;
  saved: boolean;
};

export type EntityRefinementApproval = {
  task_id: string;
  remove_artist_ids: number[];
  add_artist_ids: number[];
  metadata_fields: RefinableField[];
  aliases: string[];
};
export type EntityRefinementApprovalResult = {
  slug: string;
  removed: number[];
  added: number[];
  metadata_applied: string[];
  aliases_added: string[];
  /** Removed artists that stay listed through a tag or the catalog. */
  still_listed: number[];
  skipped: RefinementDrop[];
};

/** Queue a refinement proposal; its result arrives through the task events. */
export function requestEntityRefinement(kind: EntityKind, slug: string) {
  return api<{ task_id: string }>(`${entityUrl(kind, slug)}/refine`, "POST");
}

/** Apply the reviewed selection of the proposal named by `task_id`. */
export function approveEntityRefinement(kind: EntityKind, slug: string, body: EntityRefinementApproval) {
  return api<EntityRefinementApprovalResult>(`${entityUrl(kind, slug)}/refine/approve`, "POST", body);
}

/** Fills the lists a task result may omit, so the dialog can read every one. */
export function normalizeEntityRefinement(result: Record<string, unknown> | undefined): EntityRefinementResult | null {
  if (!result || typeof result !== "object" || !result.entity) return null;
  const value = result as Partial<EntityRefinementResult>;
  return {
    entity: value.entity!,
    members: {
      remove: value.members?.remove ?? [],
      add: value.members?.add ?? [],
      derived: value.members?.derived ?? [],
    },
    metadata: { changes: value.metadata?.changes ?? [], aliases: value.metadata?.aliases ?? [] },
    summary: value.summary ?? "",
    dropped: value.dropped ?? [],
    context: { members: 0, member_total: 0, candidates: 0, truncated: false, ...value.context },
    model: value.model ?? null,
    saved: value.saved ?? false,
  };
}

/** Nothing the curator could apply: no removal, addition, change or alias. */
export function isEmptyRefinement(result: EntityRefinementResult): boolean {
  return !result.members.remove.length && !result.members.add.length
    && !result.metadata.changes.length && !result.metadata.aliases.length;
}

const AI_UNAVAILABLE_CODES = new Set([
  "AI_ACTION_DISABLED", "AI_ACTION_UNKNOWN", "AI_PROFILE_UNKNOWN", "AI_PROFILE_INCOMPATIBLE",
  "AI_CONNECTION_UNAVAILABLE", "AI_CREDENTIAL_REQUIRED", "AI_CREDENTIAL_UNAVAILABLE",
  "AI_MODEL_INCOMPATIBLE", "AI_MODEL_UNVALIDATED", "AI_CONFIGURATION_INVALID",
]);

function detailMessage(error: unknown): string | null {
  try {
    const body = JSON.parse(error instanceof Error ? error.message : "") as { detail?: { message?: unknown } };
    return typeof body.detail?.message === "string" && body.detail.message.trim() ? body.detail.message : null;
  } catch {
    return null;
  }
}

/** Why a refinement could not be queued, in words: the 422 `{code, message}` of an AI setup problem first. */
export function entityRefinementErrorText(kind: EntityKind, error: unknown): string {
  const code = apiErrorCode(error);
  if (code === "AI_CONTEXT_STALE" || code === "AI_CONFIGURATION_CONFLICT")
    return "The AI configuration is changing. Try again in a moment.";
  if (code && AI_UNAVAILABLE_CODES.has(code))
    return `No usable model is bound to Refine ${kind}. Bind one in AI models.`;
  if (code) return detailMessage(error) ?? `Could not refine this ${kind}.`;
  if (apiErrorStatus(error) === 409) return `A refinement of this ${kind} is already running.`;
  return apiErrorText(error, `Could not refine this ${kind}.`);
}

/** Why an approval was refused: 403, 409 and 422 each say what to do next. */
export function refinementApprovalErrorText(error: unknown): string {
  const detail = apiErrorText(error, "");
  switch (apiErrorStatus(error)) {
    case 403:
      return "You do not have permission to apply part of this selection. Nothing was applied.";
    case 409:
      return `This proposal can no longer be applied${detail ? `: ${detail}` : ""}. Run the refinement again.`;
    case 422:
      return `The selection was not applied${detail ? `: ${detail}` : ""}.`;
    default:
      return detail || "Could not apply the refinement.";
  }
}
