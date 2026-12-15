import { useEffect } from "react";

import { AppProviders } from "@/app-shell/AppProviders";
import { TimezoneAutodetect } from "@/app-shell/TimezoneAutodetect";
import { TauriDevLogPanel } from "@/components/dev/TauriDevLogPanel";
import { Shell } from "@/components/layout/Shell";
import { ShareSheetHost } from "@/components/share/ShareSheet";
import {
  isNativePlayerAvailable,
  setNativeSmartMixCapabilities,
} from "@/lib/native-playback-engine";
import { api } from "@/lib/api";
import {
  loadNativeCapabilities,
  nativeCapabilities,
} from "@/lib/native-playback-runtime";
import {
  selectNativeSmartMixCapabilities,
  UNAVAILABLE_NATIVE_SMART_MIX,
  type SmartMixServerCapabilities,
} from "@/lib/native-smart-mix-capabilities";

type CapabilitiesResponse = {
  smart_mix: SmartMixServerCapabilities;
};

export function AuthenticatedApp() {
  useEffect(() => {
    if (!isNativePlayerAvailable()) return;

    let active = true;
    void Promise.all([
      api<CapabilitiesResponse>("/api/capabilities"),
      loadNativeCapabilities(),
    ])
      .then(([{ smart_mix: smartMix }]) => {
        if (!active) return;
        setNativeSmartMixCapabilities(
          selectNativeSmartMixCapabilities(smartMix, nativeCapabilities()),
        );
      })
      .catch(() => {
        if (!active) return;
        setNativeSmartMixCapabilities({ ...UNAVAILABLE_NATIVE_SMART_MIX });
      });

    return () => {
      active = false;
    };
  }, []);

  return (
    <AppProviders>
      <Shell />
      <ShareSheetHost />
      <TimezoneAutodetect />
      <TauriDevLogPanel />
    </AppProviders>
  );
}
