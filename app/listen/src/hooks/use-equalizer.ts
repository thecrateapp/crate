import { useCallback, useEffect, useLayoutEffect, useRef } from "react";

import { usePlayerActions } from "@/contexts/PlayerContext";
import {
  useEqualizerSnapshotState,
  useResolvedEqualizer,
} from "@/hooks/use-equalizer-runtime";
import {
  clearAlbumEqPreset,
  clearTrackEqPreset,
  saveAlbumEqPreset,
  saveTrackEqPreset,
} from "@/hooks/use-effective-eq";
import type { EffectiveEq } from "@/lib/equalizer-types";
import {
  applyEqualizerPreset,
  setCustomEqualizerGains,
  setEqualizerEnabled,
  setEqualizerAdaptive,
  setEqualizerGenreAdaptive,
  setEqualizerSmart,
} from "@/lib/equalizer-prefs";
import { EQ_PRESETS, type EqPresetName } from "@/lib/equalizer";
import {
  nativePlaybackEngine,
  isNativePlayerAvailable,
} from "@/lib/native-playback-engine";
import { setEqualizer as engineSetEqualizer } from "@/lib/gapless-player";
import { nativeCapabilities } from "@/lib/native-playback-runtime";
import { canUseWebAudioEffects } from "@/lib/mobile-audio-mode";

export const NATIVE_EQ_LIVE_INTERVAL_MS = 60;
const NATIVE_EQ_RAMP_MS = 80;

function logNativeEqError(error: unknown) {
  console.error("[native-player] failed to apply equalizer:", error);
}

/**
 * Subscribes a React component to equalizer preferences and keeps the
 * current snapshot in sync. Returns the current snapshot + setters.
 *
 * Audio application is handled by useEqualizerRuntime; this hook is UI-only
 * so mounting/unmounting an EQ panel cannot alter the output chain.
 */
export function useEqualizer() {
  const [snapshot, setSnapshot] = useEqualizerSnapshotState();
  const { currentTrack } = usePlayerActions();
  const {
    effectiveGains,
    effectiveEqState,
    effectiveEq,
    featuresState,
    features,
    genreState,
    trackGenre,
  } = useResolvedEqualizer(snapshot, currentTrack);

  const toggleEnabled = useCallback(
    (enabled: boolean) => {
      setEqualizerEnabled(enabled);
      setSnapshot((prev) => ({ ...prev, enabled }));
    },
    [setSnapshot],
  );

  const applyPreset = useCallback(
    (preset: EqPresetName) => {
      const gains = applyEqualizerPreset(preset);
      setSnapshot((prev) => ({
        ...prev,
        preset,
        gains: [...gains],
        smart: false,
        adaptive: false,
        genreAdaptive: false,
      }));
    },
    [setSnapshot],
  );

  const latestRef = useRef({
    gains: effectiveGains,
    enabled: snapshot.enabled,
  });
  const liveGainsRef = useRef<number[] | null>(null);
  const nativeLiveRef = useRef<{
    lastSentAt: number;
    timer: ReturnType<typeof setTimeout> | null;
    pending: number[] | null;
  }>({ lastSentAt: -Infinity, timer: null, pending: null });

  useLayoutEffect(() => {
    latestRef.current = { gains: effectiveGains, enabled: snapshot.enabled };
  });

  const cancelNativeLive = useCallback(() => {
    const native = nativeLiveRef.current;
    if (native.timer !== null) clearTimeout(native.timer);
    native.timer = null;
    native.pending = null;
  }, []);

  useEffect(() => cancelNativeLive, [cancelNativeLive]);

  const sendLiveGains = useCallback((gains: number[]) => {
    const { enabled } = latestRef.current;
    if (!isNativePlayerAvailable()) {
      engineSetEqualizer(canUseWebAudioEffects && enabled, gains);
      return;
    }
    if (!nativeCapabilities().eq) return;
    const native = nativeLiveRef.current;
    const send = (next: number[]) => {
      native.lastSentAt = Date.now();
      void nativePlaybackEngine
        .setEq(latestRef.current.enabled, next, NATIVE_EQ_RAMP_MS)
        .catch(logNativeEqError);
    };
    const wait = native.lastSentAt + NATIVE_EQ_LIVE_INTERVAL_MS - Date.now();
    if (wait <= 0 && native.timer === null) {
      send(gains);
      return;
    }
    native.pending = gains;
    if (native.timer !== null) return;
    native.timer = setTimeout(
      () => {
        native.timer = null;
        const pending = native.pending;
        native.pending = null;
        if (pending) send(pending);
      },
      Math.max(wait, 0),
    );
  }, []);

  const editedGains = useCallback((bandIndex: number, dB: number) => {
    const next = [...(liveGainsRef.current ?? latestRef.current.gains)];
    next[bandIndex] = dB;
    return next;
  }, []);

  const showCustomGains = useCallback(
    (gains: number[]) => {
      setSnapshot((prev) => ({
        ...prev,
        preset: "custom",
        gains,
        smart: false,
        adaptive: false,
        genreAdaptive: false,
      }));
    },
    [setSnapshot],
  );

  const updateBand = useCallback(
    (bandIndex: number, dB: number) => {
      const next = editedGains(bandIndex, dB);
      liveGainsRef.current = next;
      showCustomGains(next);
      sendLiveGains(next);
    },
    [editedGains, sendLiveGains, showCustomGains],
  );

  const commitBand = useCallback(
    (bandIndex: number, dB: number) => {
      const next = editedGains(bandIndex, dB);
      liveGainsRef.current = null;
      cancelNativeLive();
      showCustomGains(next);
      setCustomEqualizerGains(next);
    },
    [cancelNativeLive, editedGains, showCustomGains],
  );

  const resetToFlat = useCallback(() => {
    applyPreset("flat");
  }, [applyPreset]);

  const toggleAdaptive = useCallback(
    (value: boolean) => {
      setEqualizerAdaptive(value);
      setSnapshot((prev) => ({
        ...prev,
        adaptive: value,
        smart: value ? false : prev.smart,
        // Genre-adaptive loses mutually-exclusive fight with adaptive.
        genreAdaptive: value ? false : prev.genreAdaptive,
      }));
    },
    [setSnapshot],
  );

  const toggleGenreAdaptive = useCallback(
    (value: boolean) => {
      setEqualizerGenreAdaptive(value);
      setSnapshot((prev) => ({
        ...prev,
        genreAdaptive: value,
        smart: value ? false : prev.smart,
        adaptive: value ? false : prev.adaptive,
      }));
    },
    [setSnapshot],
  );

  const toggleSmart = useCallback(
    (value: boolean) => {
      setEqualizerSmart(value);
      setSnapshot((prev) => ({
        ...prev,
        smart: value,
        adaptive: value ? false : prev.adaptive,
        genreAdaptive: value ? false : prev.genreAdaptive,
      }));
    },
    [setSnapshot],
  );

  // After a preset is saved or cleared, Smart follows whatever now applies.
  const followResolvedPreset = useCallback(
    (preset: EffectiveEq | null) => {
      effectiveEqState.refetch?.();
      setEqualizerSmart(true);
      setSnapshot((prev) => ({
        ...prev,
        smart: true,
        adaptive: false,
        genreAdaptive: false,
        gains: preset ? [...preset.gains] : prev.gains,
      }));
    },
    [effectiveEqState, setSnapshot],
  );

  const savePresetFor = useCallback(
    async (save: typeof saveTrackEqPreset) => {
      if (!currentTrack) return null;
      const preset = await save(currentTrack, [...effectiveGains]);
      if (preset) followResolvedPreset(preset);
      else effectiveEqState.refetch?.();
      return preset;
    },
    [currentTrack, effectiveEqState, effectiveGains, followResolvedPreset],
  );

  const clearPresetFor = useCallback(
    async (clear: typeof clearTrackEqPreset) => {
      if (!currentTrack) return null;
      const preset = await clear(currentTrack);
      followResolvedPreset(preset);
      return preset;
    },
    [currentTrack, followResolvedPreset],
  );

  const saveForCurrentTrack = useCallback(
    () => savePresetFor(saveTrackEqPreset),
    [savePresetFor],
  );
  const clearCurrentTrackPreset = useCallback(
    () => clearPresetFor(clearTrackEqPreset),
    [clearPresetFor],
  );
  const saveForCurrentAlbum = useCallback(
    () => savePresetFor(saveAlbumEqPreset),
    [savePresetFor],
  );
  const clearCurrentAlbumPreset = useCallback(
    () => clearPresetFor(clearAlbumEqPreset),
    [clearPresetFor],
  );

  return {
    enabled: snapshot.enabled,
    preset: snapshot.preset,
    gains: effectiveGains,
    smart: snapshot.smart,
    adaptive: snapshot.adaptive,
    genreAdaptive: snapshot.genreAdaptive,
    smartStatus: snapshot.smart ? effectiveEqState.status : "idle",
    effectiveEq,
    // Tagged status of the features fetch so the UI can distinguish
    // "loading", "ready", and "unavailable" (no analysis yet or 404).
    adaptiveStatus: snapshot.adaptive ? featuresState.status : "idle",
    // Raw track features when ready. Null in any other state — the UI
    // uses adaptiveStatus to decide what placeholder to show.
    adaptiveFeatures: features,
    // Genre-adaptive readout — the full track-genre payload (primary
    // slug, top-level, source, resolved preset).
    genreAdaptiveStatus: snapshot.genreAdaptive ? genreState.status : "idle",
    trackGenre,
    presetNames: Object.keys(EQ_PRESETS) as EqPresetName[],
    toggleEnabled,
    toggleSmart,
    toggleAdaptive,
    toggleGenreAdaptive,
    applyPreset,
    updateBand,
    commitBand,
    resetToFlat,
    saveForCurrentTrack,
    clearCurrentTrackPreset,
    saveForCurrentAlbum,
    clearCurrentAlbumPreset,
  };
}
