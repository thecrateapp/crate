import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../../../../shared/web/api";

const {
  apiMock,
  flags,
  registerCurrentConnectDeviceMock,
  reprovisionMock,
  setCrateConnectEnabledMock,
  toastErrorMock,
  toastSuccessMock,
} = vi.hoisted(() => ({
  apiMock: vi.fn(),
  flags: { connect: true },
  registerCurrentConnectDeviceMock: vi.fn(),
  reprovisionMock: vi.fn(),
  setCrateConnectEnabledMock: vi.fn(),
  toastErrorMock: vi.fn(),
  toastSuccessMock: vi.fn(),
}));

vi.mock("@/lib/api", async () => ({
  api: apiMock,
  ApiError: (await import("../../../../shared/web/api")).ApiError,
}));

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: 1 } }),
}));

vi.mock("@/lib/listen-device", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/listen-device")>()),
  getListenDeviceId: () => "listen:phone-0001",
}));

vi.mock("@/lib/native-device-profile", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/native-device-profile")>()),
  reprovisionNativeDeviceProfile: reprovisionMock,
}));

vi.mock("@/lib/crate-connect", () => ({
  get CRATE_CONNECT_FEATURE_ENABLED() {
    return flags.connect;
  },
  CRATE_CONNECT_V2_TRANSPORT_ENABLED: false,
  CONNECT_ENABLED_EVENT: "crate:connect-enabled-changed",
  fetchCrateConnectPreferences: vi.fn(async () => ({ enabled: true })),
  isCrateConnectEnabled: vi.fn(() => true),
  refreshCrateConnectPreferences: vi.fn(),
  resetCrateConnectPreferences: vi.fn(),
  setCrateConnectEnabled: setCrateConnectEnabledMock,
}));

vi.mock("@/lib/remote-playback-state", () => ({
  registerCurrentConnectDevice: registerCurrentConnectDeviceMock,
}));

vi.mock("@crate/ui/lib/notify", () => ({
  notify: { success: toastSuccessMock, error: toastErrorMock },
}));

import { DevicesSection } from "@/components/settings/DevicesSection";
import { I18nProvider } from "@/i18n/I18nProvider";

function renderWithI18n(ui: ReactElement) {
  return render(<I18nProvider initialLocale="en">{ui}</I18nProvider>);
}

const NOW = new Date("2026-11-29T10:01:00.000Z").getTime();

const connectDevices = [
  {
    device_id: "listen:phone-0001",
    device_label: "Crate on Android",
    device_type: "android",
    app_platform: "listen-android",
    active: true,
    last_seen_at: "2026-11-29T10:00:00.000Z",
  },
  {
    device_id: "listen:tablet-0002",
    device_label: "Crate on Android",
    device_type: "android",
    app_platform: "listen-android",
    active: false,
    last_seen_at: "2026-11-20T09:00:00.000Z",
  },
  {
    device_id: "listen:desktop-0003",
    device_label: "Crate Desktop",
    device_type: "desktop",
    app_platform: "listen-tauri",
    active: false,
    last_seen_at: "2026-11-29T10:00:30.000Z",
  },
  {
    device_id: "listen:old-ipad-0004",
    device_label: "Crate on iPad",
    device_type: "web",
    app_platform: "listen-web",
    active: false,
    last_seen_at: "2026-11-01T09:00:00.000Z",
  },
];

const nativeTokens = [
  {
    id: 7,
    device_id: "listen-phone-0001",
    label: "Android: Pixel 8",
    created_at: "2026-11-28T10:00:00.000Z",
    last_used_at: "2026-11-29T09:59:00.000Z",
    expires_at: "2026-12-28T10:00:00.000Z",
    current_session: true,
  },
  {
    id: 11,
    device_id: "listen-tablet-0002",
    label: "Android: Galaxy Tab S9",
    created_at: "2026-11-20T09:00:00.000Z",
    last_used_at: null,
    expires_at: "2026-12-20T09:00:00.000Z",
    current_session: false,
  },
  {
    id: 12,
    device_id: "c0ffee00-1111-2222-3333-444455556666",
    label: "Android: Galaxy S24",
    created_at: "2026-11-25T09:00:00.000Z",
    last_used_at: "2026-11-28T18:00:00.000Z",
    expires_at: "2026-12-25T09:00:00.000Z",
    current_session: false,
  },
];

type Route = (method: string) => unknown;

function serve(routes: Record<string, Route>) {
  apiMock.mockImplementation(async (url: string, method = "GET") => {
    const route = routes[url];
    if (!route) throw new Error(`unexpected ${method} ${url}`);
    return route(method);
  });
}

function defaultRoutes(): Record<string, Route> {
  return {
    "/api/me/devices": () => ({ devices: connectDevices }),
    "/api/auth/device-tokens": () => nativeTokens,
    "/api/auth/device-tokens/7": () => undefined,
    "/api/auth/device-tokens/11": () => undefined,
    "/api/auth/device-tokens/12": () => undefined,
    "/api/me/devices/listen%3Atablet-0002": () => ({ ok: true }),
    "/api/me/devices/listen%3Adesktop-0003": () => ({ ok: true }),
  };
}

describe("DevicesSection", () => {
  beforeEach(() => {
    flags.connect = true;
    apiMock.mockReset();
    vi.spyOn(Date, "now").mockReturnValue(NOW);
    registerCurrentConnectDeviceMock.mockResolvedValue(undefined);
    setCrateConnectEnabledMock.mockResolvedValue({ enabled: false });
    reprovisionMock.mockResolvedValue("minted");
    serve(defaultRoutes());
  });

  afterEach(() => {
    vi.clearAllMocks();
    vi.restoreAllMocks();
  });

  it("shows one row per device with its Connect and Android Auto access", async () => {
    renderWithI18n(<DevicesSection />);

    expect(await screen.findByText("Pixel 8")).toBeVisible();
    expect(screen.getByText("Galaxy Tab S9")).toBeVisible();
    expect(screen.getByText("Galaxy S24")).toBeVisible();
    expect(screen.getByText("Crate Desktop")).toBeVisible();
    // Idle for weeks and without a device token: dropped, as before.
    expect(screen.queryByText("Crate on iPad")).toBeNull();
    // The phone's Connect registration and its token are one row.
    expect(screen.queryByText("Crate on Android")).toBeNull();
    expect(screen.getAllByText("This device")).toHaveLength(1);
    expect(screen.getAllByText("Connect active")).toHaveLength(1);
    expect(screen.getAllByText("Android Auto and Cast")).toHaveLength(3);
    expect(
      screen.getByRole("switch", { name: "Crate Connect" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Reset access keys for Pixel 8" }),
    ).toBeEnabled();
    expect(
      screen.getByRole("button", { name: "Revoke Galaxy S24" }),
    ).toBeEnabled();
  });

  it("lists only devices with Android Auto and Cast access while Connect is gated off", async () => {
    flags.connect = false;
    renderWithI18n(<DevicesSection ruled={false} />);

    expect(await screen.findByText("Pixel 8")).toBeVisible();
    expect(screen.getByText("Galaxy S24")).toBeVisible();
    expect(screen.queryByText("Crate Desktop")).toBeNull();
    expect(screen.queryByRole("switch")).toBeNull();
    expect(screen.queryByText("Connect active")).toBeNull();
    expect(apiMock.mock.calls.some(([url]) => url === "/api/me/devices")).toBe(
      false,
    );
    expect(screen.getByRole("region", { name: "Devices" })).toBeInTheDocument();
  });

  it("revokes another device's Connect registration and every device token", async () => {
    renderWithI18n(<DevicesSection />);
    await screen.findByText("Galaxy Tab S9");

    fireEvent.click(
      screen.getByRole("button", { name: "Revoke Galaxy Tab S9" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    expect(
      within(dialog).getByText(/Galaxy Tab S9 leaves Crate Connect/),
    ).toBeVisible();
    expect(apiMock).not.toHaveBeenCalledWith(
      "/api/auth/device-tokens/11",
      "DELETE",
    );
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Revoke device" }),
    );

    await waitFor(() =>
      expect(toastSuccessMock).toHaveBeenCalledWith("Device revoked"),
    );
    expect(apiMock).toHaveBeenCalledWith(
      "/api/auth/device-tokens/11",
      "DELETE",
    );
    expect(apiMock).toHaveBeenCalledWith(
      "/api/me/devices/listen%3Atablet-0002",
      "DELETE",
    );
    expect(reprovisionMock).not.toHaveBeenCalled();
    expect(screen.queryByText("Galaxy Tab S9")).toBeNull();
  });

  it("revokes a device that only has a device token", async () => {
    renderWithI18n(<DevicesSection />);
    await screen.findByText("Galaxy S24");

    fireEvent.click(screen.getByRole("button", { name: "Revoke Galaxy S24" }));
    fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", {
        name: "Revoke device",
      }),
    );

    await waitFor(() => expect(screen.queryByText("Galaxy S24")).toBeNull());
    expect(apiMock).toHaveBeenCalledWith(
      "/api/auth/device-tokens/12",
      "DELETE",
    );
    expect(
      apiMock.mock.calls.filter(
        ([url, method]) =>
          String(url).startsWith("/api/me/devices/") && method === "DELETE",
      ),
    ).toHaveLength(0);
  });

  it("resets this device's access keys without dropping its Connect registration", async () => {
    renderWithI18n(<DevicesSection />);
    await screen.findByText("Pixel 8");

    fireEvent.click(
      screen.getByRole("button", { name: "Reset access keys for Pixel 8" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText(/You stay signed in/)).toBeVisible();
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Reset access keys" }),
    );

    await waitFor(() =>
      expect(toastSuccessMock).toHaveBeenCalledWith("Access keys reset"),
    );
    expect(apiMock).toHaveBeenCalledWith("/api/auth/device-tokens/7", "DELETE");
    expect(reprovisionMock).toHaveBeenCalledWith(7);
    expect(
      apiMock.mock.calls.some(
        ([url, method]) =>
          url === "/api/me/devices/listen%3Aphone-0001" && method === "DELETE",
      ),
    ).toBe(false);
    // The list is read again, so the fresh token shows up.
    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(([url]) => url === "/api/auth/device-tokens"),
      ).toHaveLength(2),
    );
  });

  it("keeps a device whose revocation failed and says so", async () => {
    serve({
      ...defaultRoutes(),
      "/api/auth/device-tokens/12": () => {
        throw new ApiError(500, "boom");
      },
    });
    renderWithI18n(<DevicesSection />);
    await screen.findByText("Galaxy S24");

    fireEvent.click(screen.getByRole("button", { name: "Revoke Galaxy S24" }));
    fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", {
        name: "Revoke device",
      }),
    );

    await waitFor(() =>
      expect(toastErrorMock).toHaveBeenCalledWith("Failed to revoke device"),
    );
    expect(await screen.findByText("Galaxy S24")).toBeVisible();
  });

  it("cannot reset a browser that has no device keys", async () => {
    serve({
      ...defaultRoutes(),
      "/api/auth/device-tokens": () => [],
    });
    renderWithI18n(<DevicesSection />);

    await screen.findAllByText("Crate on Android");
    expect(
      screen.getByRole("button", {
        name: "Reset access keys for Crate on Android",
      }),
    ).toBeDisabled();
  });

  it("lists Connect devices from a server without device tokens", async () => {
    serve({
      ...defaultRoutes(),
      "/api/auth/device-tokens": () => {
        throw new ApiError(404, "Not Found");
      },
    });
    renderWithI18n(<DevicesSection />);

    expect(await screen.findByText("Crate Desktop")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText("Android Auto and Cast")).toBeNull();
  });

  it("distinguishes a failed list from empty and retries both reads", async () => {
    let fail = true;
    serve({
      "/api/me/devices": () => {
        if (fail) throw new Error("offline");
        return { devices: [] };
      },
      "/api/auth/device-tokens": () => {
        if (fail) throw new ApiError(503, "unavailable");
        return [];
      },
    });
    renderWithI18n(<DevicesSection />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Failed to load devices",
    );
    expect(screen.queryByText(/No devices yet/)).toBeNull();
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText(/No devices yet/)).toBeVisible();
    expect(
      apiMock.mock.calls.filter(([url]) => url === "/api/auth/device-tokens"),
    ).toHaveLength(2);
  });

  it("lets the user disable Crate Connect globally", async () => {
    renderWithI18n(<DevicesSection />);
    await screen.findByText("Pixel 8");

    fireEvent.click(screen.getByRole("switch", { name: "Crate Connect" }));

    await waitFor(() =>
      expect(setCrateConnectEnabledMock).toHaveBeenCalledWith(false),
    );
    expect(registerCurrentConnectDeviceMock).not.toHaveBeenCalled();
    expect(toastSuccessMock).toHaveBeenCalledWith("Crate Connect disabled");
  });
});
