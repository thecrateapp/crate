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

/**
 * A related scene or label. The enrichment fields are optional because
 * responses cached before they existed lack them.
 */
export interface RelatedEntityRef extends EntityRef {
  artist_count?: number;
  /** Relative API path of the related entity's cover. */
  cover_url?: string | null;
  /** Up to four member artist ids for the mosaic. */
  top_artist_ids?: number[];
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
  broader?: RelatedEntityRef | null;
  narrower: RelatedEntityRef[];
  anchors: RelatedEntityRef[];
}

export interface LabelDetail extends EntityDetailBase {
  anchored_scenes: RelatedEntityRef[];
}

export interface FacetContextTile {
  kind: FacetPageKind;
  slug: string;
  name: string;
  relation: string;
  href: string;
  /** Null when the payload has no count; 0 is kept and hidden by the view. */
  artistCount: number | null;
  coverUrl: string | null;
  mosaicArtistIds: number[];
}

/** A genre, scene or label tile as the API returns it. */
export interface FacetTileData {
  kind: FacetPageKind;
  slug: string;
  name: string;
  artist_count: number;
  cover_url: string | null;
  top_artist_ids: number[];
  /**
   * Home "Your map" only: a facet the user plays ("heard") or a scene next to
   * those ("near"). Explore tiles do not carry it.
   */
  reason?: "heard" | "near";
}

/**
 * `GET /api/me/facets/{kind}/{slug}/summary`: the signed-in user's listening.
 * `plays` and `heard_artists` cover the last 90 days; `new_artists` counts the
 * artists never heard. For a genre `slug` may be the raw genre slug, not the
 * one requested, so nothing is keyed on it.
 */
export interface FacetSummary {
  kind: FacetPageKind;
  slug: string;
  window: string;
  plays: number;
  heard_artists: number;
  total_artists: number;
  new_artists: number;
  last_played_at: string | null;
}

/** The artist list filter on facet pages; Heard and New are all time. */
export type FacetArtistFilter = "all" | "heard" | "new";

/**
 * A genre item of `GET /api/me/facets/genre/{slug}/artists`: the genre page's
 * artist shape. Scene and label items are `EntityMember`s.
 */
export interface FacetGenreArtist {
  artist_name: string;
  artist_id?: number | null;
  artist_slug?: string | null;
  album_count?: number | null;
  track_count?: number | null;
  has_photo?: boolean | number | null;
  listeners?: number | null;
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
