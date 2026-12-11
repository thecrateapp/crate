import { describe, expect, it, vi } from "vitest";

import { registerExitFlusher, runExitFlushers } from "./exit-flush";

describe("exit flushers", () => {
  it("runs every registered flusher", async () => {
    const first = vi.fn();
    const second = vi.fn(() => Promise.resolve());
    const offFirst = registerExitFlusher(first);
    const offSecond = registerExitFlusher(second);

    await runExitFlushers(1000);

    expect(first).toHaveBeenCalledOnce();
    expect(second).toHaveBeenCalledOnce();
    offFirst();
    offSecond();
  });

  it("does not run a flusher after it unregisters", async () => {
    const flusher = vi.fn();
    registerExitFlusher(flusher)();

    await runExitFlushers(1000);

    expect(flusher).not.toHaveBeenCalled();
  });

  it("still runs the others when one flusher throws or rejects", async () => {
    const survivor = vi.fn();
    const offs = [
      registerExitFlusher(() => {
        throw new Error("sync failure");
      }),
      registerExitFlusher(() => Promise.reject(new Error("async failure"))),
      registerExitFlusher(survivor),
    ];

    await expect(runExitFlushers(1000)).resolves.toBeUndefined();

    expect(survivor).toHaveBeenCalledOnce();
    offs.forEach((off) => off());
  });

  it("gives up on a flusher that never settles once the timeout passes", async () => {
    vi.useFakeTimers();
    const off = registerExitFlusher(() => new Promise<void>(() => {}));

    const done = runExitFlushers(2000);
    await vi.advanceTimersByTimeAsync(2000);

    await expect(done).resolves.toBeUndefined();
    off();
    vi.useRealTimers();
  });

  it("resolves as soon as the flushers finish, without waiting for the timeout", async () => {
    vi.useFakeTimers();
    const off = registerExitFlusher(() => Promise.resolve());

    await expect(runExitFlushers(60_000)).resolves.toBeUndefined();

    expect(vi.getTimerCount()).toBe(0);
    off();
    vi.useRealTimers();
  });
});
