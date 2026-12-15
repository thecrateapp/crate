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

type CapabilitiesResponse = {
  smart_mix: {
    available: boolean;
    planner_version: string | null;
    planner_versions?: string[];
    listen_planner_version?: string | null;
    android_native_crossfade: boolean;
    android_beatmatch: boolean;
    android_bass_handoff?: boolean;
    android_long_beatmatch?: boolean;
    // Platform-neutral names; older servers only send the android_* ones.
    native_beatmatch?: boolean;
    native_bass_handoff?: boolean;
  };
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
        // The server allows a mode; the native engine must also support it.
        const engine = nativeCapabilities();
        setNativeSmartMixCapabilities({
          available: smartMix.available,
          plannerVersion: smartMix.planner_version,
          plannerVersions: smartMix.planner_versions ?? [],
          listenPlannerVersion: smartMix.listen_planner_version ?? null,
          nativeCrossfade:
            smartMix.android_native_crossfade === true && engine.crossfade,
          nativeBeatmatch:
            (smartMix.native_beatmatch ?? smartMix.android_beatmatch) ===
              true && engine.beatmatch,
          nativeBassHandoff:
            (smartMix.native_bass_handoff ?? smartMix.android_bass_handoff) ===
              true && engine.bassHandoff,
          nativeLongBeatmatch:
            smartMix.android_long_beatmatch === true && engine.beatmatch,
        });
      })
      .catch(() => {
        if (!active) return;
        setNativeSmartMixCapabilities({
          available: false,
          plannerVersion: null,
          plannerVersions: [],
          listenPlannerVersion: null,
          nativeCrossfade: false,
          nativeBeatmatch: false,
          nativeBassHandoff: false,
          nativeLongBeatmatch: false,
        });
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
