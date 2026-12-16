import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, useParams } from "react-router";
import { MediaGrid } from "@crate/ui/domain/lists";
import { BackLink } from "@crate/ui/domain/navigation/BackLink";
import { PageHeader } from "@crate/ui/domain/navigation/PageHeader";
import { EmptyState, ErrorState } from "@crate/ui/domain/states";
import { notify } from "@crate/ui/lib/notify";

import { AlbumCard } from "@/components/cards/AlbumCard";
import { ArtistCard } from "@/components/cards/ArtistCard";
import { TrackRow, type TrackRowData } from "@/components/cards/TrackRow";
import { FacetTile } from "@/components/facet/FacetTile";
import {
  facetKindKickerKey,
  facetTileKey,
} from "@/components/home/HomeFacetMap";
import { CrateLoader } from "@/components/ui/CrateLoader";
import {
  CoreTracksPlaylistCard,
  CustomMixCard,
  RadioStationCard,
  RecentEntityRow,
  openRecentItemPath,
} from "@/components/home/HomeDiscoverySections";
import type {
  HomeGeneratedPlaylistDetail,
  HomeGeneratedPlaylistSummary,
  HomeRadioStation,
  HomeRecommendedTrack,
  HomeSectionDetailPayload,
  HomeSectionId,
} from "@/components/home/home-model";
import { usePlayerActions, type Track } from "@/contexts/PlayerContext";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import {
  fetchAlbumRadio,
  fetchArtistRadio,
  fetchHomePlaylistRadio,
} from "@/lib/radio";
import { albumCoverApiUrl } from "@/lib/library-routes";
import { toPlayableTrack } from "@/lib/playable-track";
import { toTrackRowData } from "@/lib/track-row-data";
import { shuffleArray } from "@/lib/utils";
import { dedupeTrackRows } from "@/pages/home-page-model";

function toPlayerTrack(item: HomeRecommendedTrack): Track {
  return toPlayableTrack(item, {
    cover:
      item.artist && item.album
        ? albumCoverApiUrl(
            {
              albumId: item.album_id || undefined,
              albumEntityUid: item.album_entity_uid || undefined,
              artistEntityUid: item.artist_entity_uid || undefined,
              albumSlug: item.album_slug || undefined,
              artistName: item.artist,
              albumName: item.album,
            },
            { size: 512 },
          ) || undefined
        : undefined,
  });
}

function homePlaylistPath(playlistId: string): string {
  return `/home/playlist/${encodeURIComponent(playlistId)}`;
}

async function loadHomePlaylist(playlistId: string) {
  return api<HomeGeneratedPlaylistDetail>(
    `/api/me/home/playlists/${encodeURIComponent(playlistId)}`,
  );
}

export function HomeSection() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { playAll } = usePlayerActions();
  const { sectionId } = useParams<{ sectionId: HomeSectionId }>();
  // The limit is fixed; the facet-map section is capped at 24 server-side.
  const { data, loading, error, status, refetch } =
    useApi<HomeSectionDetailPayload>(
      sectionId ? `/api/me/home/sections/${sectionId}?limit=42` : null,
      "GET",
      undefined,
      { safetyNetMs: 120_000 },
    );

  const recommendedTracks = useMemo(
    () =>
      data?.id === "recommended-tracks"
        ? dedupeTrackRows(
            data.items.map((item): TrackRowData => toTrackRowData(item)),
          )
        : [],
    [data],
  );

  async function playHomePlaylist(item: HomeGeneratedPlaylistSummary) {
    try {
      const playlist = await loadHomePlaylist(item.id);
      const queue = (playlist.tracks || []).map(toPlayerTrack);
      if (!queue.length) {
        notify.info(t("home.playlists.warming"));
        return;
      }
      playAll(queue, 0, {
        type: "playlist",
        name: playlist.name || item.name,
        id: playlist.id,
      });
    } catch {
      notify.error(t("home.playlists.loadFailed"));
    }
  }

  async function shuffleHomePlaylist(item: HomeGeneratedPlaylistSummary) {
    try {
      const playlist = await loadHomePlaylist(item.id);
      const queue = (playlist.tracks || []).map(toPlayerTrack);
      if (!queue.length) {
        notify.info(t("home.playlists.warming"));
        return;
      }
      playAll(shuffleArray(queue), 0, {
        type: "playlist",
        name: playlist.name || item.name,
        id: playlist.id,
      });
    } catch {
      notify.error(t("home.playlists.loadFailed"));
    }
  }

  async function startHomePlaylistRadio(item: HomeGeneratedPlaylistSummary) {
    try {
      const radio = await fetchHomePlaylistRadio({
        playlistId: item.id,
        playlistName: item.name,
      });
      if (!radio.tracks.length) {
        notify.info(t("actions.playlist.toasts.radioUnavailable"));
        return;
      }
      playAll(radio.tracks, 0, radio.source);
    } catch {
      notify.error(t("actions.playlist.toasts.radioFailed"));
    }
  }

  async function playRadioStation(station: HomeRadioStation) {
    try {
      const artistSeed =
        station.seed_value ??
        station.global_artist_uid ??
        (station.artist_id != null ? String(station.artist_id) : null);
      const albumSeed =
        station.seed_value ??
        station.global_album_uid ??
        (station.album_id != null ? String(station.album_id) : null);
      if (station.type === "artist" && artistSeed && station.artist_name) {
        const radio = await fetchArtistRadio(
          artistSeed,
          station.artist_name,
          50,
        );
        if (!radio.tracks.length) {
          notify.info(t("actions.artist.toasts.radioUnavailable"));
          return;
        }
        playAll(radio.tracks, 0, radio.source);
        return;
      }
      if (station.type === "album" && albumSeed && station.artist_name) {
        const radio = await fetchAlbumRadio({
          albumId: albumSeed,
          artistName: station.artist_name,
          albumName: station.album_name || station.title,
        });
        if (!radio.tracks.length) {
          notify.info(t("actions.album.toasts.radioUnavailable"));
          return;
        }
        playAll(radio.tracks, 0, radio.source);
      }
    } catch {
      notify.error(t("home.radio.toasts.startFailed"));
    }
  }

  if (loading) {
    return <CrateLoader label={t("home.section.loading")} />;
  }

  if (!data && error && status !== 404)
    return (
      <ErrorState
        message={t("search.errors.tryAgain")}
        retryLabel={t("common.retry")}
        onRetry={refetch}
      />
    );

  if (!data) {
    return (
      <ErrorState
        kind="notFound"
        message={t("home.section.notFound")}
        backTo="/"
        backLabel={t("common.back")}
      />
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        back={
          <BackLink label={t("common.back")} onClick={() => navigate(-1)} />
        }
        title={data.id === "facet-map" ? t("home.facetMap.title") : data.title}
        subtitle={
          data.id === "facet-map" ? t("home.facetMap.subtitle") : data.subtitle
        }
      />

      {!data.items.length ? (
        <EmptyState
          variant="panel"
          icon={null}
          title={t("home.section.empty.title")}
          message={
            data.id === "facet-map"
              ? t("home.facetMap.empty")
              : t("home.section.empty.description")
          }
        />
      ) : null}

      {data.id === "recently-played" ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {data.items.map((item) => (
            <RecentEntityRow
              key={[
                item.type,
                openRecentItemPath(item),
                item.played_at ?? "",
              ].join(":")}
              item={item}
              onClick={() => navigate(openRecentItemPath(item))}
            />
          ))}
        </div>
      ) : null}

      {data.id === "custom-mixes" ? (
        <MediaGrid>
          {data.items.map((item) => (
            <CustomMixCard
              key={item.id}
              item={item}
              onOpenMix={(mix) => navigate(homePlaylistPath(mix.id))}
              onPlayMix={playHomePlaylist}
              onShuffleMix={shuffleHomePlaylist}
              onStartRadio={startHomePlaylistRadio}
              layout="grid"
            />
          ))}
        </MediaGrid>
      ) : null}

      {data.id === "suggested-albums" || data.id === "upcoming-albums" ? (
        <MediaGrid>
          {data.items.map((album) => (
            <AlbumCard
              key={`${
                album.global_album_uid ??
                album.album_id ??
                `${album.artist_name}-${album.album_name}`
              }`}
              artist={album.artist_name}
              album={album.album_name}
              albumId={album.album_id}
              albumEntityUid={album.album_entity_uid}
              globalAlbumUid={album.global_album_uid}
              artistEntityUid={album.artist_entity_uid}
              albumSlug={album.album_slug}
              year={album.year}
              cover={album.cover_url ?? undefined}
              isPreRelease={album.is_pre_release}
              releaseDate={album.release_date}
              layout="grid"
            />
          ))}
        </MediaGrid>
      ) : null}

      {data.id === "recommended-tracks" ? (
        <div className="space-y-2">
          {recommendedTracks.map((track) => (
            <TrackRow
              key={
                track.id ??
                track.global_track_uid ??
                track.entity_uid ??
                track.path ??
                [track.artist, track.album, track.title].join(":")
              }
              track={track}
              showArtist
              showAlbum
              showCoverThumb
              queueTracks={recommendedTracks}
            />
          ))}
        </div>
      ) : null}

      {data.id === "radio-stations" ? (
        <MediaGrid>
          {data.items.map((station) => (
            <RadioStationCard
              key={`${station.type}-${
                station.seed_value ??
                station.global_artist_uid ??
                station.global_album_uid ??
                station.artist_id ??
                station.album_id ??
                station.title
              }`}
              station={station}
              onPlay={() => playRadioStation(station)}
              layout="grid"
            />
          ))}
        </MediaGrid>
      ) : null}

      {data.id === "favorite-artists" ? (
        <MediaGrid>
          {data.items.map((artist) => (
            <ArtistCard
              key={
                artist.global_artist_uid ??
                artist.artist_id ??
                artist.artist_name
              }
              name={artist.artist_name}
              artistId={artist.artist_id}
              globalArtistUid={artist.global_artist_uid}
              artistEntityUid={artist.artist_entity_uid}
              artistSlug={artist.artist_slug}
              subtitle={t("common.playCount", { count: artist.play_count })}
              layout="grid"
              fillGrid
            />
          ))}
        </MediaGrid>
      ) : null}

      {data.id === "facet-map" ? (
        <MediaGrid>
          {data.items.map((tile) => (
            <FacetTile
              key={facetTileKey(tile)}
              tile={tile}
              variant="room"
              kicker={t(facetKindKickerKey(tile.kind))}
            />
          ))}
        </MediaGrid>
      ) : null}

      {data.id === "core-tracks" ? (
        <MediaGrid>
          {data.items.map((item) => (
            <CoreTracksPlaylistCard
              key={item.id}
              item={item}
              onOpenPlaylist={(playlist) =>
                navigate(homePlaylistPath(playlist.id))
              }
              onPlayPlaylist={playHomePlaylist}
              onShufflePlaylist={shuffleHomePlaylist}
              onStartRadio={startHomePlaylistRadio}
              layout="grid"
            />
          ))}
        </MediaGrid>
      ) : null}
    </div>
  );
}
