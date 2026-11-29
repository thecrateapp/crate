import { describe, expect, it } from "vitest";

import {
  buildDeviceRows,
  describeNativeDeviceLabel,
  type ConnectDevice,
  type NativeDeviceToken,
} from "./devices-model";

const NOW = Date.parse("2026-11-29T10:00:00Z");

function connect(overrides: Partial<ConnectDevice> = {}): ConnectDevice {
  return {
    device_id: "listen:phone-0001",
    device_label: "Crate on Android",
    device_type: "android",
    app_platform: "listen-android",
    active: false,
    last_seen_at: "2026-11-29T09:58:00Z",
    ...overrides,
  };
}

function token(overrides: Partial<NativeDeviceToken> = {}): NativeDeviceToken {
  return {
    id: 1,
    device_id: "listen-phone-0001",
    label: "Android: Pixel 8",
    created_at: "2026-11-20T10:00:00Z",
    last_used_at: null,
    expires_at: "2026-12-20T10:00:00Z",
    current_session: false,
    ...overrides,
  };
}

describe("describeNativeDeviceLabel", () => {
  it.each([
    ["Android: Pixel 8", { platform: "Android", name: "Pixel 8", model: true }],
    ["Android", { platform: "Android", name: "Android", model: false }],
    [
      "Kitchen tablet",
      { platform: null, name: "Kitchen tablet", model: false },
    ],
    [
      "  Android:   SM-S921B ",
      { platform: "Android", name: "SM-S921B", model: true },
    ],
  ])("reads %s", (label, expected) => {
    expect(describeNativeDeviceLabel(label)).toEqual(expected);
  });
});

describe("buildDeviceRows", () => {
  it("joins a Connect registration and its device tokens on the device id", () => {
    const rows = buildDeviceRows({
      connectDevices: [connect({ active: true })],
      nativeTokens: [
        token({ id: 1, last_used_at: "2026-11-29T09:59:30Z" }),
        token({ id: 2, created_at: "2026-11-25T10:00:00Z" }),
      ],
      currentDeviceId: "listen:other",
      now: NOW,
    });

    expect(rows).toEqual([
      {
        id: "listen:phone-0001",
        name: "Pixel 8",
        meta: "Android app · Android",
        lastSeenAt: "2026-11-29T09:59:30Z",
        current: false,
        connect: { deviceId: "listen:phone-0001", active: true },
        nativeTokenIds: [1, 2],
      },
    ]);
  });

  it("keeps devices that have only a token or only a Connect registration", () => {
    const rows = buildDeviceRows({
      connectDevices: [
        connect({
          device_id: "listen:desktop",
          device_label: "Crate Desktop",
          device_type: "desktop",
          app_platform: "listen-tauri",
          active: true,
        }),
      ],
      nativeTokens: [
        token({
          id: 9,
          device_id: "c0ffee00-1111-2222",
          label: "Android",
          created_at: "2026-11-28T10:00:00Z",
        }),
      ],
      currentDeviceId: null,
      now: NOW,
    });

    expect(rows.map((row) => [row.name, row.meta, row.nativeTokenIds])).toEqual(
      [
        ["Crate Desktop", "Desktop app · Desktop", []],
        ["Android", "Android", [9]],
      ],
    );
    // A token never used still shows when it was minted.
    expect(rows[1]?.lastSeenAt).toBe("2026-11-28T10:00:00Z");
    expect(rows[1]?.connect).toBeNull();
  });

  it("drops idle Connect-only devices but keeps idle devices with a token", () => {
    const stale = "2026-11-01T10:00:00Z";
    const rows = buildDeviceRows({
      connectDevices: [
        connect({ device_id: "listen:idle-ipad", last_seen_at: stale }),
        connect({ device_id: "listen:idle-phone", last_seen_at: stale }),
      ],
      nativeTokens: [token({ device_id: "listen-idle-phone" })],
      currentDeviceId: null,
      now: NOW,
    });

    expect(rows.map((row) => row.id)).toEqual(["listen:idle-phone"]);
  });

  it("marks this device by its Connect id, its token id or the current session", () => {
    const byConnect = buildDeviceRows({
      connectDevices: [connect({ last_seen_at: "2026-10-01T10:00:00Z" })],
      nativeTokens: [],
      currentDeviceId: "listen:phone-0001",
      now: NOW,
    });
    expect(byConnect[0]?.current).toBe(true);

    const byToken = buildDeviceRows({
      connectDevices: [],
      nativeTokens: [token()],
      currentDeviceId: "listen:phone-0001",
      now: NOW,
    });
    expect(byToken[0]?.current).toBe(true);

    const bySession = buildDeviceRows({
      connectDevices: [],
      nativeTokens: [
        token({ device_id: "random-native-id", current_session: true }),
      ],
      currentDeviceId: "listen:phone-0001",
      now: NOW,
    });
    expect(bySession[0]?.current).toBe(true);
  });

  it("puts this device first, then the most recent activity", () => {
    const rows = buildDeviceRows({
      connectDevices: [
        connect({
          device_id: "listen:older",
          active: true,
          last_seen_at: "2026-11-29T08:00:00Z",
        }),
        connect({
          device_id: "listen:newer",
          active: true,
          last_seen_at: "2026-11-29T09:00:00Z",
        }),
        connect({
          device_id: "listen:me",
          active: true,
          last_seen_at: "2026-11-29T07:00:00Z",
        }),
      ],
      nativeTokens: [],
      currentDeviceId: "listen:me",
      now: NOW,
    });

    expect(rows.map((row) => row.id)).toEqual([
      "listen:me",
      "listen:newer",
      "listen:older",
    ]);
  });
});
