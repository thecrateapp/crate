import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { useTranslation } from "react-i18next";
import { notify } from "@crate/ui/lib/notify";

import type { AuthUser } from "@/contexts/auth-context";
import type { LocalOfflineIdentity } from "@/lib/offline-identity";
import type {
  OfflineAlbumInput,
  OfflineContextValue,
  OfflineCrateInput,
  OfflinePlaylistInput,
  OfflineTrackInput,
} from "@/contexts/offline-context";
import { getCurrentServer } from "@/lib/server-store";
import { isOfflineNativeRuntime } from "@/lib/offline-runtime";
import {
  type OfflineItemKind,
  type OfflineItemRecord,
  type OfflineItemState,
  type OfflineSnapshot,
  type OfflineSummary,
  buildAssetUsage,
  clearOfflineAssets,
  deleteCachedTrackAsset,
  deriveOfflineProfileKey,
  getOfflineItemKey,
  getOfflineTrackAssetKey,
  getOfflineTrackManifestPaths,
  hydrateOfflineProfileState,
  isOfflineSupported,
  saveOfflineSnapshot,
  setActiveOfflineProfileKey,
  summarizeOfflineSnapshot,
  syncOfflineProfileToServiceWorker,
} from "@/lib/offline";
import {
  createCoalescedOfflineWriter,
  type CoalescedOfflineWriter,
} from "@/lib/offline-scheduler";
import { useOfflineManifestSync } from "@/contexts/use-offline-manifest-sync";
import { useOfflineSynchronization } from "@/contexts/use-offline-synchronization";

import { pruneOfflineArtwork } from "@/lib/offline-artwork";
import { requestPersistentOfflineStorage } from "@/lib/offline-storage-persistence";

const EMPTY_SNAPSHOT: OfflineSnapshot = { items: {} };
const EMPTY_SUMMARY: OfflineSummary = {
  itemCount: 0,
  readyItemCount: 0,
  errorItemCount: 0,
  trackCount: 0,
  readyTrackCount: 0,
  totalBytes: 0,
};

function aggregateTrackState(
  items: OfflineItemRecord[],
  ref?: string | OfflineTrackInput | null,
): OfflineItemState {
  const assetKey = getOfflineTrackAssetKey(ref);
  const trackId =
    typeof ref === "object" && ref
      ? ref.libraryTrackId ?? ref.trackId ?? null
      : null;
  if (!assetKey && trackId == null) return "idle";
  const matches = items.filter((item) =>
    item.tracks.some(
      (track) =>
        (assetKey && getOfflineTrackAssetKey(track) === assetKey) ||
        (trackId != null && track.track_id === trackId),
    ),
  );
  if (!matches.length) return "idle";
  if (
    matches.some(
      (item) =>
        (assetKey && item.readyAssetKeys?.includes(assetKey)) ||
        item.state === "ready",
    )
  )
    return "ready";
  if (matches.some((item) => item.state === "downloading"))
    return "downloading";
  if (matches.some((item) => item.state === "syncing")) return "syncing";
  if (matches.some((item) => item.state === "queued")) return "queued";
  if (matches.some((item) => item.state === "error")) return "error";
  return "idle";
}

function findTrackOfflineItem(
  items: Record<string, OfflineItemRecord>,
  ref?: string | OfflineTrackInput | null,
): OfflineItemRecord | null {
  const assetKey = getOfflineTrackAssetKey(ref);
  const trackId =
    typeof ref === "object" && ref
      ? ref.libraryTrackId ?? ref.trackId ?? null
      : null;
  if (!assetKey && trackId == null) return null;
  return (
    Object.values(items).find(
      (item) =>
        item.kind === "track" &&
        ((assetKey && item.entityId === assetKey) ||
          item.tracks.some(
            (track) =>
              (assetKey && getOfflineTrackAssetKey(track) === assetKey) ||
              (trackId != null && track.track_id === trackId),
          )),
    ) || null
  );
}

export function useOfflineRuntime(
  user: AuthUser | null,
  localIdentity: LocalOfflineIdentity | null = null,
): OfflineContextValue {
  const supported = isOfflineSupported();
  const readOnly = Boolean(localIdentity && !user);
  const { t } = useTranslation();
  // Web only: the first download asks the browser to keep offline copies, and
  // warns once if it refuses (Safari may then evict them).
  const requestStoragePersistence = useCallback(() => {
    void requestPersistentOfflineStorage(() =>
      notify.info(t("settings.offline.toasts.storageNotPersistent")),
    );
  }, [t]);
  const [snapshot, setSnapshot] = useState<OfflineSnapshot>(EMPTY_SNAPSHOT);
  const snapshotRef = useRef<OfflineSnapshot>(EMPTY_SNAPSHOT);
  const queue = useMemo(() => Promise.resolve(), []);
  const queueRef = useRef(queue);
  const persistenceRef = useRef<{
    profileKey: string | null;
    writer: CoalescedOfflineWriter<OfflineSnapshot>;
  } | null>(null);
  const transferAbortRef = useRef<AbortController | null>(null);

  const profileKey = useMemo(() => {
    if (!supported) return null;
    if (localIdentity?.profileKey) return localIdentity.profileKey;
    if (!user?.id) return null;
    const origin = isOfflineNativeRuntime
      ? getCurrentServer()?.url || window.location.origin
      : window.location.origin;
    return deriveOfflineProfileKey(user.id, origin);
  }, [localIdentity?.profileKey, supported, user?.id]);
  const activeProfileRef = useRef(profileKey);
  useLayoutEffect(() => {
    activeProfileRef.current = profileKey;
    queueRef.current = Promise.resolve();
  }, [profileKey]);

  const commitSnapshot = useCallback(
    (next: OfflineSnapshot, flush = false): void | Promise<void> => {
      if (activeProfileRef.current !== profileKey) return;
      snapshotRef.current = next;
      setSnapshot(next);
      if (persistenceRef.current?.profileKey !== profileKey) {
        persistenceRef.current?.writer.dispose();
        persistenceRef.current = {
          profileKey,
          writer: createCoalescedOfflineWriter((snapshotToPersist) =>
            saveOfflineSnapshot(profileKey, snapshotToPersist),
          ),
        };
      }
      persistenceRef.current.writer.schedule(next);
      // Callers that pass flush=true (profile teardown, clearing all
      // offline content) can await the returned promise to know the write
      // actually landed on disk, instead of it being fire-and-forget.
      if (flush) return persistenceRef.current.writer.flush();
    },
    [profileKey],
  );

  // Profile teardown must abort whichever transfer is active at cleanup time;
  // a transfer may start after this effect is mounted, so reading the ref in
  // cleanup is intentional rather than a stale-closure bug.
  // react-doctor-disable-next-line exhaustive-deps
  useEffect(() => {
    let cancelled = false;
    setActiveOfflineProfileKey(profileKey);
    void syncOfflineProfileToServiceWorker(profileKey);
    void (async () => {
      const next = await hydrateOfflineProfileState(profileKey);
      if (cancelled) return;
      snapshotRef.current = next;
      setSnapshot(next);
    })();
    return () => {
      cancelled = true;
      transferAbortRef.current?.abort();
      persistenceRef.current?.writer.dispose();
      persistenceRef.current = null;
      setActiveOfflineProfileKey(null);
      void syncOfflineProfileToServiceWorker(null);
    };
  }, [profileKey]);

  const enqueue = useCallback(<T>(fn: () => Promise<T>) => {
    const nextRun = queueRef.current.then(fn, fn);
    queueRef.current = nextRun.then(
      () => undefined,
      () => undefined,
    );
    return nextRun;
  }, []);

  const syncManifestIntoItem = useOfflineManifestSync({
    commitSnapshot,
    profileKey,
    snapshotRef,
    supported,
    transferAbortRef,
  });

  const { syncing, syncAll } = useOfflineSynchronization({
    enabled: !readOnly,
    enqueue,
    profileKey,
    snapshot,
    snapshotRef,
    supported,
    syncManifestIntoItem,
    transferAbortRef,
  });

  const assertWritable = useCallback(() => {
    if (readOnly) throw new Error("Offline mode is read-only");
  }, [readOnly]);

  const removeOfflineItem = useCallback(
    async (kind: OfflineItemKind, entityId: string | number) => {
      if (!supported || !profileKey) return;
      const itemKey = getOfflineItemKey(kind, entityId);
      const existing = snapshotRef.current.items[itemKey];
      if (!existing) return;
      const nextSnapshot: OfflineSnapshot = {
        items: { ...snapshotRef.current.items },
      };
      delete nextSnapshot.items[itemKey];
      await commitSnapshot(nextSnapshot, true);
      const usage = buildAssetUsage(nextSnapshot);
      await Promise.all(
        existing.tracks
          .reduce<OfflineTrackInput[]>((tracks, track) => {
            const assetKey = getOfflineTrackAssetKey(track);
            if (assetKey && (usage.get(assetKey) || 0) === 0)
              tracks.push(track);
            return tracks;
          }, [])
          .map((track) => deleteCachedTrackAsset(profileKey, track)),
      );
      await pruneOfflineArtwork(profileKey, Object.values(nextSnapshot.items));
    },
    [commitSnapshot, profileKey, supported],
  );

  const toggleTrackOffline = useCallback(
    (input: OfflineTrackInput) =>
      enqueue(async () => {
        assertWritable();
        const trackRef = {
          entityUid: input.entityUid?.trim() || null,
          storageId: input.storageId?.trim() || null,
          trackId: input.trackId ?? input.libraryTrackId ?? null,
          path: input.path?.trim() || null,
        };
        const assetKey =
          getOfflineTrackAssetKey(trackRef) ??
          (trackRef.trackId != null ? String(trackRef.trackId) : null) ??
          trackRef.path;
        if (!assetKey) {
          throw new Error("Track offline requires track identity");
        }
        const existing = findTrackOfflineItem(
          snapshotRef.current.items,
          trackRef,
        );
        if (existing) {
          await removeOfflineItem("track", existing.entityId);
          return "removed" as const;
        }
        requestStoragePersistence();
        const manifestPaths = getOfflineTrackManifestPaths(trackRef);
        let synced = false;
        let lastError: unknown = null;
        for (const manifestPath of manifestPaths) {
          try {
            await syncManifestIntoItem("track", assetKey, manifestPath);
            synced = true;
            break;
          } catch (error) {
            lastError = error;
          }
        }
        if (!synced) {
          throw lastError instanceof Error
            ? lastError
            : new Error("Failed to fetch offline track manifest");
        }
        return "enabled" as const;
      }),
    [
      assertWritable,
      enqueue,
      removeOfflineItem,
      requestStoragePersistence,
      syncManifestIntoItem,
    ],
  );

  const toggleAlbumOffline = useCallback(
    (input: OfflineAlbumInput) =>
      enqueue(async () => {
        assertWritable();
        const albumId = input.albumId;
        if (albumId == null) {
          throw new Error("Album offline requires album ID");
        }
        if (snapshotRef.current.items[getOfflineItemKey("album", albumId)]) {
          await removeOfflineItem("album", albumId);
          return "removed" as const;
        }
        requestStoragePersistence();
        await syncManifestIntoItem(
          "album",
          albumId,
          `/api/offline/albums/${albumId}/manifest`,
        );
        return "enabled" as const;
      }),
    [
      assertWritable,
      enqueue,
      removeOfflineItem,
      requestStoragePersistence,
      syncManifestIntoItem,
    ],
  );

  const togglePlaylistOffline = useCallback(
    (input: OfflinePlaylistInput) =>
      enqueue(async () => {
        assertWritable();
        const playlistId = input.playlistId;
        if (playlistId == null) {
          throw new Error("Playlist offline requires playlist ID");
        }
        if (input.isSmart) {
          throw new Error("Offline is only available for static playlists");
        }
        if (
          snapshotRef.current.items[getOfflineItemKey("playlist", playlistId)]
        ) {
          await removeOfflineItem("playlist", playlistId);
          return "removed" as const;
        }
        requestStoragePersistence();
        await syncManifestIntoItem(
          "playlist",
          playlistId,
          `/api/offline/playlists/${playlistId}/manifest`,
        );
        return "enabled" as const;
      }),
    [
      assertWritable,
      enqueue,
      removeOfflineItem,
      requestStoragePersistence,
      syncManifestIntoItem,
    ],
  );

  const toggleCrateOffline = useCallback(
    (input: OfflineCrateInput) =>
      enqueue(async () => {
        const crateId = input.crateId?.trim();
        if (!crateId) {
          throw new Error("Crate offline requires Crate ID");
        }
        if (snapshotRef.current.items[getOfflineItemKey("crate", crateId)]) {
          await removeOfflineItem("crate", crateId);
          return "removed" as const;
        }
        requestStoragePersistence();
        await syncManifestIntoItem(
          "crate",
          crateId,
          `/api/offline/crates/${encodeURIComponent(crateId)}/manifest`,
        );
        return "enabled" as const;
      }),
    [
      enqueue,
      removeOfflineItem,
      requestStoragePersistence,
      syncManifestIntoItem,
    ],
  );

  const clearActiveProfile = useCallback(async () => {
    assertWritable();
    if (!profileKey || !supported) return;
    transferAbortRef.current?.abort();
    await enqueue(async () => {
      transferAbortRef.current?.abort();
      await commitSnapshot(EMPTY_SNAPSHOT, true);
      await clearOfflineAssets(profileKey);
    });
  }, [assertWritable, commitSnapshot, enqueue, profileKey, supported]);

  const items = useMemo(() => Object.values(snapshot.items), [snapshot.items]);
  const summary = useMemo(
    () => (supported ? summarizeOfflineSnapshot(snapshot) : EMPTY_SUMMARY),
    [snapshot, supported],
  );

  return useMemo<OfflineContextValue>(
    () => ({
      supported,
      readOnly,
      syncing,
      items,
      summary,
      getTrackState: (ref) => aggregateTrackState(items, ref),
      getAlbumState: (albumId) =>
        snapshot.items[getOfflineItemKey("album", albumId ?? "")]?.state ??
        "idle",
      getPlaylistState: (playlistId) =>
        snapshot.items[getOfflineItemKey("playlist", playlistId ?? "")]
          ?.state ?? "idle",
      getCrateState: (crateId) =>
        snapshot.items[getOfflineItemKey("crate", crateId ?? "")]?.state ??
        "idle",
      getAlbumRecord: (albumId) =>
        snapshot.items[getOfflineItemKey("album", albumId ?? "")] ?? null,
      getPlaylistRecord: (playlistId) =>
        snapshot.items[getOfflineItemKey("playlist", playlistId ?? "")] ?? null,
      getCrateRecord: (crateId) =>
        snapshot.items[getOfflineItemKey("crate", crateId ?? "")] ?? null,
      isTrackOffline: (ref) => aggregateTrackState(items, ref) === "ready",
      isAlbumOffline: (albumId) =>
        snapshot.items[getOfflineItemKey("album", albumId ?? "")]?.state ===
        "ready",
      isPlaylistOffline: (playlistId) =>
        snapshot.items[getOfflineItemKey("playlist", playlistId ?? "")]
          ?.state === "ready",
      isCrateOffline: (crateId) =>
        snapshot.items[getOfflineItemKey("crate", crateId ?? "")]?.state ===
        "ready",
      toggleTrackOffline,
      toggleAlbumOffline,
      togglePlaylistOffline,
      toggleCrateOffline,
      syncAll,
      clearActiveProfile,
    }),
    [
      clearActiveProfile,
      items,
      readOnly,
      snapshot.items,
      summary,
      supported,
      syncAll,
      syncing,
      toggleAlbumOffline,
      togglePlaylistOffline,
      toggleCrateOffline,
      toggleTrackOffline,
    ],
  );
}
