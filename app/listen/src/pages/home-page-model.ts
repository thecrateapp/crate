import type { FacetTileData } from "@/components/facet/facet-types";
import type {
  HomeDiscoveryPayload,
  HomeHeroArtist,
  HomeRecommendedTrack,
  HomeUpcomingInsight,
  HomeUpcomingItem,
  ReplayMix,
} from "@/components/home/home-model";
import {
  homeUpcomingAlbumKey,
  selectHomeRadarItems,
} from "@/components/home/home-model";
import type { Track } from "@/contexts/PlayerContext";
import { albumCoverApiUrl } from "@/lib/library-routes";
import { toPlayableTrack } from "@/lib/playable-track";
import { toTrackRowData } from "@/lib/track-row-data";

export interface HomePageViewModel {
  currentDiscovery: HomeDiscoveryPayload;
  heroes: HomeHeroArtist[];
  recentGlobalArtists: HomeDiscoveryPayload["recent_global_artists"];
  facetMap: FacetTileData[];
  upcoming: HomeDiscoveryPayload["upcoming"];
  replay: ReplayMix | undefined;
  replayMonth: string | undefined;
  globalArtistsLoading: boolean;
  replayPreview: ReplayMix["items"];
  upcomingPreview: HomeUpcomingItem[];
  homeInsights: HomeUpcomingInsight[];
  recommendedTracks: ReturnType<typeof toTrackRowData>[];
}

export function buildHomePageViewModel(
  currentDiscovery: HomeDiscoveryPayload,
): HomePageViewModel {
  const heroRaw = currentDiscovery.hero ?? null;
  const heroes: HomeHeroArtist[] = Array.isArray(heroRaw)
    ? heroRaw
    : heroRaw
      ? [heroRaw]
      : [];
  const upcoming = currentDiscovery.upcoming;
  const replay = currentDiscovery.replay as ReplayMix | undefined;
  const replayMonth = replay?.window?.startsWith("month:")
    ? replay.window.slice(6)
    : undefined;
  const replayPreview = (replay?.items || []).slice(0, 4);
  const upcomingAlbumKeys = new Set(
    (currentDiscovery.upcoming_albums || []).map((album) =>
      homeUpcomingAlbumKey(album.artist_name, album.album_name),
    ),
  );

  return {
    currentDiscovery,
    heroes,
    recentGlobalArtists: currentDiscovery.recent_global_artists || [],
    facetMap: currentDiscovery.facet_map || [],
    upcoming,
    replay,
    replayMonth,
    globalArtistsLoading: false,
    replayPreview,
    upcomingPreview: selectHomeRadarItems(
      upcoming?.items || [],
      upcomingAlbumKeys,
    ),
    homeInsights: (upcoming?.insights || []).slice(0, 2),
    recommendedTracks: dedupeTrackRows(
      (currentDiscovery.recommended_tracks || []).map(
        (item: HomeRecommendedTrack) => toTrackRowData(item),
      ),
    ),
  };
}

function trackRowIdentity(track: ReturnType<typeof toTrackRowData>): string {
  return String(
    track.library_track_id ??
      track.global_track_uid ??
      track.entity_uid ??
      track.path ??
      [track.artist, track.album, track.title].join(":"),
  );
}

export function dedupeTrackRows(
  tracks: ReturnType<typeof toTrackRowData>[],
): ReturnType<typeof toTrackRowData>[] {
  const seen = new Set<string>();
  return tracks.filter((track) => {
    const identity = trackRowIdentity(track);
    if (seen.has(identity)) return false;
    seen.add(identity);
    return true;
  });
}

export function toPlayerTrack(item: HomeRecommendedTrack): Track {
  return toPlayableTrack(item, {
    cover:
      item.artist && item.album
        ? albumCoverApiUrl(
            {
              albumId: item.album_id,
              globalAlbumUid: item.global_album_uid,
              albumEntityUid: item.album_entity_uid,
              artistEntityUid: item.artist_entity_uid,
              albumSlug: item.album_slug,
              artistName: item.artist,
              albumName: item.album,
            },
            { size: 512 },
          ) || undefined
        : undefined,
  });
}

export function homePlaylistPath(playlistId: string): string {
  return `/home/playlist/${encodeURIComponent(playlistId)}`;
}
