import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const runtime = vi.hoisted(() => ({ android: false, ios: false }));

vi.mock("@/lib/capacitor-runtime", () => ({
  get isAndroidRuntime() {
    return runtime.android;
  },
  get isIosRuntime() {
    return runtime.ios;
  },
}));

const RETIRED_KEY = "listen-player-mobile-enhanced-audio";

describe("mobile audio mode", () => {
  beforeEach(() => {
    vi.resetModules();
    localStorage.clear();
    runtime.android = false;
    runtime.ios = false;
  });

  afterEach(() => {
    Object.defineProperty(window, "innerWidth", {
      configurable: true,
      value: 1024,
    });
  });

  it("keeps Web Audio off on an iPad even with the retired opt-in stored", async () => {
    runtime.ios = true;
    // iPadOS reports a desktop user agent and a wide viewport, which used to
    // slip past the mobile check and honour the stored opt-in.
    Object.defineProperty(window, "innerWidth", {
      configurable: true,
      value: 1180,
    });
    localStorage.setItem(RETIRED_KEY, "true");

    const mode = await import("@/lib/mobile-audio-mode");

    expect(mode.canUseWebAudioEffects).toBe(false);
    expect(mode.stableMobileAudioPipeline).toBe(true);
    expect(localStorage.getItem(RETIRED_KEY)).toBeNull();
  });

  it("keeps Web Audio off on Android", async () => {
    runtime.android = true;
    localStorage.setItem(RETIRED_KEY, "true");

    const mode = await import("@/lib/mobile-audio-mode");

    expect(mode.canUseWebAudioEffects).toBe(false);
  });

  it("allows Web Audio on desktop runtimes", async () => {
    const mode = await import("@/lib/mobile-audio-mode");

    expect(mode.canUseWebAudioEffects).toBe(true);
    expect(mode.stableMobileAudioPipeline).toBe(false);
  });
});
