import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const plugin = vi.hoisted(() => ({
  getCapabilities: vi.fn(),
}));
const shell = vi.hoisted(() => ({ plugins: new Set<string>() }));

vi.mock("@capacitor/core", () => ({
  registerPlugin: () => plugin,
  Capacitor: {
    isPluginAvailable: (name: string) => shell.plugins.has(name),
  },
}));

type Runtime = { isAndroidNative: boolean; isIosNative: boolean };

async function loadRuntime(runtime: Runtime) {
  vi.resetModules();
  vi.doMock("@/lib/capacitor-runtime", () => runtime);
  const module = await import("@/lib/native-playback-runtime");
  const prefs = await import("@/lib/player-playback-prefs");
  return { ...module, isNativeMixRuntime: prefs.isNativeMixRuntime };
}

const ANDROID = { isAndroidNative: true, isIosNative: false };
const IOS = { isAndroidNative: false, isIosNative: true };
const WEB = { isAndroidNative: false, isIosNative: false };

const reported = {
  platform: "android",
  contractVersion: 1,
  crossfade: true,
  eq: false,
  beatmatch: true,
  bassHandoff: false,
  streamCache: true,
  nativePlayReporting: true,
};

const iosReported = {
  platform: "ios",
  contractVersion: 1,
  crossfade: false,
  eq: false,
  beatmatch: false,
  bassHandoff: false,
  streamCache: false,
  nativePlayReporting: false,
};

const NOTHING_SUPPORTED = {
  crossfade: false,
  eq: false,
  beatmatch: false,
  bassHandoff: false,
  streamCache: false,
  nativePlayReporting: false,
};

function enableIosNativePlayer() {
  vi.stubEnv("VITE_IOS_NATIVE_PLAYER", "true");
  shell.plugins.add("CrateNativePlayback");
}

describe("native playback runtime", () => {
  afterEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    vi.unstubAllEnvs();
    vi.doUnmock("@/lib/capacitor-runtime");
    shell.plugins.clear();
    plugin.getCapabilities = vi.fn();
  });

  it("plays through the Android native engine on Android", async () => {
    const runtime = await loadRuntime(ANDROID);

    expect(runtime.nativePlayerPlatform()).toBe("android");
    expect(runtime.isNativePlayerAvailable()).toBe(true);
    expect(runtime.isNativeMixRuntime()).toBe(true);
  });

  it("ignores the iOS flag on Android", async () => {
    vi.stubEnv("VITE_IOS_NATIVE_PLAYER", "false");
    const runtime = await loadRuntime(ANDROID);

    expect(runtime.nativePlayerPlatform()).toBe("android");
  });

  it("reads Android capabilities once from the engine", async () => {
    plugin.getCapabilities.mockResolvedValue(reported);
    const runtime = await loadRuntime(ANDROID);

    expect(runtime.nativeCapabilities()).toEqual(
      runtime.LEGACY_ANDROID_NATIVE_CAPABILITIES,
    );
    await expect(runtime.loadNativeCapabilities()).resolves.toEqual(reported);
    await runtime.loadNativeCapabilities();

    expect(runtime.nativeCapabilities()).toEqual(reported);
    expect(plugin.getCapabilities).toHaveBeenCalledTimes(1);
  });

  it("keeps the legacy Android values when the shell predates getCapabilities", async () => {
    plugin.getCapabilities.mockRejectedValue(
      new Error("getCapabilities is not implemented on android"),
    );
    const runtime = await loadRuntime(ANDROID);

    await expect(runtime.loadNativeCapabilities()).resolves.toEqual(
      runtime.LEGACY_ANDROID_NATIVE_CAPABILITIES,
    );
    expect(runtime.nativeCapabilities()).toEqual(
      runtime.LEGACY_ANDROID_NATIVE_CAPABILITIES,
    );
  });

  it("ignores a malformed capabilities answer", async () => {
    plugin.getCapabilities.mockResolvedValue({ platform: "desktop" });
    const runtime = await loadRuntime(ANDROID);

    await runtime.loadNativeCapabilities();

    expect(runtime.nativeCapabilities()).toEqual(
      runtime.LEGACY_ANDROID_NATIVE_CAPABILITIES,
    );
  });

  it("ignores capabilities reported for another platform", async () => {
    plugin.getCapabilities.mockResolvedValue(iosReported);
    const runtime = await loadRuntime(ANDROID);

    await runtime.loadNativeCapabilities();

    expect(runtime.nativeCapabilities()).toEqual(
      runtime.LEGACY_ANDROID_NATIVE_CAPABILITIES,
    );
  });

  it("drops the retired disabled preference on startup and keeps the native player", async () => {
    localStorage.setItem("crate-native-player-disabled", "true");
    localStorage.setItem("crate-native-player-crossfade-enabled", "true");
    const runtime = await loadRuntime(ANDROID);

    expect(localStorage.getItem("crate-native-player-disabled")).toBeNull();
    expect(
      localStorage.getItem("crate-native-player-crossfade-enabled"),
    ).toBeNull();
    expect(runtime.isNativePlayerAvailable()).toBe(true);
    expect(runtime.isNativeMixRuntime()).toBe(true);
  });

  it("plays through the iOS native engine when the build enables it and the shell has the plugin", async () => {
    enableIosNativePlayer();
    plugin.getCapabilities.mockResolvedValue(iosReported);
    const runtime = await loadRuntime(IOS);

    expect(runtime.nativePlayerPlatform()).toBe("ios");
    expect(runtime.isNativePlayerAvailable()).toBe(true);
    expect(runtime.nativeCapabilities()).toMatchObject(NOTHING_SUPPORTED);
    await expect(runtime.loadNativeCapabilities()).resolves.toEqual(
      iosReported,
    );
    expect(runtime.isNativeMixRuntime()).toBe(false);
  });

  it("keeps the web engine on iOS when the build flag is off", async () => {
    shell.plugins.add("CrateNativePlayback");
    plugin.getCapabilities.mockResolvedValue(iosReported);
    const runtime = await loadRuntime(IOS);

    expect(runtime.nativePlayerPlatform()).toBeNull();
    expect(runtime.isNativePlayerAvailable()).toBe(false);
    expect(runtime.isNativeMixRuntime()).toBe(false);
    await expect(runtime.loadNativeCapabilities()).resolves.toBeNull();
    expect(plugin.getCapabilities).not.toHaveBeenCalled();
  });

  it("keeps the web engine on iOS when the shell has no plugin", async () => {
    vi.stubEnv("VITE_IOS_NATIVE_PLAYER", "true");
    const runtime = await loadRuntime(IOS);

    expect(runtime.nativePlayerPlatform()).toBeNull();
    await expect(runtime.loadNativeCapabilities()).resolves.toBeNull();
  });

  it("supports nothing on iOS when the plugin rejects getCapabilities", async () => {
    // Capacitor's proxy always has the method; a missing native
    // implementation rejects the call instead.
    enableIosNativePlayer();
    plugin.getCapabilities.mockRejectedValue(
      new Error('"CrateNativePlayback.getCapabilities()" is not implemented'),
    );
    const runtime = await loadRuntime(IOS);

    const capabilities = await runtime.loadNativeCapabilities();

    expect(capabilities).toMatchObject(NOTHING_SUPPORTED);
    expect(runtime.nativeCapabilities()).toMatchObject(NOTHING_SUPPORTED);
    expect(runtime.isNativeMixRuntime()).toBe(false);
  });

  it("ignores Android capabilities on iOS", async () => {
    enableIosNativePlayer();
    plugin.getCapabilities.mockResolvedValue(reported);
    const runtime = await loadRuntime(IOS);

    await runtime.loadNativeCapabilities();

    expect(runtime.nativeCapabilities()).toMatchObject(NOTHING_SUPPORTED);
  });

  it("re-renders capability readers when getCapabilities answers", async () => {
    plugin.getCapabilities.mockResolvedValue(reported);
    const runtime = await loadRuntime(ANDROID);
    const { result } = renderHook(() => runtime.useNativeCapabilities());
    const first = result.current;

    expect(first).toEqual(runtime.LEGACY_ANDROID_NATIVE_CAPABILITIES);
    await act(async () => {
      await runtime.loadNativeCapabilities();
    });

    expect(result.current).toEqual(reported);
    expect(result.current.eq).toBe(false);
  });

  it("returns the same capabilities object until it changes", async () => {
    const runtime = await loadRuntime(ANDROID);

    expect(runtime.nativeCapabilities()).toBe(runtime.nativeCapabilities());
  });

  it("has no native player and no capabilities on the web", async () => {
    vi.stubEnv("VITE_IOS_NATIVE_PLAYER", "true");
    shell.plugins.add("CrateNativePlayback");
    const runtime = await loadRuntime(WEB);

    expect(runtime.nativePlayerPlatform()).toBeNull();
    expect(runtime.isNativePlayerAvailable()).toBe(false);
    expect(runtime.nativeCapabilities()).toMatchObject(NOTHING_SUPPORTED);
  });
});
