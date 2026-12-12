import { useLayoutEffect } from "react";
import { isNativePlayerAvailable } from "@/lib/native-playback-engine";

/** Local native telemetry has no authority over Cast, Connect or web playback. */
export function useNativeMixAvailability({
  castActive,
  remoteActive,
  setAvailable,
}: {
  castActive: boolean;
  remoteActive: boolean;
  setAvailable: (available: boolean) => void;
}): boolean {
  // Whether the native engine plays is fixed for the whole session.
  const available = isNativePlayerAvailable() && !castActive && !remoteActive;
  useLayoutEffect(() => {
    setAvailable(available);
  }, [available, setAvailable]);
  return available;
}
