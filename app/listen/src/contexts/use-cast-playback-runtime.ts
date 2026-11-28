import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";

import {
  isCastSessionActive,
  subscribeCastPlaybackState,
} from "@/lib/cast-sender";

interface UseCastPlaybackRuntimeOptions {
  queueRef?: { readonly current: unknown[] };
  onQueueEnded?: () => boolean;
  onDisconnect?: () => void;
  onResume?: () => void;
  onPause?: () => void;
  commitCurrentIndex: (index: number) => void;
  commitCurrentTime: (time: number) => void;
  commitDuration: (duration: number) => void;
  commitIsBuffering: (isBuffering: boolean) => void;
  commitIsPlaying: (isPlaying: boolean) => void;
  setVolumeState: Dispatch<SetStateAction<number>>;
}

// The default receiver plays a window of the queue (CQ), so its own index is
// not Crate's: find the reported track in the queue, nearest to the index the
// native side resolved when a track appears twice.
export function castQueueIndex(
  queue: readonly unknown[] | undefined,
  state: { currentIndex?: number; queueTrackId?: string },
): number | undefined {
  if (!state.queueTrackId || !queue) return state.currentIndex;
  const hint = state.currentIndex ?? -1;
  if (
    hint >= 0 &&
    (queue[hint] as { id?: unknown } | undefined)?.id === state.queueTrackId
  ) {
    return hint;
  }
  let best: number | undefined;
  queue.forEach((track, index) => {
    if ((track as { id?: unknown } | undefined)?.id !== state.queueTrackId)
      return;
    if (best === undefined || Math.abs(index - hint) < Math.abs(best - hint))
      best = index;
  });
  return best;
}

export function useCastPlaybackRuntime({
  queueRef,
  onQueueEnded,
  onDisconnect,
  onResume,
  onPause,
  commitCurrentIndex,
  commitCurrentTime,
  commitDuration,
  commitIsBuffering,
  commitIsPlaying,
  setVolumeState,
}: UseCastPlaybackRuntimeOptions): boolean {
  const callbacks = useRef({
    queueRef,
    onQueueEnded,
    onDisconnect,
    onResume,
    onPause,
  });
  useLayoutEffect(() => {
    callbacks.current = {
      queueRef,
      onQueueEnded,
      onDisconnect,
      onResume,
      onPause,
    };
  }, [queueRef, onQueueEnded, onDisconnect, onResume, onPause]);
  const wasActive = useRef(false);
  const wasPlaying = useRef(false);
  const [active, setActive] = useState(isCastSessionActive);
  useEffect(
    () =>
      subscribeCastPlaybackState((state) => {
        setActive(state.active);
        if (!state.active) {
          if (wasActive.current) callbacks.current.onDisconnect?.();
          wasActive.current = false;
          wasPlaying.current = false;
          return;
        }
        wasActive.current = true;
        const currentIndex = castQueueIndex(
          callbacks.current.queueRef?.current,
          state,
        );
        const ended =
          wasPlaying.current &&
          state.playerState !== "PAUSED" &&
          !state.isPlaying &&
          !state.isBuffering &&
          (state.mediaFinished ??
            (state.duration > 0 && state.currentTime >= state.duration - 2)) &&
          currentIndex ===
            (callbacks.current.queueRef?.current.length ?? 0) - 1;
        if (state.playerState === "PAUSED") callbacks.current.onPause?.();
        if (!wasPlaying.current && state.isPlaying)
          callbacks.current.onResume?.();
        if (state.isPlaying || state.playerState === "PAUSED" || ended)
          wasPlaying.current = state.isPlaying;
        if (currentIndex !== undefined) {
          commitCurrentIndex(currentIndex);
        }
        commitCurrentTime(state.currentTime);
        if (state.duration > 0) commitDuration(state.duration);
        commitIsBuffering(state.isBuffering);
        commitIsPlaying(state.isPlaying);
        if (ended && callbacks.current.onQueueEnded?.())
          commitIsBuffering(true);
        if (state.volume !== undefined) setVolumeState(state.volume);
      }),
    [
      commitCurrentIndex,
      commitCurrentTime,
      commitDuration,
      commitIsBuffering,
      commitIsPlaying,
      setVolumeState,
    ],
  );
  return active;
}
