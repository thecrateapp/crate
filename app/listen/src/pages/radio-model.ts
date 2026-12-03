import { albumCoverApiUrl, artistPhotoApiUrl } from "@/lib/library-routes";

import type { RadioMode, SearchResult } from "./radio-types";
export type { EndpointType, RadioMode, SearchResult } from "./radio-types";
export type StationSeedType = "artist" | "genre";

export interface PersonalizedRadioStation {
  type: StationSeedType;
  seed_type: StationSeedType;
  seed_value: string;
  seed_label: string;
  seed_subtitle?: string | null;
  title: string;
  subtitle?: string | null;
  play_count?: number;
  minutes_listened?: number;
  artist_id?: number | null;
  global_artist_uid?: string | null;
  artist_entity_uid?: string | null;
  artist_slug?: string | null;
  artist_name?: string | null;
  genre_slug?: string | null;
  genre_name?: string | null;
  album_id?: number | null;
  album_entity_uid?: string | null;
  album_slug?: string | null;
  album_name?: string | null;
  cover_url?: string | null;
}

export interface PersonalizedRadioStationsResponse {
  artist_stations: PersonalizedRadioStation[];
  genre_stations: PersonalizedRadioStation[];
}

export interface RadioSearchResponse {
  artists?: {
    id: number;
    entity_uid?: string;
    name: string;
    slug?: string;
  }[];
  albums?: {
    id: number;
    entity_uid?: string;
    name: string;
    artist: string;
    artist_entity_uid?: string;
    slug?: string;
  }[];
}

export interface RadioGenre {
  slug: string;
  name: string;
}

export interface RadioFacet {
  dimension: "scene" | "era" | "origin" | "label";
  slug: string;
  name: string;
  artist_count?: number;
}

export type RadioState = {
  discoveryAvailable: boolean;
  starting: boolean;
  activeSession: string | null;
  activeMode: RadioMode | null;
  seedLabel: string;
  query: string;
  results: SearchResult[];
  searching: boolean;
  searchError: boolean;
};

export type RadioAction =
  | { type: "set-discovery-available"; value: boolean }
  | { type: "start-request" }
  | { type: "start-failed" }
  | {
      type: "radio-started";
      sessionId: string;
      mode: RadioMode;
      seedLabel: string;
    }
  | { type: "set-query"; value: string }
  | { type: "search-started" }
  | { type: "search-cleared" }
  | { type: "search-succeeded"; value: SearchResult[] }
  | { type: "search-failed" }
  | { type: "search-finished" };

export const initialRadioState: RadioState = {
  discoveryAvailable: false,
  starting: false,
  activeSession: null,
  activeMode: null,
  seedLabel: "",
  query: "",
  results: [],
  searching: false,
  searchError: false,
};

export function radioReducer(
  state: RadioState,
  action: RadioAction,
): RadioState {
  switch (action.type) {
    case "set-discovery-available":
      return { ...state, discoveryAvailable: action.value };
    case "start-request":
      return { ...state, starting: true };
    case "start-failed":
      return { ...state, starting: false };
    case "radio-started":
      return {
        ...state,
        starting: false,
        activeSession: action.sessionId,
        activeMode: action.mode,
        seedLabel: action.seedLabel,
      };
    case "set-query":
      return { ...state, query: action.value };
    case "search-started":
      return { ...state, searching: true, searchError: false };
    case "search-cleared":
      return { ...state, results: [], searching: false, searchError: false };
    case "search-succeeded":
      return {
        ...state,
        results: action.value,
        searching: false,
        searchError: false,
      };
    case "search-failed":
      return { ...state, results: [], searching: false, searchError: true };
    case "search-finished":
      return { ...state, searching: false };
  }
}

export function stationLabel(station: PersonalizedRadioStation): string {
  return (
    station.seed_label ||
    station.genre_name ||
    station.artist_name ||
    station.title.replace(/\s+Radio$/i, "")
  );
}

export function buildSearchResults(
  searchData: RadioSearchResponse,
  genresData: RadioGenre[],
  query: string,
  facetsData: RadioFacet[] = [],
): SearchResult[] {
  const items: SearchResult[] = [];
  const queryLower = query.toLowerCase();

  for (const genre of genresData
    .filter((item) => item.name.toLowerCase().includes(queryLower))
    .slice(0, 3)) {
    items.push({ type: "genre", value: genre.slug, label: genre.name });
  }
  for (const facet of facetsData
    .filter((item) => item.name.toLowerCase().includes(queryLower))
    .slice(0, 4)) {
    items.push({
      type: "facet",
      value: `${facet.dimension}:${facet.slug}`,
      label: `${facet.dimension}: ${facet.name}`,
    });
  }
  for (const artist of searchData.artists?.slice(0, 3) ?? []) {
    items.push({
      type: "artist",
      value: artist.entity_uid || String(artist.id),
      label: artist.name,
      imageUrl: artistPhotoApiUrl(
        {
          artistId: artist.id,
          artistEntityUid: artist.entity_uid,
          artistSlug: artist.slug,
          artistName: artist.name,
        },
        { size: 128 },
      ),
    });
  }
  for (const album of searchData.albums?.slice(0, 3) ?? []) {
    items.push({
      type: "album",
      value: album.entity_uid || String(album.id ?? 0),
      label: `${album.name} — ${album.artist}`,
      imageUrl: albumCoverApiUrl(
        {
          albumId: album.id,
          albumEntityUid: album.entity_uid,
          artistEntityUid: album.artist_entity_uid,
          albumSlug: album.slug,
          albumName: album.name,
          artistName: album.artist,
        },
        { size: 128 },
      ),
    });
  }
  return items;
}

export function stationSeedValue(station: PersonalizedRadioStation): string {
  return (
    station.seed_value ||
    station.genre_slug ||
    (station.artist_id != null ? String(station.artist_id) : "")
  );
}
