import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  webAudio: false,
  nativePlayer: false,
  nativeEq: false,
}));

vi.mock("@/lib/mobile-audio-mode", () => ({
  get canUseWebAudioEffects() {
    return state.webAudio;
  },
}));

vi.mock("@/lib/native-playback-runtime", () => ({
  isNativePlayerAvailable: () => state.nativePlayer,
  useNativeCapabilities: () => ({ eq: state.nativeEq }),
}));

import { useEqualizerRuntimeAvailable } from "@/components/player/use-equalizer-availability";

describe("useEqualizerRuntimeAvailable", () => {
  beforeEach(() => {
    state.webAudio = false;
    state.nativePlayer = false;
    state.nativeEq = false;
  });

  it.each([
    { webAudio: true, nativePlayer: false, nativeEq: false, expected: true },
    // iPad native shell: Web Audio is off, the native engine owns the EQ.
    { webAudio: false, nativePlayer: true, nativeEq: true, expected: true },
    { webAudio: false, nativePlayer: true, nativeEq: false, expected: false },
    // A stale capability report without a native player never enables EQ.
    { webAudio: false, nativePlayer: false, nativeEq: true, expected: false },
  ])(
    "webAudio=$webAudio native=$nativePlayer nativeEq=$nativeEq -> $expected",
    ({ webAudio, nativePlayer, nativeEq, expected }) => {
      Object.assign(state, { webAudio, nativePlayer, nativeEq });
      const { result } = renderHook(() => useEqualizerRuntimeAvailable());
      expect(result.current).toBe(expected);
    },
  );
});

describe("player surfaces", () => {
  it.each([
    "components/player/ExtendedPlayer.tsx",
    "components/player/FullscreenPlayer.tsx",
    "components/player/usePlayerBarController.ts",
  ])("%s gates the equalizer through the shared predicate", (file) => {
    const source = readFileSync(resolve(process.cwd(), "src", file), "utf8");
    expect(source).toContain("useEqualizerRuntimeAvailable()");
    expect(source).not.toContain("canUseWebAudioEffects");
  });
});
