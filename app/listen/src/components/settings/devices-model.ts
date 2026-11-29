/**
 * Rows of the Devices settings section (D6): one row per physical device,
 * joining its Crate Connect registration (`GET /api/me/devices`) and its
 * native device tokens (`GET /api/auth/device-tokens`, Android Auto and
 * background Cast). Phones mint their token under the Connect id written in
 * the token alphabet (`nativeDeviceIdForListenDevice`), which is the join key.
 */
import {
  formatCrateAppPlatform,
  formatCrateDeviceName,
  formatCrateDeviceType,
} from "@/lib/listen-device";
import { nativeDeviceIdForListenDevice } from "@/lib/native-device-profile";

export const CONNECT_DEVICES_PATH = "/api/me/devices";
export const NATIVE_DEVICE_TOKENS_PATH = "/api/auth/device-tokens";
/** Connect-only devices drop out of the list once idle for this long. */
export const RECENT_CONNECT_DEVICE_WINDOW_MS = 5 * 60 * 1000;

export interface ConnectDevice {
  device_id: string;
  device_label?: string | null;
  device_type?: string | null;
  app_platform?: string | null;
  app_version?: string | null;
  active: boolean;
  last_seen_at?: string | null;
  updated_at?: string | null;
  created_at?: string | null;
}

export interface NativeDeviceToken {
  id: number;
  device_id: string;
  label: string;
  created_at: string;
  last_used_at?: string | null;
  expires_at: string;
  current_session?: boolean;
}

export interface DeviceRow {
  /** Stable row key: the Connect device id, else the token device id. */
  id: string;
  name: string;
  meta: string | null;
  /** Latest Connect presence or token use, else the token's creation. */
  lastSeenAt: string | null;
  current: boolean;
  /** The Connect registration, when the device has one. */
  connect: { deviceId: string; active: boolean } | null;
  /** Native device tokens (Android Auto and Cast) of this device. */
  nativeTokenIds: number[];
}

/**
 * Phones name their token "<platform>: <model>" ("Android: Pixel 8"). A
 * label without a model ("Android") is both the name and the platform.
 */
export function describeNativeDeviceLabel(label: string): {
  name: string;
  platform: string | null;
  model: boolean;
} {
  const trimmed = label.trim();
  const [, platform, model] = /^([^:]{1,32}):\s*(\S.*)$/.exec(trimmed) ?? [];
  if (platform && model) {
    return { platform: platform.trim(), name: model.trim(), model: true };
  }
  if (/^(android|ios)$/i.test(trimmed)) {
    return { platform: trimmed, name: trimmed, model: false };
  }
  return { platform: null, name: trimmed, model: false };
}

function timestamp(value: string | null | undefined): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function latest(values: (string | null | undefined)[]): string | null {
  let best: { value: string; at: number } | null = null;
  for (const value of values) {
    const at = timestamp(value);
    if (value && at !== null && (!best || at > best.at)) best = { value, at };
  }
  return best?.value ?? null;
}

function connectMeta(device: ConnectDevice): string | null {
  const parts = [
    formatCrateAppPlatform(device.app_platform),
    formatCrateDeviceType(device.device_type),
  ].filter((part): part is string => Boolean(part));
  const unique = [...new Set(parts)];
  return unique.length ? unique.join(" · ") : null;
}

function connectSeenAt(device: ConnectDevice): string | null {
  return device.last_seen_at || device.updated_at || device.created_at || null;
}

function isRecentConnectDevice(device: ConnectDevice, now: number): boolean {
  if (device.active) return true;
  const seenAt = timestamp(connectSeenAt(device));
  return seenAt !== null && now - seenAt <= RECENT_CONNECT_DEVICE_WINDOW_MS;
}

/**
 * Joins both lists into one row per device, newest activity first with this
 * device on top. Devices that only have a token, or only a Connect
 * registration, keep their own row. A Connect-only device appears while it is
 * active or seen in the last five minutes, as the Connect list always did.
 */
export function buildDeviceRows({
  connectDevices,
  nativeTokens,
  currentDeviceId,
  now = Date.now(),
}: {
  connectDevices: readonly ConnectDevice[];
  nativeTokens: readonly NativeDeviceToken[];
  currentDeviceId: string | null;
  now?: number;
}): DeviceRow[] {
  const tokensByDevice = new Map<string, NativeDeviceToken[]>();
  for (const token of nativeTokens) {
    const tokens = tokensByDevice.get(token.device_id) ?? [];
    tokens.push(token);
    tokensByDevice.set(token.device_id, tokens);
  }
  const currentNativeId = nativeDeviceIdForListenDevice(currentDeviceId);
  const rows: DeviceRow[] = [];

  for (const device of connectDevices) {
    const nativeId = nativeDeviceIdForListenDevice(device.device_id);
    const tokens = (nativeId && tokensByDevice.get(nativeId)) || [];
    if (nativeId) tokensByDevice.delete(nativeId);
    const current = device.device_id === currentDeviceId;
    if (!tokens.length && !current && !isRecentConnectDevice(device, now)) {
      continue;
    }
    const native = tokens[0]
      ? describeNativeDeviceLabel(tokens[0].label)
      : null;
    rows.push({
      id: device.device_id,
      name: native?.model ? native.name : formatCrateDeviceName(device),
      meta: connectMeta(device) ?? native?.platform ?? null,
      lastSeenAt: latest([
        connectSeenAt(device),
        ...tokens.map((token) => token.last_used_at),
      ]),
      current:
        current || tokens.some((token) => Boolean(token.current_session)),
      connect: { deviceId: device.device_id, active: device.active },
      nativeTokenIds: tokens.map((token) => token.id),
    });
  }

  for (const [deviceId, tokens] of tokensByDevice) {
    const native = describeNativeDeviceLabel(tokens[0]?.label ?? deviceId);
    rows.push({
      id: deviceId,
      name: native.name,
      meta: native.platform,
      lastSeenAt:
        latest(tokens.map((token) => token.last_used_at)) ??
        latest(tokens.map((token) => token.created_at)),
      current:
        deviceId === currentNativeId ||
        tokens.some((token) => Boolean(token.current_session)),
      connect: null,
      nativeTokenIds: tokens.map((token) => token.id),
    });
  }

  return rows.sort((a, b) => {
    if (a.current !== b.current) return a.current ? -1 : 1;
    return (timestamp(b.lastSeenAt) ?? 0) - (timestamp(a.lastSeenAt) ?? 0);
  });
}
