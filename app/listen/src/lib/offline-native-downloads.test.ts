import { beforeEach, describe, expect, it, vi } from "vitest";

const { plugin, runtime } = vi.hoisted(() => ({
  plugin: {
    enqueue: vi.fn(),
    download: vi.fn(),
    detach: vi.fn(),
    cancel: vi.fn(),
    getDownloads: vi.fn(),
  },
  runtime: { platform: "ios", pluginAvailable: true },
}));

vi.mock(import("@capacitor/core"), async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    registerPlugin: (() => plugin) as never,
    Capacitor: {
      ...actual.Capacitor,
      isNativePlatform: () => true,
      getPlatform: () => runtime.platform,
      isPluginAvailable: () => runtime.pluginAvailable,
    },
  };
});

vi.mock("@/lib/platform", () => ({ isTauriRuntime: false }));

const download = {
  key: "profile|track-1|original|/stream/track-1|{}",
  url: "https://api.example.test/stream/track-1",
  headers: { Authorization: "Bearer test" },
  expectedBytes: 128,
  path: "offline-media/profile/.track-1.v1.part.flac",
};

async function load() {
  vi.resetModules();
  return import("@/lib/offline-native-downloads");
}

describe("offline native downloads", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    runtime.platform = "ios";
    runtime.pluginAvailable = true;
    plugin.cancel.mockResolvedValue({ cancelled: 1 });
    plugin.detach.mockResolvedValue(undefined);
    Object.defineProperty(navigator, "onLine", {
      configurable: true,
      value: true,
    });
  });

  it("is available only on iOS with the native plugin", async () => {
    expect((await load()).nativeBackgroundDownloadsAvailable()).toBe(true);
    runtime.pluginAvailable = false;
    expect((await load()).nativeBackgroundDownloadsAvailable()).toBe(false);
    runtime.platform = "android";
    runtime.pluginAvailable = true;
    expect((await load()).nativeBackgroundDownloadsAvailable()).toBe(false);
  });

  it("resolves with the delivered file", async () => {
    plugin.download.mockResolvedValue({ path: download.path, size: 128 });
    const { downloadWithNativeBackgroundSession } = await load();

    await expect(
      downloadWithNativeBackgroundSession(download),
    ).resolves.toEqual({ path: download.path, size: 128 });
    expect(plugin.download).toHaveBeenCalledWith(download);
  });

  it("turns a native rejection into a typed failure", async () => {
    plugin.download.mockRejectedValue(
      Object.assign(new Error("Offline download failed: unauthorized"), {
        code: "unauthorized",
      }),
    );
    const {
      downloadWithNativeBackgroundSession,
      NativeBackgroundDownloadError,
    } = await load();

    const error = await downloadWithNativeBackgroundSession(download).catch(
      (reason: unknown) => reason,
    );

    expect(error).toBeInstanceOf(NativeBackgroundDownloadError);
    expect(error).toMatchObject({ code: "unauthorized" });
  });

  it("cancels the native download when the transfer is aborted", async () => {
    plugin.download.mockReturnValue(new Promise(() => {}));
    const { downloadWithNativeBackgroundSession } = await load();
    const controller = new AbortController();

    const pending = downloadWithNativeBackgroundSession(
      download,
      controller.signal,
    );
    controller.abort();

    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    expect(plugin.cancel).toHaveBeenCalledWith({ keys: [download.key] });
  });

  it("does not start a download for an already aborted transfer", async () => {
    const { downloadWithNativeBackgroundSession } = await load();
    const controller = new AbortController();
    controller.abort();

    await expect(
      downloadWithNativeBackgroundSession(download, controller.signal),
    ).rejects.toMatchObject({ name: "AbortError" });
    expect(plugin.download).not.toHaveBeenCalled();
  });

  it("cancels everything without keys and nothing with an empty list", async () => {
    const {
      cancelNativeBackgroundDownloads,
      enqueueNativeBackgroundDownloads,
    } = await load();

    await cancelNativeBackgroundDownloads();
    await cancelNativeBackgroundDownloads([]);
    await enqueueNativeBackgroundDownloads([]);

    expect(plugin.cancel).toHaveBeenCalledOnce();
    expect(plugin.cancel).toHaveBeenCalledWith({});
    expect(plugin.enqueue).not.toHaveBeenCalled();
  });

  it("detaches without cancelling when the device goes offline", async () => {
    plugin.download.mockReturnValue(new Promise(() => {}));
    const { downloadWithNativeBackgroundSession } = await load();

    const pending = downloadWithNativeBackgroundSession(download);
    window.dispatchEvent(new Event("offline"));

    await expect(pending).rejects.toMatchObject({ code: "detached" });
    expect(plugin.detach).toHaveBeenCalledWith({ key: download.key });
    expect(plugin.cancel).not.toHaveBeenCalled();
  });

  it("detaches at once when it starts offline", async () => {
    Object.defineProperty(navigator, "onLine", {
      configurable: true,
      value: false,
    });
    plugin.download.mockReturnValue(new Promise(() => {}));
    const { downloadWithNativeBackgroundSession } = await load();

    await expect(
      downloadWithNativeBackgroundSession(download),
    ).rejects.toMatchObject({ code: "detached" });
    expect(plugin.detach).toHaveBeenCalledOnce();
  });

  it("detaches a download that waits too long", async () => {
    vi.useFakeTimers();
    try {
      plugin.download.mockReturnValue(new Promise(() => {}));
      const { downloadWithNativeBackgroundSession, NATIVE_DOWNLOAD_DETACH_MS } =
        await load();

      const pending = downloadWithNativeBackgroundSession(download);
      const outcome = pending.catch((error: unknown) => error);
      await vi.advanceTimersByTimeAsync(NATIVE_DOWNLOAD_DETACH_MS - 1);
      expect(plugin.detach).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1);

      await expect(outcome).resolves.toMatchObject({ code: "detached" });
      expect(plugin.cancel).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("reports a native cancellation as an aborted transfer", async () => {
    plugin.download.mockRejectedValue(
      Object.assign(new Error("Offline download failed: cancelled"), {
        code: "cancelled",
      }),
    );
    const { downloadWithNativeBackgroundSession } = await load();

    await expect(
      downloadWithNativeBackgroundSession(download),
    ).rejects.toMatchObject({ name: "AbortError" });
  });

  it("cancels only one profile's downloads", async () => {
    plugin.getDownloads.mockResolvedValue({
      downloads: [
        { key: "profile|a", state: "running" },
        { key: "profile-2|a", state: "running" },
      ],
    });
    const { cancelNativeBackgroundDownloadsForProfile } = await load();

    await cancelNativeBackgroundDownloadsForProfile("profile");

    expect(plugin.cancel).toHaveBeenCalledWith({ keys: ["profile|a"] });
  });
});
