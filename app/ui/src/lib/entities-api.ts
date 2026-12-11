import { api } from "@/lib/api";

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
