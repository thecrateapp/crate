import { usesNativeFilesystem } from "@/lib/platform";

let pending: Promise<boolean | null> | null = null;

async function askForPersistence(): Promise<boolean | null> {
  const storage = typeof navigator === "undefined" ? null : navigator.storage;
  if (!storage?.persist) return null;
  try {
    if (await storage.persisted?.()) return true;
    return await storage.persist();
  } catch {
    return false;
  }
}

/**
 * Asks the browser to keep offline copies out of automatic eviction (Safari
 * otherwise clears script-written storage after weeks without use). Runs once
 * per page; native shells keep their own files and skip it. `onDenied` runs
 * only for the call that learns the request was refused, so the UI warns once.
 * Resolves true/false, or null where the API does not apply.
 */
export function requestPersistentOfflineStorage(
  onDenied?: () => void,
): Promise<boolean | null> {
  if (usesNativeFilesystem) return Promise.resolve(null);
  if (pending) return pending;
  pending = askForPersistence().then((granted) => {
    if (granted === false) onDenied?.();
    return granted;
  });
  return pending;
}

export function resetOfflineStoragePersistenceForTests(): void {
  pending = null;
}
