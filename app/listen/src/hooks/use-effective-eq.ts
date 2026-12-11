import { useMemo } from "react";

import type { Track } from "@/contexts/player-types";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import {
  trackAlbumEqPresetApiPath,
  trackEffectiveEqApiPath,
  trackEqPresetApiPath,
} from "@/lib/library-routes";

import type { EffectiveEq } from "@/lib/equalizer-types";
export type { EffectiveEq } from "@/lib/equalizer-types";

export type EffectiveEqState =
  | { status: "idle"; refetch?: () => void }
  | { status: "loading"; refetch: () => void }
  | { status: "ready"; eq: EffectiveEq; refetch: () => void }
  | { status: "unavailable"; refetch: () => void };

export function useEffectiveEq(
  track: Track | undefined,
  enabled: boolean,
): EffectiveEqState {
  const endpoint = useMemo(() => {
    if (!track || !enabled) return null;
    return trackEffectiveEqApiPath(track) || null;
  }, [enabled, track]);

  const state = useApi<EffectiveEq>(endpoint, "GET", undefined, {
    reactive: true,
    revalidateIfCached: "idle",
  });

  if (!enabled || !track) return { status: "idle" };
  if (!endpoint) return { status: "unavailable", refetch: state.refetch };
  if (state.data)
    return { status: "ready", eq: state.data, refetch: state.refetch };
  if (state.loading) return { status: "loading", refetch: state.refetch };
  return { status: "unavailable", refetch: state.refetch };
}

type PresetResponse = { ok: boolean; preset: EffectiveEq | null };

async function savePreset(
  endpoint: string,
  gains: number[],
  label: string,
  reasoning: string,
): Promise<EffectiveEq | null> {
  if (!endpoint) return null;
  const response = await api<PresetResponse>(endpoint, "PUT", {
    gains,
    label,
    reasoning,
  });
  return response.preset;
}

async function clearPreset(endpoint: string): Promise<EffectiveEq | null> {
  if (!endpoint) return null;
  const response = await api<PresetResponse>(endpoint, "DELETE");
  return response.preset;
}

export function saveTrackEqPreset(
  track: Track,
  gains: number[],
  label = "",
  reasoning = "",
): Promise<EffectiveEq | null> {
  return savePreset(trackEqPresetApiPath(track), gains, label, reasoning);
}

export function clearTrackEqPreset(track: Track): Promise<EffectiveEq | null> {
  return clearPreset(trackEqPresetApiPath(track));
}

/** Resolves to the curve that applies now, which a track preset may still own. */
export function saveAlbumEqPreset(
  track: Track,
  gains: number[],
  label = "",
  reasoning = "",
): Promise<EffectiveEq | null> {
  return savePreset(trackAlbumEqPresetApiPath(track), gains, label, reasoning);
}

export function clearAlbumEqPreset(track: Track): Promise<EffectiveEq | null> {
  return clearPreset(trackAlbumEqPresetApiPath(track));
}
