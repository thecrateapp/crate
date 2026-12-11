import { act } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const notify = vi.hoisted(() => ({ info: vi.fn() }));
vi.mock("@crate/ui/lib/notify", () => ({ notify }));

import {
  registerAppUpdateDriver,
  type AppUpdateDriver,
} from "@/lib/app-update";
import { renderWithListenProviders as render } from "@/test/render-with-listen-providers";

import { AppUpdateNotifier } from "./AppUpdateNotifier";

let unregister: (() => void) | null = null;
let version = "3.9.0";

function register(check?: AppUpdateDriver["check"]) {
  const driver: AppUpdateDriver = {
    inPlace: true,
    check: check ?? vi.fn(async () => ({ version })),
    install: vi.fn(async () => undefined),
  };
  act(() => {
    unregister = registerAppUpdateDriver(driver);
  });
  return driver;
}

beforeEach(() => {
  vi.useFakeTimers();
  notify.info.mockClear();
});

afterEach(() => {
  act(() => unregister?.());
  unregister = null;
  vi.useRealTimers();
});

describe("AppUpdateNotifier", () => {
  it("renders nothing and never checks without a driver", async () => {
    const { container } = render(<AppUpdateNotifier />);

    await act(() => vi.advanceTimersByTimeAsync(24 * 60 * 60 * 1000));

    expect(container).toBeEmptyDOMElement();
    expect(notify.info).not.toHaveBeenCalled();
  });

  it("waits before the first check so startup is not slowed down", async () => {
    render(<AppUpdateNotifier />);
    const driver = register();

    await act(() => vi.advanceTimersByTimeAsync(14_000));
    expect(driver.check).not.toHaveBeenCalled();

    await act(() => vi.advanceTimersByTimeAsync(1_500));
    expect(driver.check).toHaveBeenCalledTimes(1);
  });

  it("tells the user once when an update is available", async () => {
    version = "3.9.1";
    render(<AppUpdateNotifier />);
    register();

    await act(() => vi.advanceTimersByTimeAsync(16_000));

    expect(notify.info).toHaveBeenCalledTimes(1);
    expect(notify.info.mock.calls[0]![0]).toBe(
      "Crate 3.9.1 is available. Install it from Settings.",
    );
  });

  it("checks again every six hours without repeating the notice", async () => {
    version = "3.9.2";
    render(<AppUpdateNotifier />);
    const driver = register();

    await act(() => vi.advanceTimersByTimeAsync(16_000));
    await act(() => vi.advanceTimersByTimeAsync(6 * 60 * 60 * 1000));

    expect(driver.check).toHaveBeenCalledTimes(2);
    expect(notify.info).toHaveBeenCalledTimes(1);
  });

  it("stays quiet when the app is up to date", async () => {
    render(<AppUpdateNotifier />);
    register(vi.fn(async () => null));

    await act(() => vi.advanceTimersByTimeAsync(16_000));

    expect(notify.info).not.toHaveBeenCalled();
  });

  it("stops checking once unmounted", async () => {
    const { unmount } = render(<AppUpdateNotifier />);
    const driver = register();
    unmount();

    await act(() => vi.advanceTimersByTimeAsync(24 * 60 * 60 * 1000));

    expect(driver.check).not.toHaveBeenCalled();
  });
});
