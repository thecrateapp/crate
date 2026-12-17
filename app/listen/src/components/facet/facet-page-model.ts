import type { TFunction } from "i18next";
import type { GenreFacetProfileItem } from "@crate/ui/domain/genres/FacetPill";
import { facetPagePath, type FacetPageKind } from "../../lib/facet-routes";
import type {
  EntityKind,
  EntityMember,
  FacetAlbum,
  FacetContextTile,
  FacetMember,
  FacetPageModel,
  FacetTileData,
  LabelDetail,
  RelatedEntityRef,
  SceneDetail,
} from "./facet-types";

const MOSAIC_ARTIST_LIMIT = 4;

function text(value: string | null | undefined): string | null {
  const trimmed = value?.trim();
  return trimmed ? trimmed : null;
}

function keyFor(value: string): string {
  return value
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-+|-+$/g, "");
}

function subtitleFor(
  detail: SceneDetail | LabelDetail,
  t: TFunction,
): string | null {
  const scene = "kind" in detail ? detail : null;
  const first = scene?.first_year ?? null;
  const last = scene?.last_year ?? null;
  let years: string | null = null;
  if (first != null && first === last) years = String(first);
  else if (first != null && last != null)
    years = t("facet.years.range", { first, last });
  else if (first != null) years = t("facet.years.from", { first });
  else if (last != null) years = t("facet.years.until", { last });

  const parts = [text(scene?.place), text(detail.country), years].filter(
    (part): part is string => part !== null,
  );
  return parts.length ? parts.join(" · ") : null;
}

function facetsFor(
  detail: SceneDetail | LabelDetail,
  t: TFunction,
): GenreFacetProfileItem[] {
  const facets: GenreFacetProfileItem[] = [];
  const genreSlug = "kind" in detail ? text(detail.genre_slug) : null;
  if (genreSlug)
    facets.push({
      dimension: t("facet.dimension.genre"),
      slug: genreSlug,
      name: genreSlug.replace(/-/g, " "),
      href: facetPagePath("genre", genreSlug),
    });
  const country = text(detail.country);
  if (country)
    facets.push({
      dimension: t("facet.dimension.origin"),
      slug: `origin-${keyFor(country) || "unknown"}`,
      name: country,
    });
  const seen = new Set<string>();
  for (const raw of detail.aliases) {
    const alias = text(raw);
    if (!alias) continue;
    const slug = `alias-${keyFor(alias) || alias}`;
    if (seen.has(slug)) continue;
    seen.add(slug);
    facets.push({
      dimension: t("facet.dimension.alsoKnownAs"),
      slug,
      name: alias,
    });
  }
  return facets;
}

function tilesFor(
  detail: SceneDetail | LabelDetail,
  t: TFunction,
): FacetContextTile[] {
  const tile = (
    kind: FacetPageKind,
    ref: RelatedEntityRef,
    relation: string,
  ): FacetContextTile => ({
    kind,
    slug: ref.slug,
    name: ref.name,
    relation,
    href: facetPagePath(kind, ref.slug),
    artistCount: typeof ref.artist_count === "number" ? ref.artist_count : null,
    coverUrl: ref.cover_url ?? null,
    mosaicArtistIds: (ref.top_artist_ids ?? []).slice(0, MOSAIC_ARTIST_LIMIT),
  });
  if (!("kind" in detail))
    return (detail.anchored_scenes ?? []).map((ref) =>
      tile("scene", ref, t("facet.context.scene")),
    );
  return [
    ...(detail.broader
      ? [tile("scene", detail.broader, t("facet.context.partOf"))]
      : []),
    ...(detail.narrower ?? []).map((ref) =>
      tile("scene", ref, t("facet.context.inside")),
    ),
    ...(detail.anchors ?? []).map((ref) =>
      tile("label", ref, t("facet.context.label")),
    ),
  ];
}

/** The shared tile's data for a context tile; a missing count reads as 0. */
export function toFacetTileData(tile: FacetContextTile): FacetTileData {
  return {
    kind: tile.kind,
    slug: tile.slug,
    name: tile.name,
    artist_count: tile.artistCount ?? 0,
    cover_url: tile.coverUrl,
    top_artist_ids: tile.mosaicArtistIds,
  };
}

/** Entity members as the page's artist cards; also maps filtered reads. */
export function toFacetMembers(members: EntityMember[]): FacetMember[] {
  return members.map((member) => ({
    artistId: member.artist_id,
    slug: member.slug ?? null,
    name: member.name,
    albumCount: member.album_count ?? null,
  }));
}

function albumsFor(members: EntityMember[]): FacetAlbum[] {
  const seen = new Set<number>();
  const albums: FacetAlbum[] = [];
  for (const member of members) {
    for (const album of member.top_albums ?? []) {
      if (seen.has(album.id)) continue;
      seen.add(album.id);
      albums.push({
        albumId: album.id,
        slug: album.slug ?? null,
        name: album.name,
        artist: member.name,
        year: album.year ?? null,
      });
    }
  }
  return albums;
}

/** Adapts a scene or label payload to what the facet page renders. */
export function buildFacetPageModel(
  kind: EntityKind,
  detail: SceneDetail | LabelDetail,
  t: TFunction,
): FacetPageModel {
  const members = detail.members ?? [];
  return {
    kind,
    slug: detail.slug,
    name: detail.name,
    eyebrow: t(`facet.kind.${kind}`),
    subtitle: subtitleFor(detail, t),
    description: text(detail.description),
    artistCount: detail.artist_count,
    facets: facetsFor(detail, t),
    context: {
      title: t(`facet.${kind}.contextTitle`),
      subtitle: t(`facet.${kind}.contextSubtitle`),
      tiles: tilesFor(detail, t),
    },
    membersTitle: t(`facet.${kind}.membersTitle`),
    albumsTitle: t(`facet.${kind}.albumsTitle`),
    members: toFacetMembers(members),
    albums: albumsFor(members),
    coverUrl: detail.cover_url ?? null,
    mosaicArtistIds: members
      .slice(0, MOSAIC_ARTIST_LIMIT)
      .map((member) => member.artist_id),
  };
}
