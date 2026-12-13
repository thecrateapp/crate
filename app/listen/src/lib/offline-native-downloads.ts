import { Capacitor, registerPlugin } from "@capacitor/core";

import { isIosNative } from "@/lib/capacitor-runtime";
import { isTauriRuntime } from "@/lib/platform";

/**
 * iOS background offline downloads (`CrateOfflineDownloadsPlugin`). The native side downloads
 * through a background URLSession that keeps running while the app is suspended or killed, and
 * keys every download so a result that finished while JS was not running is claimed later
 * without a second transfer. Android, web and Tauri keep their own transfer paths.
 *
 * Headers, Authorization included, travel only in the native request, as with
 * `Filesystem.downloadFile`; the plugin never persists them.
 */
export interface NativeBackgroundDownload {
  key: string;
  url: string;
  headers: Record<string, string>;
  expectedBytes: number;
}

export type NativeBackgroundDownloadFailure =
  | "unauthorized"
  | "forbidden"
  | "not_found"
  | "server_error"
  | "http_error"
  | "integrity"
  | "network"
  | "cancelled"
  | "storage"
  | "interrupted"
  | "superseded"
  | "invalid_request"
  | "detached";

export interface NativeBackgroundDownloadRecord {
  key: string;
  state: "running" | "completed" | "failed";
  size?: number;
  failure?: NativeBackgroundDownloadFailure;
  status?: number;
}

interface CrateOfflineDownloadsPlugin {
  enqueue(options: {
    downloads: NativeBackgroundDownload[];
  }): Promise<{ accepted: number }>;
  download(
    options: NativeBackgroundDownload & { path: string },
  ): Promise<{ path: string; size: number }>;
  detach(options: { key: string }): Promise<void>;
  cancel(options: { keys?: string[] }): Promise<{ cancelled: number }>;
  getDownloads(): Promise<{ downloads: NativeBackgroundDownloadRecord[] }>;
}

const PLUGIN_NAME = "CrateOfflineDownloads";

/**
 * A background session waits for connectivity for days, so JS stops waiting when the device
 * goes offline or after this long. The native download keeps going and the next sync claims it.
 */
export const NATIVE_DOWNLOAD_DETACH_MS = 30 * 60 * 1000;

let plugin: CrateOfflineDownloadsPlugin | null = null;

function getPlugin(): CrateOfflineDownloadsPlugin {
  plugin ??= registerPlugin<CrateOfflineDownloadsPlugin>(PLUGIN_NAME);
  return plugin;
}

/** True on the iOS shell when its native side ships the plugin. */
export function nativeBackgroundDownloadsAvailable(): boolean {
  return (
    isIosNative && !isTauriRuntime && Capacitor.isPluginAvailable(PLUGIN_NAME)
  );
}

export class NativeBackgroundDownloadError extends Error {
  readonly code: NativeBackgroundDownloadFailure;

  constructor(code: NativeBackgroundDownloadFailure) {
    super(`Offline download failed (${code})`);
    this.name = "NativeBackgroundDownloadError";
    this.code = code;
  }
}

function abortError(): Error {
  const error = new Error("Offline transfer cancelled");
  error.name = "AbortError";
  return error;
}

function downloadError(error: unknown): Error {
  const code =
    error && typeof error === "object" && "code" in error
      ? String(error.code)
      : "network";
  // A native cancellation (abort, profile clear, revoked session) is a cancelled transfer, not a
  // failed item.
  if (code === "cancelled") return abortError();
  return new NativeBackgroundDownloadError(
    code as NativeBackgroundDownloadFailure,
  );
}

/** Starts every download of a sync, so they all keep going while the app is suspended. */
export async function enqueueNativeBackgroundDownloads(
  downloads: NativeBackgroundDownload[],
): Promise<void> {
  if (!downloads.length) return;
  await getPlugin().enqueue({ downloads });
}

/**
 * Resolves once `path` (relative to `Directory.Data`) holds the downloaded, size-checked file.
 * Aborting cancels the native download and removes its partial data. Going offline, or waiting
 * longer than `NATIVE_DOWNLOAD_DETACH_MS`, rejects with `detached` and leaves the native download
 * running for the next sync to claim.
 */
export async function downloadWithNativeBackgroundSession(
  download: NativeBackgroundDownload & { path: string },
  signal?: AbortSignal,
): Promise<{ path: string; size: number }> {
  if (signal?.aborted) throw abortError();
  const cleanups: Array<() => void> = [];
  const interrupted = new Promise<never>((_, reject) => {
    const onAbort = () => {
      void cancelNativeBackgroundDownloads([download.key]).catch(
        () => undefined,
      );
      reject(abortError());
    };
    const detach = () => {
      void getPlugin()
        .detach({ key: download.key })
        .catch(() => undefined);
      reject(new NativeBackgroundDownloadError("detached"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
    cleanups.push(() => signal?.removeEventListener("abort", onAbort));
    if (typeof window !== "undefined") {
      window.addEventListener("offline", detach, { once: true });
      cleanups.push(() => window.removeEventListener("offline", detach));
    }
    const timer = setTimeout(detach, NATIVE_DOWNLOAD_DETACH_MS);
    cleanups.push(() => clearTimeout(timer));
    if (typeof navigator !== "undefined" && navigator.onLine === false) {
      detach();
    }
  });
  try {
    return await Promise.race([
      getPlugin()
        .download(download)
        .catch((error: unknown) => {
          throw downloadError(error);
        }),
      interrupted,
    ]);
  } finally {
    cleanups.forEach((cleanup) => cleanup());
  }
}

/** Cancels `keys`, or every background download when omitted (sign-out, clear all). */
export async function cancelNativeBackgroundDownloads(
  keys?: string[],
): Promise<void> {
  if (keys && !keys.length) return;
  await getPlugin().cancel(keys ? { keys } : {});
}

/** Cancels the background downloads of one offline profile (clear, revoked session). */
export async function cancelNativeBackgroundDownloadsForProfile(
  profileKey: string,
): Promise<void> {
  const prefix = `${profileKey}|`;
  const keys = (await getNativeBackgroundDownloads())
    .map(({ key }) => key)
    .filter((key) => key.startsWith(prefix));
  await cancelNativeBackgroundDownloads(keys);
}

export async function getNativeBackgroundDownloads(): Promise<
  NativeBackgroundDownloadRecord[]
> {
  return (await getPlugin().getDownloads()).downloads;
}
