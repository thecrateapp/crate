import type { TrackMediaMetadata } from "@/lib/track-media-metadata";
import type { MoodPreset } from "./explore-browse-types";
import { api } from "@/lib/api";
import type { Track } from "@/contexts/PlayerContext";
import type { PlaylistArtworkTrack } from "@/components/playlists/PlaylistArtwork";
import type { UpcomingItem } from "@/components/upcoming/upcoming-model";
import { albumCoverApiUrl } from "@/lib/library-routes";
import { toPlayableTrack } from "@/lib/playable-track";
import type {
  FacetGenreArtist,
  FacetTileData,
} from "@/components/facet/facet-types";
import type { GlobalArtist } from "@/components/home/home-model";

export interface SearchArtist {
  id?: number;
  entity_uid?: string;
  slug?: string;
  name: string;
  album_count: number;
  has_photo: boolean;
}

export interface SearchAlbum {
  id: number;
  entity_uid?: string;
  slug?: string;
  artist: string;
  artist_id?: number;
  artist_entity_uid?: string;
  artist_slug?: string;
  name: string;
  year: string;
  has_cover: boolean;
}

export interface SearchTrack extends TrackMediaMetadata {
  id: number;
  entity_uid?: string;
  slug?: string;
  title: string;
  artist: string;
  artist_id?: number;
  artist_entity_uid?: string;
  artist_slug?: string;
  album: string;
  album_id?: number;
  album_entity_uid?: string;
  album_slug?: string;
  path: string;
  duration: number;
  bpm?: number | null;
  audio_key?: string | null;
  audio_scale?: string | null;
  energy?: number | null;
  danceability?: number | null;
  valence?: number | null;
  bliss_vector?: number[] | null;
}

export interface SearchResults {
  artists: SearchArtist[];
  albums: SearchAlbum[];
  tracks: SearchTrack[];
}

export interface BrowseFilters {
  genres: {
    name: string;
    slug?: string | null;
    count: number;
    description?: string | null;
    top_artists?: string[];
    cover_url?: string | null;
  }[];
  decades: string[];
}

export interface SystemPlaylist {
  id: number;
  name: string;
  description?: string;
  category?: string | null;
  cover_data_url?: string | null;
  artwork_tracks?: PlaylistArtworkTrack[];
  track_count: number;
  follower_count: number;
  is_followed: boolean;
  is_smart: boolean;
}

export type { MoodPreset } from "./explore-browse-types";

export interface ExplorePageData {
  filters: BrowseFilters;
  playlists: SystemPlaylist[];
  moods: MoodPreset[];
  recent_global_artists?: GlobalArtist[];
  /** Absent on payloads cached before the keys existed. */
  scenes?: FacetTileData[];
  labels?: FacetTileData[];
}

interface PlaylistDetailTrack extends TrackMediaMetadata {
  id?: number;
  track_id?: number;
  track_entity_uid?: string;
  track_path: string;
  title: string;
  artist: string;
  artist_id?: number;
  artist_entity_uid?: string;
  artist_slug?: string;
  album: string;
  album_id?: number;
  album_entity_uid?: string;
  album_slug?: string;
  duration: number;
  bpm?: number | null;
  audio_key?: string | null;
  audio_scale?: string | null;
  energy?: number | null;
  danceability?: number | null;
  valence?: number | null;
  bliss_vector?: number[] | null;
}

interface PlaylistDetailData {
  id: number;
  name: string;
  cover_data_url?: string | null;
  tracks: PlaylistDetailTrack[];
}

export interface GenreDetail {
  id: number;
  name: string;
  slug: string;
  canonical_slug?: string | null;
  description?: string | null;
  canonical_description?: string | null;
  external_description?: string | null;
  cover_url?: string | null;
  artist_count?: number;
  album_count?: number;
  track_count?: number;
  artists: {
    artist_name: string;
    artist_id?: number;
    global_artist_uid?: string;
    artist_entity_uid?: string;
    artist_slug?: string;
    album_count: number;
    track_count: number;
    has_photo?: boolean;
    photo_url?: string | null;
    listeners: number | null;
    membership?: "direct" | "inherited";
  }[];
  albums: {
    album_id?: number | null;
    global_album_uid?: string;
    album_entity_uid?: string;
    album_slug?: string;
    artist: string;
    artist_id?: number;
    artist_entity_uid?: string;
    artist_slug?: string;
    name: string;
    year: string;
    track_count: number;
    has_cover: boolean;
    cover_url?: string | null;
    membership?: "direct" | "inherited";
  }[];
  shows?: UpcomingItem[];
  related_genres?: {
    slug: string;
    name: string;
    page_slug?: string | null;
    relation_type: string;
    relation_label: string;
    description?: string | null;
    artist_count: number;
    album_count: number;
    content_score?: number;
    cover_url?: string | null;
    top_artist_global_uid?: string | null;
    top_artist_id?: number | null;
    top_artist_photo_url?: string | null;
  }[];
}

export type GenreArtist = GenreDetail["artists"][number];

/** A filtered genre artist (`/api/me/facets/genre/...`) as a genre page row. */
export function toGenreArtist(artist: FacetGenreArtist): GenreArtist {
  return {
    artist_name: artist.artist_name,
    artist_id: artist.artist_id ?? undefined,
    artist_slug: artist.artist_slug ?? undefined,
    album_count: artist.album_count ?? 0,
    track_count: artist.track_count ?? 0,
    // Unknown stays undefined so the card keeps its normal photo fallback.
    has_photo: artist.has_photo == null ? undefined : Boolean(artist.has_photo),
    listeners: artist.listeners ?? null,
  };
}

export interface DecadeArtists {
  items: {
    id?: number;
    entity_uid?: string | null;
    global_uid?: string | null;
    global_artist_uid?: string | null;
    slug?: string;
    name: string;
    albums: number;
    tracks: number;
    has_photo: boolean;
  }[];
  total: number;
}

export async function loadSystemPlaylistTracks(playlistId: number): Promise<{
  tracks: Track[];
  source: {
    type: "playlist";
    name: string;
    id: number;
    radio: { seedType: "playlist"; seedId: number };
  };
}> {
  const data = await api<PlaylistDetailData>(
    `/api/curation/playlists/${playlistId}`,
  );
  return {
    tracks: (data.tracks || []).map((track) =>
      toPlayableTrack(track, {
        cover:
          track.artist && track.album
            ? albumCoverApiUrl(
                {
                  albumId: track.album_id,
                  albumEntityUid: track.album_entity_uid,
                  artistEntityUid: track.artist_entity_uid,
                  albumSlug: track.album_slug,
                  artistName: track.artist,
                  albumName: track.album,
                },
                { size: 512 },
              )
            : data.cover_data_url || undefined,
      }),
    ),
    source: {
      type: "playlist",
      name: data.name,
      id: playlistId,
      radio: { seedType: "playlist", seedId: playlistId },
    },
  };
}
