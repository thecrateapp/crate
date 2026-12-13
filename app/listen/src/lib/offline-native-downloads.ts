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
  | "invalid_request";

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
  cancel(options: { keys?: string[] }): Promise<{ cancelled: number }>;
  getDownloads(): Promise<{ downloads: NativeBackgroundDownloadRecord[] }>;
}

const PLUGIN_NAME = "CrateOfflineDownloads";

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
 * Aborting cancels the native download and removes its partial data.
 */
export async function downloadWithNativeBackgroundSession(
  download: NativeBackgroundDownload & { path: string },
  signal?: AbortSignal,
): Promise<{ path: string; size: number }> {
  if (signal?.aborted) throw abortError();
  let onAbort: (() => void) | null = null;
  const aborted = new Promise<never>((_, reject) => {
    onAbort = () => {
      void cancelNativeBackgroundDownloads([download.key]).catch(
        () => undefined,
      );
      reject(abortError());
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
  try {
    return await Promise.race([
      getPlugin()
        .download(download)
        .catch((error: unknown) => {
          throw downloadError(error);
        }),
      aborted,
    ]);
  } finally {
    if (onAbort) signal?.removeEventListener("abort", onAbort);
  }
}

/** Cancels `keys`, or every background download when omitted (sign-out, clear all). */
export async function cancelNativeBackgroundDownloads(
  keys?: string[],
): Promise<void> {
  if (keys && !keys.length) return;
  await getPlugin().cancel(keys ? { keys } : {});
}

export async function getNativeBackgroundDownloads(): Promise<
  NativeBackgroundDownloadRecord[]
> {
  return (await getPlugin().getDownloads()).downloads;
}
