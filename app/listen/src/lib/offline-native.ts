import { registerPlugin } from "@capacitor/core";
import { Directory, Filesystem } from "@capacitor/filesystem";
import { isTauriRuntime } from "@/lib/platform";

export interface NativeOfflineAssetExpectation {
  path: string;
  expectedBytes?: number | null;
}

export interface NativeOfflineAssetVerification {
  path: string;
  exists: boolean;
  size: number;
  valid: boolean;
}

interface NativeOfflineIntegrityPlugin {
  excludeFromBackup(options: { path: string }): Promise<{ excluded: boolean }>;
  verifyAssets(options: {
    assets: NativeOfflineAssetExpectation[];
  }): Promise<{ assets: NativeOfflineAssetVerification[] }>;
}

export async function excludeNativeOfflineAssetFromBackup(
  path: string,
): Promise<void> {
  const result = await getNativeOfflineIntegrity().excludeFromBackup({ path });
  if (!result.excluded) {
    throw new Error("Offline asset could not be excluded from device backup");
  }
}

let nativeOfflineIntegrity: NativeOfflineIntegrityPlugin | null = null;
const NATIVE_INTEGRITY_BATCH_SIZE = 500;
const FILESYSTEM_VERIFY_CONCURRENCY = 8;
const FILESYSTEM_VERIFICATION_SLOTS = createSemaphore(
  FILESYSTEM_VERIFY_CONCURRENCY,
);
const NATIVE_BATCH_VERIFICATION_SLOTS = createSemaphore(2);

function createSemaphore(limit: number): {
  run<T>(operation: () => Promise<T>): Promise<T>;
} {
  let active = 0;
  const waiters: Array<() => void> = [];
  return {
    async run<T>(operation: () => Promise<T>): Promise<T> {
      if (active >= limit) {
        await new Promise<void>((resolve) => waiters.push(resolve));
      } else {
        active += 1;
      }
      try {
        return await operation();
      } finally {
        const next = waiters.shift();
        if (next) next();
        else active -= 1;
      }
    },
  };
}

function getNativeOfflineIntegrity(): NativeOfflineIntegrityPlugin {
  nativeOfflineIntegrity ??= registerPlugin<NativeOfflineIntegrityPlugin>(
    "CrateOfflineIntegrity",
  );
  return nativeOfflineIntegrity;
}

async function verifyWithFilesystem(
  assets: NativeOfflineAssetExpectation[],
): Promise<NativeOfflineAssetVerification[]> {
  const results = new Array<NativeOfflineAssetVerification>(assets.length);
  let nextIndex = 0;
  const verifyNext = async () => {
    while (nextIndex < assets.length) {
      const index = nextIndex;
      nextIndex += 1;
      const { path, expectedBytes } = assets[index]!;
      results[index] = await FILESYSTEM_VERIFICATION_SLOTS.run(async () => {
        try {
          const stat = await Filesystem.stat({
            path,
            directory: Directory.Data,
          });
          const size = Math.max(0, Number(stat.size || 0));
          const expected = Math.max(0, Number(expectedBytes || 0));
          // A 0-byte file is never a legitimately cached asset. A size
          // mismatch means the transfer stopped before its durable commit.
          // Verification only reports: removeNativeOfflineAssetFiles deletes
          // the file once its index entry has been pruned.
          const valid = size > 0 && (expected === 0 || size === expected);
          return { path, exists: true, size, valid };
        } catch {
          return { path, exists: false, size: 0, valid: false };
        }
      });
    }
  };
  await Promise.all(
    Array.from(
      {
        length: Math.min(FILESYSTEM_VERIFY_CONCURRENCY, assets.length),
      },
      verifyNext,
    ),
  );
  return results;
}

async function verifyNativeOfflineAssetBatch(
  assets: NativeOfflineAssetExpectation[],
): Promise<NativeOfflineAssetVerification[]> {
  if (isTauriRuntime) {
    if (window.__crateTauriInvoke) {
      const profileKeys = new Set(
        assets.map(({ path }) => path.split("/")[1]).filter(Boolean),
      );
      if (profileKeys.size === 1) {
        const profileKey = [...profileKeys][0]!;
        try {
          const response = await window.__crateTauriInvoke<
            NativeOfflineAssetVerification[]
          >("verify_offline_media_assets", { profileKey, assets });
          if (response.length === assets.length) return response;
        } catch {
          // Older desktop shells fall back to the scoped filesystem adapter.
        }
      }
    }
    return verifyWithFilesystem(assets);
  }
  try {
    const response = await NATIVE_BATCH_VERIFICATION_SLOTS.run(() =>
      getNativeOfflineIntegrity().verifyAssets({ assets }),
    );
    if (response.assets.length === assets.length) return response.assets;
  } catch {
    // Older native shells fall back until the bridge upgrade is installed.
  }
  return verifyWithFilesystem(assets);
}

/** Deletes files whose index entries were pruned. Missing files are ignored. */
export async function removeNativeOfflineAssetFiles(
  paths: Iterable<string>,
): Promise<void> {
  await Promise.all(
    [...new Set(paths)].map((path) =>
      FILESYSTEM_VERIFICATION_SLOTS.run(() =>
        Filesystem.deleteFile({ path, directory: Directory.Data }).catch(
          () => undefined,
        ),
      ),
    ),
  );
}

export async function verifyNativeOfflineAssets(
  assets: NativeOfflineAssetExpectation[],
): Promise<NativeOfflineAssetVerification[]> {
  if (!assets.length) return [];
  const batches: NativeOfflineAssetExpectation[][] = [];
  for (
    let index = 0;
    index < assets.length;
    index += NATIVE_INTEGRITY_BATCH_SIZE
  ) {
    batches.push(assets.slice(index, index + NATIVE_INTEGRITY_BATCH_SIZE));
  }
  const results = await Promise.all(batches.map(verifyNativeOfflineAssetBatch));
  return results.flat();
}
