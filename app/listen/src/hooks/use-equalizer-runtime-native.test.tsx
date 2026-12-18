import { act, renderHook, waitFor } from "@testing-library/react";
import { useSyncExternalStore } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EQ_PRESETS } from "@/lib/equalizer";
import {
  applyEqualizerPreset,
  setEqualizerEnabled,
} from "@/lib/equalizer-prefs";

const native = vi.hoisted(() => {
  const listeners = new Set<() => void>();
  let capabilities = { eq: false };
  return {
    setEq: vi.fn(() => Promise.resolve()),
    setEqualizer: vi.fn(),
    get: () => capabilities,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    report(eq: boolean) {
      capabilities = { eq };
      for (const listener of listeners) listener();
    },
  };
});

vi.mock("@/lib/gapless-player", () => ({
  setEqualizer: native.setEqualizer,
}));
vi.mock("@/lib/api", () => ({ api: vi.fn() }));
// The iOS shell's stable pipeline: no WebAudio, so the web EQ cannot run.
vi.mock("@/lib/mobile-audio-mode", () => ({ canUseWebAudioEffects: false }));
vi.mock("@/lib/native-playback-engine", () => ({
  isNativePlayerAvailable: () => true,
  nativePlaybackEngine: { setEq: native.setEq },
}));
vi.mock("@/lib/native-playback-runtime", () => ({
  nativeCapabilities: () => native.get(),
  useNativeCapabilities: () =>
    useSyncExternalStore(native.subscribe, native.get, native.get),
}));

import { useEqualizerRuntime } from "./use-equalizer-runtime";

describe("useEqualizerRuntime with a native engine", () => {
  beforeEach(() => {
    localStorage.clear();
    native.setEq.mockClear();
    native.setEqualizer.mockClear();
    native.report(false);
  });

  afterEach(() => {
    localStorage.clear();
  });

  it("sends the curve once the engine reports eq, without WebAudio", async () => {
    applyEqualizerPreset("rock");
    setEqualizerEnabled(true);
    renderHook(() => useEqualizerRuntime(undefined));

    expect(native.setEq).not.toHaveBeenCalled();
    expect(native.setEqualizer).toHaveBeenLastCalledWith(
      false,
      expect.any(Array),
    );

    act(() => native.report(true));

    await waitFor(() =>
      expect(native.setEq).toHaveBeenLastCalledWith(true, EQ_PRESETS.rock, 80),
    );
    expect(native.setEqualizer).not.toHaveBeenCalledWith(
      true,
      expect.any(Array),
    );
  });

  it("follows later changes through the native engine", async () => {
    native.report(true);
    applyEqualizerPreset("rock");
    setEqualizerEnabled(true);
    renderHook(() => useEqualizerRuntime(undefined));
    await waitFor(() =>
      expect(native.setEq).toHaveBeenLastCalledWith(true, EQ_PRESETS.rock, 80),
    );

    act(() => setEqualizerEnabled(false));

    await waitFor(() =>
      expect(native.setEq).toHaveBeenLastCalledWith(false, EQ_PRESETS.rock, 80),
    );
  });
});
