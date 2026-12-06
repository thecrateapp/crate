import { afterEach, describe, expect, it, vi } from "vitest";

import { registerExitFlusher } from "@/lib/exit-flush";

import { handleQuitRequested, QUIT_FLUSH_TIMEOUT_MS } from "./tauri-init";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function stubInvoke() {
  const invoke = vi.fn(() => Promise.resolve());
  vi.stubGlobal("window", { __crateTauriInvoke: invoke });
  return invoke;
}

describe("handleQuitRequested", () => {
  it("quits only after the exit flushers finished", async () => {
    const invoke = stubInvoke();
    const order: string[] = [];
    const off = registerExitFlusher(async () => {
      await Promise.resolve();
      order.push("flushed");
    });
    invoke.mockImplementation(() => {
      order.push("quit_app");
      return Promise.resolve();
    });

    await handleQuitRequested();

    expect(order).toEqual(["flushed", "quit_app"]);
    expect(invoke).toHaveBeenCalledWith("quit_app");
    off();
  });

  it("quits at the flush timeout when a flusher never settles", async () => {
    vi.useFakeTimers();
    const invoke = stubInvoke();
    const off = registerExitFlusher(() => new Promise<void>(() => {}));

    const done = handleQuitRequested();
    await vi.advanceTimersByTimeAsync(QUIT_FLUSH_TIMEOUT_MS - 1);
    expect(invoke).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(1);
    await done;
    expect(invoke).toHaveBeenCalledWith("quit_app");
    off();
  });

  it("quits even when a flusher fails", async () => {
    const invoke = stubInvoke();
    const off = registerExitFlusher(() => Promise.reject(new Error("boom")));

    await handleQuitRequested();

    expect(invoke).toHaveBeenCalledWith("quit_app");
    off();
  });

  it("keeps the flush timeout under the Rust exit deadline", () => {
    expect(QUIT_FLUSH_TIMEOUT_MS).toBeLessThan(2500);
  });
});
