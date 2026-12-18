import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import {
  CrateAlbumListView,
  CrateAlbumListItem,
  CrateAlbumPreviewRowView,
} from "../components/crates/CrateAlbumListView";
import { MediaCover } from "@crate/ui/domain/media/MediaCover";
import {
  lazy,
  memo,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useState,
} from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import {
  ArrowDownToLine,
  ArrowDownToLineBold,
  CrateBox,
  CRATE_ICON_SIZE,
  Disc3,
  Loader2,
  Pencil,
  Play,
  Radio,
  Shuffle,
  Trash2,
  Users,
} from "@crate/ui/icons";
import type {
  ContextMenuHeader,
  ItemActionMenuEntry,
} from "@crate/ui/domain/actions";
import {
  HERO_PRIMARY_ACTION_CLASS,
  HERO_SECONDARY_ACTION_ACTIVE_CLASS,
  HERO_SECONDARY_ACTION_CLASS,
  type HeroSecondaryAction,
} from "@crate/ui/domain/hero";
import { ErrorState } from "@crate/ui/domain/states";
import { FollowHeartButton } from "@crate/ui/primitives/FollowHeartButton";
import { Button } from "@crate/ui/shadcn/button";
import { useTranslation } from "react-i18next";
import { notify } from "@crate/ui/lib/notify";

import { buildCrateMenuItems } from "@/components/actions/crate-actions";
import { action } from "@/components/actions/shared";
import { CrateImage } from "@/components/artwork/CrateImage";
import { useTransparentHeader } from "@/components/layout/transparent-header";
import { AlbumCard } from "@/components/cards/AlbumCard";
import {
  authenticatedCrateCoverUrl,
  type CrateCoverUrl,
} from "@/components/crates/CrateCoverFlow";
import { useCrateDownload } from "@/components/crates/crate-download";
import {
  buildCrateSharePayload,
  crateOwnerName,
  cratePagePath,
  crateRef,
  isShareableCrate,
  orderCrateAlbums,
  type NumberedCrateAlbum,
} from "@/components/crates/crate-model";
import {
  CrateHero,
  crateShareAction,
} from "@/components/crates/CratePageHeader";
import { ListenHeroActionBar } from "@/components/hero/ListenHeroActionBar";
import { useCrateFollow } from "@/components/crates/use-crate-follow";
import { CrateLoader } from "@/components/ui/CrateLoader";
import { useAuth } from "@/contexts/AuthContext";
import { useOffline } from "@/contexts/OfflineContext";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import { canCopy, canEdit, canFollow } from "@/lib/collaboration-access";
import { cacheSet } from "@/lib/cache";
import { usePlayerActions, type Track } from "@/contexts/PlayerContext";
import { loginPathWithReturnTo } from "@/lib/auth-route-policy";
import { albumCoverApiUrl, albumPagePath } from "@/lib/library-routes";
import { publicCrateAlbumCoverUrl } from "@/lib/share-url";
import { openShareSheet } from "@/lib/social-share";
import { cn, shuffleArray } from "@/lib/utils";
import { toPlayableTrack } from "@/lib/playable-track";
import { startShapedRadio } from "@/lib/radio";
import { getOfflineActionLabelKey, isOfflineBusy } from "@/lib/offline";
import type {
  CrateAlbum,
  CrateDetail,
  CratePlaybackTrack,
} from "@/pages/crates-types";
import { userFacingErrorMessage } from "@/lib/user-facing-error";

const CrateEditor = lazy(() =>
  import("@/components/CrateEditor").then((module) => ({
    default: module.CrateEditor,
  })),
);

const CrateMembersModal = lazy(() =>
  import("@/components/crates/CrateMembersModal").then((module) => ({
    default: module.CrateMembersModal,
  })),
);

export function Crate() {
  useTransparentHeader();
  const { t } = useTranslation();
  const { user, loading } = useAuth();

  if (loading && !user) {
    return <CrateLoader label={t("crate.page.loading")} />;
  }

  return user ? <AuthenticatedCrate /> : <AnonymousCrate />;
}

function crateDetailUrl(ref: string) {
  return `/api/crates/${encodeURIComponent(ref)}`;
}

function useCrateDetail() {
  const { crateRef: requestedRef } = useParams<{ crateRef: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const detail = useApi<CrateDetail>(
    requestedRef ? crateDetailUrl(requestedRef) : null,
    "GET",
    undefined,
    { reportCachedErrors: true },
  );
  const data = detail.status === 404 ? null : detail.data;
  const canonicalRef = data ? crateRef(data) : null;

  useEffect(() => {
    if (!data || !canonicalRef || canonicalRef === requestedRef) return;
    cacheSet(crateDetailUrl(canonicalRef), data);
    navigate(`${cratePagePath(data)}${location.search}${location.hash}`, {
      replace: true,
    });
  }, [
    canonicalRef,
    data,
    location.hash,
    location.search,
    navigate,
    requestedRef,
  ]);

  const albums = useMemo(
    () =>
      data
        ? orderCrateAlbums(data.albums, data.is_ordered, data.sort_direction)
        : [],
    [data],
  );
  return { ...detail, data, albums };
}

function shareCrate(crate: CrateDetail, albums: NumberedCrateAlbum[]) {
  if (!isShareableCrate(crate)) return;
  openShareSheet(buildCrateSharePayload(crate, albums));
}

function AnonymousCrate() {
  const { t } = useTranslation();
  const location = useLocation();
  const { data, loading, error, status, refetch, albums } = useCrateDetail();
  const crateId = data?.id ?? null;
  const coverUrl = useCallback<CrateCoverUrl>(
    (album, size) =>
      crateId && album.has_cover
        ? publicCrateAlbumCoverUrl(crateId, album.global_album_uid, size)
        : null,
    [crateId],
  );

  if (loading && !data) {
    return <CrateLoader label={t("crate.page.loading")} />;
  }
  if (!data) {
    if (error && status !== 404) return <CrateReadError onRetry={refetch} />;
    return (
      <CrateUnavailable
        showBackLink={false}
        loginPath={loginPathWithReturnTo(location.pathname)}
      />
    );
  }

  const loginPath = loginPathWithReturnTo(cratePagePath(data));

  return (
    <div data-testid="crate-shell" className="-mx-4 -mt-6 pb-12 sm:-mx-6">
      {error ? <CrateReadError cached onRetry={refetch} /> : null}
      <CrateHero
        crate={data}
        albums={albums}
        coverUrl={coverUrl}
        followerCount={data.follower_count ?? 0}
        contentClassName="pt-6"
        actions={
          <>
            <ListenHeroActionBar
              primaryLabel={t("crate.page.primaryActions")}
              secondaryLabel={t("crate.page.secondaryActions")}
              primaryExtra={
                <Link
                  to={loginPath}
                  className={cn(HERO_PRIMARY_ACTION_CLASS, "col-span-2")}
                >
                  <Play size={CRATE_ICON_SIZE.md} fill="currentColor" />
                  <span>{t("crate.page.signInToListen")}</span>
                </Link>
              }
              secondaryLayout="fill"
              secondaryActions={[
                crateShareAction(data, () => shareCrate(data, albums), t),
              ]}
            />
            <p className="mx-auto mt-3 w-full max-w-content text-sm text-text-muted">
              {t("crate.page.signInHint")}
            </p>
          </>
        }
      />
      <CrateAlbumList albums={albums} coverUrl={coverUrl} linkAlbums={false} />
    </div>
  );
}

function AuthenticatedCrate() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { data, loading, error, status, refetch, albums } = useCrateDetail();
  const crateId = data?.id ?? null;
  const {
    supported: offlineSupported,
    getCrateState,
    toggleCrateOffline,
  } = useOffline();
  const {
    data: playbackData,
    loading: playbackLoading,
    error: playbackError,
    refetch: refetchPlayback,
  } = useApi<CratePlaybackTrack[]>(
    crateId ? `/api/crates/${encodeURIComponent(crateId)}/playback` : null,
    "GET",
    undefined,
    { reportCachedErrors: true },
  );
  const { playAll, setRepeatMode } = usePlayerActions();
  const [editing, setEditing] = useState(false);
  const [membersOpen, setMembersOpen] = useState(false);
  const downloadCrate = useCrateDownload();
  const canEditCrate = canEdit(data);
  const canManageMembers = canEditCrate;
  const canFollowCrate = canFollow(data);
  const offlineState = data ? getCrateState(data.id) : "idle";
  const crateFollow = useCrateFollow({
    crateId: data?.id ?? null,
    initialFollowed: data?.is_followed ?? false,
    initialFollowerCount: data?.follower_count ?? 0,
    enabled: canFollowCrate,
  });
  const playerTracks = useMemo<Track[]>(
    () =>
      (playbackData ?? []).map((track) =>
        toPlayableTrack(
          {
            ...track,
            id: track.local_track_id ?? track.global_track_uid,
            globalTrackUid: track.global_track_uid,
            globalAlbumUid: track.global_album_uid,
            globalArtistUid: track.global_artist_uid,
            entity_uid: track.local_track_entity_uid,
            title: track.title,
            artist: track.artist,
            album: track.album,
            duration: track.duration,
            libraryTrackId: track.local_track_id,
          },
          {
            cover: albumCoverApiUrl(
              {
                globalAlbumUid: track.global_album_uid,
                albumName: track.album,
                artistName: track.artist,
              },
              { size: 512 },
            ),
          },
        ),
      ),
    [playbackData],
  );
  const canPlay = !playbackLoading && playerTracks.length > 0;
  const playableAlbumUids = useMemo(
    () =>
      new Set(
        playerTracks.flatMap((track) =>
          track.globalAlbumUid ? [track.globalAlbumUid] : [],
        ),
      ),
    [playerTracks],
  );
  const removeAlbum = useCallback(
    async (album: CrateAlbum) => {
      if (!crateId) return;
      try {
        await api(
          `/api/crates/${crateId}/albums/${encodeURIComponent(
            album.global_album_uid,
          )}`,
          "DELETE",
        );
        refetch();
      } catch {
        notify.error(t("library.crates.albumRemoveFailed"));
      }
    },
    [crateId, refetch, t],
  );

  function playCrateAlbum(album: NumberedCrateAlbum) {
    const tracks = playerTracks.filter(
      (track) => track.globalAlbumUid === album.global_album_uid,
    );
    if (tracks.length === 0) return;
    playAll(tracks, 0, {
      type: "album",
      name: `${album.artist_name} - ${album.name}`,
      href: albumPagePath({
        globalAlbumUid: album.global_album_uid,
        albumName: album.name,
        artistName: album.artist_name,
      }),
    });
  }

  function startCratePlayback(tracks: Track[]) {
    if (!data || tracks.length === 0) return;
    setRepeatMode(data.loop_enabled ? "all" : "off");
    playAll(tracks, 0, {
      type: "crate",
      name: data.name,
      id: data.id,
      href: cratePagePath(data),
    });
  }

  async function copyCrate() {
    if (!data) return;
    try {
      const copy = await api<{ id: string }>(
        `/api/crates/${encodeURIComponent(data.id)}/copy`,
        "POST",
      );
      notify.success(t("collaboration.copiedCrate", { name: data.name }));
      navigate(cratePagePath({ id: copy.id }));
    } catch {
      notify.error(t("collaboration.copyFailed"));
    }
  }

  async function startCrateRadio() {
    if (!data) return;
    try {
      const radio = await startShapedRadio("seeded", "crate", data.id);
      if (!radio?.tracks.length) {
        notify.info(t("actions.crate.toasts.radioUnavailable"));
        return;
      }
      playAll(radio.tracks, 0, radio.source);
    } catch {
      notify.error(t("actions.crate.toasts.radioFailed"));
    }
  }

  async function toggleOffline() {
    if (!data) return;
    try {
      const result = await toggleCrateOffline({
        crateId: data.id,
        title: data.name,
      });
      notify.success(
        result === "removed"
          ? t("actions.offline.toasts.removed")
          : t("actions.crate.toasts.offlineReady"),
      );
    } catch (error) {
      notify.error(
        userFacingErrorMessage(error, t, "actions.offline.toasts.updateFailed"),
      );
    }
  }

  if (loading && !data) {
    return <CrateLoader label={t("crate.page.loading")} />;
  }

  if (!data) {
    if (error && status !== 404) return <CrateReadError onRetry={refetch} />;
    return <CrateUnavailable showBackLink />;
  }

  const hasAlbums = albums.length > 0;

  return (
    <div
      data-testid="crate-shell"
      className="-mx-4 -mt-4 pb-12 sm:-mx-6 sm:-mt-6"
    >
      {error ? <CrateReadError cached onRetry={refetch} /> : null}
      <CrateHero
        crate={data}
        albums={albums}
        coverUrl={authenticatedCrateCoverUrl}
        followerCount={crateFollow.followerCount}
        onPlayAlbum={playCrateAlbum}
        playableAlbumUids={playableAlbumUids}
        contentClassName="pt-[var(--listen-mobile-page-top)] sm:pt-20"
        actions={
          <CratePageActions
            crate={data}
            albums={albums}
            canPlay={canPlay}
            canEdit={canEditCrate}
            canManageMembers={canManageMembers}
            canFollow={canFollowCrate}
            offlineSupported={offlineSupported && hasAlbums}
            offlineBusy={isOfflineBusy(offlineState)}
            offlineLabel={t(getOfflineActionLabelKey(offlineState))}
            offlineActive={offlineState === "ready"}
            followed={crateFollow.followed}
            followPending={crateFollow.pending}
            onPlay={() => startCratePlayback(playerTracks)}
            onShuffle={() => startCratePlayback(shuffleArray(playerTracks))}
            onRadio={() => void startCrateRadio()}
            onOffline={() => void toggleOffline()}
            onEdit={() => setEditing(true)}
            onMembers={() => setMembersOpen(true)}
            onFollow={() => void crateFollow.toggle()}
            onCopy={canCopy(data) ? () => void copyCrate() : undefined}
            onShare={() => shareCrate(data, albums)}
            onDownload={hasAlbums ? () => void downloadCrate(data) : undefined}
          />
        }
      />

      {playbackError ? (
        <ErrorState
          message={t("crate.page.playbackLoadFailed")}
          retryLabel={t("common.retry")}
          onRetry={refetchPlayback}
          className="mx-4 mt-6 sm:mx-6"
        />
      ) : null}

      {editing && canEditCrate ? (
        <Suspense fallback={null}>
          <CrateEditor
            crateId={data.id}
            onBack={() => {
              setEditing(false);
              refetch();
            }}
            onDeleted={() =>
              navigate("/collection?tab=crates", { replace: true })
            }
          />
        </Suspense>
      ) : null}

      {membersOpen && canManageMembers ? (
        <Suspense fallback={null}>
          <CrateMembersModal
            crate={data}
            open
            onClose={() => setMembersOpen(false)}
            onCrateChange={refetch}
            onLeft={() => {
              setMembersOpen(false);
              navigate("/collection?tab=crates", { replace: true });
            }}
          />
        </Suspense>
      ) : null}

      <CrateAlbumList
        albums={albums}
        coverUrl={authenticatedCrateCoverUrl}
        linkAlbums
        onRemoveAlbum={canEditCrate ? removeAlbum : undefined}
      />
    </div>
  );
}

function CrateReadError({
  cached = false,
  onRetry,
}: {
  cached?: boolean;
  onRetry: () => void;
}) {
  const { t } = useTranslation();
  return (
    <ErrorState
      message={t(cached ? "crate.page.refreshFailed" : "crate.page.loadFailed")}
      retryLabel={t("common.retry")}
      onRetry={onRetry}
      className="px-4 py-4 sm:px-6"
    />
  );
}

function CrateUnavailable({
  showBackLink,
  loginPath,
}: {
  showBackLink: boolean;
  loginPath?: string;
}) {
  const { t } = useTranslation();
  return (
    <ErrorState
      kind="unavailable"
      icon={CrateBox}
      title={t("crate.page.notFound")}
      backTo={showBackLink ? "/collection?tab=crates" : undefined}
      backLabel={t("crate.page.backToCollection")}
      action={
        loginPath ? (
          <Button asChild size="sm" variant="outline">
            <Link to={loginPath}>{t("auth.login")}</Link>
          </Button>
        ) : undefined
      }
      className="py-16"
    />
  );
}

const CrateAlbumRow = memo(function CrateAlbumRow({
  album,
  coverUrl,
  onRemoveAlbum,
}: {
  album: NumberedCrateAlbum;
  coverUrl: CrateCoverUrl;
  onRemoveAlbum?: (album: CrateAlbum) => void;
}) {
  const { t } = useTranslation();
  const extraActions = useMemo<ItemActionMenuEntry[] | undefined>(
    () =>
      onRemoveAlbum
        ? [
            action({
              key: "crate-remove-album",
              label: t("crate.page.removeFromCrate"),
              icon: Trash2,
              danger: true,
              onSelect: () => onRemoveAlbum(album),
            }),
          ]
        : undefined,
    [album, onRemoveAlbum, t],
  );

  return (
    <AlbumCard
      variant="row"
      rank={album.displayNumber}
      artist={album.artist_name}
      album={album.name}
      globalAlbumUid={album.global_album_uid}
      year={album.year ?? undefined}
      cover={coverUrl(album, 192) ?? undefined}
      extraActions={extraActions}
    />
  );
});

function CrateAlbumPreviewRow({
  album,
  coverUrl,
}: {
  album: NumberedCrateAlbum;
  coverUrl: CrateCoverUrl;
}) {
  const albumCover = coverUrl(album, 192);
  return (
    <CrateAlbumPreviewRowView
      title={album.name}
      artist={album.artist_name}
      rank={album.displayNumber}
      year={album.year}
      artwork={
        <MediaCover
          src={albumCover}
          alt=""
          size={48}
          fallbackIcon={Disc3}
          renderImage={(image) => (
            <CrateImage
              src={image.src}
              alt=""
              loading="lazy"
              className={image.className}
            />
          )}
        />
      }
    />
  );
}

function CrateAlbumList({
  albums,
  coverUrl,
  linkAlbums,
  onRemoveAlbum,
}: {
  albums: NumberedCrateAlbum[];
  coverUrl: CrateCoverUrl;
  linkAlbums: boolean;
  onRemoveAlbum?: (album: CrateAlbum) => void;
}) {
  return (
    <CrateAlbumListView count={albums.length}>
      {albums.map((album) => (
        <CrateAlbumListItem key={album.global_album_uid}>
          {linkAlbums ? (
            <CrateAlbumRow
              album={album}
              coverUrl={coverUrl}
              onRemoveAlbum={onRemoveAlbum}
            />
          ) : (
            <CrateAlbumPreviewRow album={album} coverUrl={coverUrl} />
          )}
        </CrateAlbumListItem>
      ))}
    </CrateAlbumListView>
  );
}

function CratePageActions({
  crate,
  albums,
  canPlay,
  canEdit,
  canManageMembers,
  canFollow,
  offlineSupported,
  offlineBusy,
  offlineLabel,
  offlineActive,
  followed,
  followPending,
  onPlay,
  onShuffle,
  onRadio,
  onOffline,
  onEdit,
  onMembers,
  onFollow,
  onCopy,
  onShare,
  onDownload,
}: {
  crate: CrateDetail;
  albums: NumberedCrateAlbum[];
  canPlay: boolean;
  canEdit: boolean;
  canManageMembers: boolean;
  canFollow: boolean;
  offlineSupported: boolean;
  offlineBusy: boolean;
  offlineLabel: string;
  offlineActive: boolean;
  followed: boolean;
  followPending: boolean;
  onPlay: () => void;
  onShuffle: () => void;
  onRadio: () => void;
  onOffline: () => void;
  onEdit: () => void;
  onMembers: () => void;
  onFollow: () => void;
  onCopy?: () => void;
  onShare: () => void;
  onDownload?: () => void;
}) {
  const { t } = useTranslation();
  const entries = buildCrateMenuItems(
    {
      crate,
      onPlay: canPlay ? onPlay : undefined,
      onShuffle: canPlay ? onShuffle : undefined,
      onEdit: canEdit ? onEdit : undefined,
      onManageMembers: canManageMembers ? onMembers : undefined,
      onStartRadio: canPlay ? onRadio : undefined,
      onMakeAvailableOffline: offlineSupported ? onOffline : undefined,
      onDownload,
      onShare,
      onToggleFollow: canFollow ? onFollow : undefined,
      onCopy,
      followed,
      followPending,
      offlineActionLabel: offlineLabel,
      offlineActionDisabled: offlineBusy,
      offlineActionActive: offlineActive,
    },
    t,
  );
  const coverAlbum = albums[0];
  const menuHeader: ContextMenuHeader = {
    type: "media",
    title: crate.name,
    subtitle: crateOwnerName(crate) ?? undefined,
    detail: t("common.albumCountLabel", { count: albums.length }),
    imageUrl: coverAlbum
      ? (authenticatedCrateCoverUrl(coverAlbum, 192) ?? undefined)
      : undefined,
    imageAlt: crate.name,
    imageShape: "square",
    fallbackIcon: CrateBox,
  };
  const followLabel = followed ? t("common.following") : t("common.follow");
  const secondaryActions: HeroSecondaryAction[] = [];
  if (canPlay) {
    secondaryActions.push({
      key: "radio",
      label: t("crate.page.radio"),
      icon: <Radio size={CRATE_ICON_SIZE.lg} />,
      ariaLabel: t("actions.crate.radio"),
      title: t("actions.crate.radio"),
      onClick: onRadio,
    });
  }
  if (offlineSupported) {
    secondaryActions.push({
      key: "offline",
      label: t("common.offline"),
      icon: offlineBusy ? (
        <Loader2 size={CRATE_ICON_SIZE.lg} className="animate-spin" />
      ) : offlineActive ? (
        <ArrowDownToLineBold size={CRATE_ICON_SIZE.lg} />
      ) : (
        <ArrowDownToLine size={CRATE_ICON_SIZE.lg} />
      ),
      ariaLabel: offlineLabel,
      title: offlineLabel,
      disabled: offlineBusy,
      onClick: onOffline,
      className: cn(
        offlineActive && "text-text-accent drop-shadow-accent-action",
      ),
    });
  }
  if (canManageMembers) {
    secondaryActions.push({
      key: "members",
      label: t("crate.page.members"),
      icon: <Users size={CRATE_ICON_SIZE.lg} />,
      ariaLabel: t("library.crates.collaborators"),
      title: t("library.crates.collaborators"),
      onClick: onMembers,
    });
  }
  if (canEdit) {
    secondaryActions.push({
      key: "edit",
      label: t("common.edit"),
      icon: <Pencil size={CRATE_ICON_SIZE.lg} />,
      ariaLabel: t("crate.page.edit"),
      title: t("crate.page.edit"),
      onClick: onEdit,
    });
  }
  secondaryActions.push(crateShareAction(crate, onShare, t));

  return (
    <ListenHeroActionBar
      primaryLabel={t("crate.page.primaryActions")}
      secondaryLabel={t("crate.page.secondaryActions")}
      primaryActions={[
        {
          key: "play",
          label: t("actions.crate.play"),
          icon: <Play size={CRATE_ICON_SIZE.md} fill="currentColor" />,
          onClick: onPlay,
          disabled: !canPlay,
          ariaLabel: t("actions.crate.play"),
        },
        {
          key: "shuffle",
          label: t("player.shuffle"),
          icon: <Shuffle size={CRATE_ICON_SIZE.md} />,
          tone: "neutral",
          onClick: onShuffle,
          disabled: !canPlay,
          ariaLabel: t("player.shuffle"),
        },
      ]}
      secondaryLayout="fill"
      secondaryLeading={
        canFollow ? (
          <FollowHeartButton
            className={cn(
              HERO_SECONDARY_ACTION_CLASS,
              followed && HERO_SECONDARY_ACTION_ACTIVE_CLASS,
            )}
            following={followed}
            iconSize={CRATE_ICON_SIZE.lg}
            aria-label={followLabel}
            title={followLabel}
            disabled={followPending}
            onClick={onFollow}
          >
            <MonoLabel as="span" className="text-inherit">
              {followLabel}
            </MonoLabel>
          </FollowHeartButton>
        ) : null
      }
      secondaryActions={secondaryActions}
      menu={
        entries.length > 0
          ? { actions: entries, header: menuHeader }
          : undefined
      }
    />
  );
}
