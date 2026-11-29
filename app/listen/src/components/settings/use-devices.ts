import { useEffect, useMemo, useRef, useState } from "react";

import { useAuth } from "@/contexts/AuthContext";
import { api, ApiError } from "@/lib/api";
import { getListenDeviceId } from "@/lib/listen-device";
import { reprovisionNativeDeviceProfile } from "@/lib/native-device-profile";
import { SERVER_STORE_EVENT } from "@/lib/server-store";

import {
  buildDeviceRows,
  CONNECT_DEVICES_PATH,
  NATIVE_DEVICE_TOKENS_PATH,
  type ConnectDevice,
  type DeviceRow,
  type NativeDeviceToken,
} from "./devices-model";

export type DeviceRevokeResult = "revoked" | "reset" | "failed";

interface DeviceLists {
  connect: ConnectDevice[];
  native: NativeDeviceToken[];
}

function isMissingRoute(error: unknown): boolean {
  return error instanceof ApiError && [404, 405].includes(error.status);
}

function isGone(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

/**
 * The Devices section data: Crate Connect registrations (when the feature is
 * released) and native device tokens, joined into one row per device.
 * A server older than the device tokens lists Connect devices only.
 */
export function useDevices({ connectEnabled }: { connectEnabled: boolean }) {
  const { user } = useAuth();
  const currentDeviceId = useMemo(() => getListenDeviceId(), []);
  const [lists, setLists] = useState<DeviceLists>({ connect: [], native: [] });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [readAttempt, setReadAttempt] = useState(0);
  const [revokingId, setRevokingId] = useState<string | null>(null);
  const requestIdRef = useRef(0);

  useEffect(() => {
    const reload = () => setReadAttempt((value) => value + 1);
    window.addEventListener(SERVER_STORE_EVENT, reload);
    return () => window.removeEventListener(SERVER_STORE_EVENT, reload);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const requestId = ++requestIdRef.current;
    const options = { signal: controller.signal };
    setLoading(true);
    setError(false);
    const connectRead: Promise<ConnectDevice[]> = connectEnabled
      ? api<{ devices: ConnectDevice[] }>(
          CONNECT_DEVICES_PATH,
          "GET",
          undefined,
          options,
        ).then((response) => response.devices ?? [])
      : Promise.resolve([]);
    const nativeRead = api<NativeDeviceToken[]>(
      NATIVE_DEVICE_TOKENS_PATH,
      "GET",
      undefined,
      options,
    ).catch((reason: unknown) => {
      if (isMissingRoute(reason)) return [];
      throw reason;
    });
    void Promise.allSettled([connectRead, nativeRead]).then(
      ([connect, native]) => {
        if (requestId !== requestIdRef.current || controller.signal.aborted) {
          return;
        }
        const failures = [connect, native].filter(
          (result): result is PromiseRejectedResult =>
            result.status === "rejected" && !isAbort(result.reason),
        );
        // Keep what the other read (or an earlier read) returned.
        setLists((current) => ({
          connect:
            connect.status === "fulfilled" ? connect.value : current.connect,
          native: native.status === "fulfilled" ? native.value : current.native,
        }));
        setError(failures.length > 0);
        setLoading(false);
      },
    );
    return () => controller.abort();
  }, [connectEnabled, readAttempt, user?.id]);

  const rows = useMemo(
    () =>
      buildDeviceRows({
        connectDevices: lists.connect,
        nativeTokens: lists.native,
        currentDeviceId,
      }),
    [lists, currentDeviceId],
  );

  /**
   * Another device loses its Connect registration and every device token.
   * This device keeps its Connect registration (the running app owns it) and
   * gets fresh device tokens instead: its access keys are reset.
   */
  async function revoke(row: DeviceRow): Promise<DeviceRevokeResult> {
    setRevokingId(row.id);
    try {
      await Promise.all(
        row.nativeTokenIds.map((tokenId) =>
          api(`${NATIVE_DEVICE_TOKENS_PATH}/${tokenId}`, "DELETE").catch(
            (reason: unknown) => {
              if (!isGone(reason)) throw reason;
            },
          ),
        ),
      );
      if (row.current) {
        for (const tokenId of row.nativeTokenIds) {
          await reprovisionNativeDeviceProfile(tokenId);
        }
        setReadAttempt((value) => value + 1);
        return "reset";
      }
      if (row.connect && connectEnabled) {
        await api(
          `${CONNECT_DEVICES_PATH}/${encodeURIComponent(row.connect.deviceId)}`,
          "DELETE",
        ).catch((reason: unknown) => {
          if (!isGone(reason)) throw reason;
        });
      }
      setLists((current) => ({
        connect: current.connect.filter(
          (device) => device.device_id !== row.connect?.deviceId,
        ),
        native: current.native.filter(
          (token) => !row.nativeTokenIds.includes(token.id),
        ),
      }));
      return "revoked";
    } catch {
      setReadAttempt((value) => value + 1);
      return "failed";
    } finally {
      setRevokingId(null);
    }
  }

  return {
    rows,
    loading,
    error,
    revokingId,
    retry: () => setReadAttempt((value) => value + 1),
    revoke,
  };
}
