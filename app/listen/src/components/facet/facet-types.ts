/** Wire contracts for `GET /api/scenes/{slug}` and `GET /api/labels/{slug}`. */
import type { GenreFacetProfileItem } from "@crate/ui/domain/genres/FacetPill";
import type { FacetPageKind } from "../../lib/facet-routes";

export type EntityKind = "scene" | "label";

export type SceneKindValue =
  | "city"
  | "region"
  | "national"
  | "collective"
  | "translocal";

export interface EntityRef {
  slug: string;
  name: string;
}

export interface EntityMemberAlbum {
  id: number;
  name: string;
  slug?: string | null;
  year?: string | null;
}

export interface EntityMember {
  artist_id: number;
  name: string;
  slug?: string | null;
  album_count?: number | null;
  top_albums: EntityMemberAlbum[];
}

interface EntityDetailBase extends EntityRef {
  description: string;
  country?: string | null;
  artist_count: number;
  aliases: string[];
  members: EntityMember[];
  cover_url?: string | null;
}

export interface SceneDetail extends EntityDetailBase {
  kind: SceneKindValue;
  place?: string | null;
  genre_slug?: string | null;
  first_year?: number | null;
  last_year?: number | null;
  broader?: EntityRef | null;
  narrower: EntityRef[];
  anchors: EntityRef[];
}

export interface LabelDetail extends EntityDetailBase {
  anchored_scenes: EntityRef[];
}

export interface FacetContextTile {
  kind: FacetPageKind;
  slug: string;
  name: string;
  relation: string;
  href: string;
}

export interface FacetMember {
  artistId: number;
  slug: string | null;
  name: string;
  albumCount: number | null;
}

export interface FacetAlbum {
  albumId: number;
  slug: string | null;
  name: string;
  artist: string;
  year: string | null;
}

export interface FacetPageModel {
  kind: EntityKind;
  slug: string;
  name: string;
  eyebrow: string;
  subtitle: string | null;
  description: string | null;
  artistCount: number;
  facets: GenreFacetProfileItem[];
  context: { title: string; subtitle: string; tiles: FacetContextTile[] };
  membersTitle: string;
  albumsTitle: string;
  members: FacetMember[];
  albums: FacetAlbum[];
  coverUrl: string | null;
  mosaicArtistIds: number[];
}
