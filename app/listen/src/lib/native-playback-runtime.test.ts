import { afterEach, describe, expect, it, vi } from "vitest";

const plugin = vi.hoisted(() => ({
  getCapabilities: vi.fn(),
}));

vi.mock("@capacitor/core", () => ({ registerPlugin: () => plugin }));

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

describe("native playback runtime", () => {
  afterEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    vi.doUnmock("@/lib/capacitor-runtime");
    plugin.getCapabilities = vi.fn();
  });

  it("plays through the Android native engine on Android", async () => {
    const runtime = await loadRuntime(ANDROID);

    expect(runtime.nativePlayerPlatform()).toBe("android");
    expect(runtime.isNativePlayerAvailable()).toBe(true);
    expect(runtime.isNativeMixRuntime()).toBe(true);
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

  it("keeps the web engine on iOS even when the shell ships the plugin", async () => {
    plugin.getCapabilities.mockResolvedValue({ ...reported, platform: "ios" });
    const runtime = await loadRuntime(IOS);

    expect(runtime.nativePlayerPlatform()).toBeNull();
    expect(runtime.isNativePlayerAvailable()).toBe(false);
    expect(runtime.isNativeMixRuntime()).toBe(false);
    await expect(runtime.loadNativeCapabilities()).resolves.toBeNull();
    expect(plugin.getCapabilities).not.toHaveBeenCalled();
  });

  it("keeps the web engine on iOS without the plugin", async () => {
    Reflect.deleteProperty(plugin, "getCapabilities");
    const runtime = await loadRuntime(IOS);

    expect(runtime.isNativePlayerAvailable()).toBe(false);
    await expect(runtime.loadNativeCapabilities()).resolves.toBeNull();
  });

  it("has no native player on the web", async () => {
    const runtime = await loadRuntime(WEB);

    expect(runtime.nativePlayerPlatform()).toBeNull();
    expect(runtime.isNativePlayerAvailable()).toBe(false);
  });
});
