import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const plugin = vi.hoisted(() => ({
  check: vi.fn(),
  relaunch: vi.fn(),
}));
vi.mock("@tauri-apps/plugin-updater", () => ({ check: plugin.check }));
vi.mock("@tauri-apps/plugin-process", () => ({ relaunch: plugin.relaunch }));

import { getAppUpdateState, registerAppUpdateDriver } from "@/lib/app-update";
import { registerExitFlusher } from "@/lib/exit-flush";

import {
  createDesktopUpdateDriver,
  initDesktopUpdater,
} from "./desktop-updater";

type DownloadEvent =
  | { event: "Started"; data: { contentLength?: number } }
  | { event: "Progress"; data: { chunkLength: number } }
  | { event: "Finished" };

function fakeUpdate(
  events: DownloadEvent[],
  order: string[] = [],
  version = "3.9.0",
) {
  return {
    version,
    download: vi.fn(async (onEvent: (event: DownloadEvent) => void) => {
      order.push("download");
      events.forEach(onEvent);
    }),
    install: vi.fn(async () => {
      order.push("install");
    }),
  };
}

beforeEach(() => {
  plugin.check.mockReset();
  plugin.relaunch.mockReset();
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("desktop update driver", () => {
  it("reports whether it can install in place", () => {
    expect(createDesktopUpdateDriver(true).inPlace).toBe(true);
    expect(createDesktopUpdateDriver(false).inPlace).toBe(false);
  });

  it("reports the version the updater found", async () => {
    plugin.check.mockResolvedValue(fakeUpdate([]));

    await expect(createDesktopUpdateDriver(true).check()).resolves.toEqual({
      version: "3.9.0",
    });
  });

  it("reports nothing when the app is current", async () => {
    plugin.check.mockResolvedValue(null);

    await expect(createDesktopUpdateDriver(true).check()).resolves.toBeNull();
  });

  it("refuses to install before an update was found", async () => {
    await expect(
      createDesktopUpdateDriver(true).install(() => undefined),
    ).rejects.toThrow("No update has been found");
  });

  it("downloads, flushes the open play, installs and only then relaunches", async () => {
    const order: string[] = [];
    plugin.check.mockResolvedValue(fakeUpdate([], order));
    plugin.relaunch.mockImplementation(async () => {
      order.push("relaunch");
    });
    const off = registerExitFlusher(async () => {
      order.push("flush");
    });
    const driver = createDesktopUpdateDriver(true);

    await driver.check();
    await driver.install(() => undefined);

    expect(order).toEqual(["download", "flush", "install", "relaunch"]);
    off();
  });

  it("turns download chunks into a fraction of the size", async () => {
    plugin.check.mockResolvedValue(
      fakeUpdate([
        { event: "Started", data: { contentLength: 1000 } },
        { event: "Progress", data: { chunkLength: 250 } },
        { event: "Progress", data: { chunkLength: 500 } },
        { event: "Progress", data: { chunkLength: 400 } },
        { event: "Finished" },
      ]),
    );
    const seen: Array<number | null> = [];
    const driver = createDesktopUpdateDriver(true);

    await driver.check();
    await driver.install((fraction) => seen.push(fraction));

    expect(seen).toEqual([0, 0.25, 0.75, 1]);
  });

  it("reports unknown progress when the server sends no length", async () => {
    plugin.check.mockResolvedValue(
      fakeUpdate([
        { event: "Started", data: {} },
        { event: "Progress", data: { chunkLength: 250 } },
      ]),
    );
    const seen: Array<number | null> = [];
    const driver = createDesktopUpdateDriver(true);

    await driver.check();
    await driver.install((fraction) => seen.push(fraction));

    expect(seen).toEqual([null, null]);
  });

  it("does not install when the download fails", async () => {
    const update = fakeUpdate([]);
    update.download.mockRejectedValue(new Error("network"));
    plugin.check.mockResolvedValue(update);
    const driver = createDesktopUpdateDriver(true);

    await driver.check();
    await expect(driver.install(() => undefined)).rejects.toThrow("network");

    expect(update.install).not.toHaveBeenCalled();
    expect(plugin.relaunch).not.toHaveBeenCalled();
  });
});

describe("initDesktopUpdater", () => {
  it("does not register a driver in development builds", async () => {
    vi.stubGlobal("window", { __crateTauriInvoke: vi.fn(async () => true) });

    await initDesktopUpdater();

    expect(getAppUpdateState().supported).toBe(false);
  });

  it("registers a driver in release builds with the install mode the shell reports", async () => {
    vi.stubEnv("DEV", false);
    const invoke = vi.fn(async () => false);
    vi.stubGlobal("window", { __crateTauriInvoke: invoke });

    await initDesktopUpdater();

    expect(invoke).toHaveBeenCalledWith("desktop_update_in_place");
    expect(getAppUpdateState()).toMatchObject({
      supported: true,
      inPlace: false,
    });
    registerAppUpdateDriver(createDesktopUpdateDriver(true))();
  });

  it("stays unregistered when the shell cannot answer", async () => {
    vi.stubEnv("DEV", false);
    registerAppUpdateDriver(createDesktopUpdateDriver(true))();
    vi.stubGlobal("window", {
      __crateTauriInvoke: vi.fn(async () => Promise.reject(new Error("no"))),
    });

    await initDesktopUpdater();

    expect(getAppUpdateState().supported).toBe(false);
  });
});
