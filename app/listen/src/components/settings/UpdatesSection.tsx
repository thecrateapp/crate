import { useEffect, useState } from "react";

import { useAppUpdate } from "@/hooks/use-app-update";
import { checkForAppUpdate, installAppUpdate } from "@/lib/app-update";
import { getAppVersion, loadAppVersion } from "@/lib/app-version";
import { openExternalUrl } from "@/lib/external-links";

import { UpdatesSettingsView } from "./UpdatesSettingsView";

export const APP_RELEASES_URL =
  "https://github.com/thecrateapp/crate/releases/latest";

export function UpdatesSection() {
  const state = useAppUpdate();
  const [installedVersion, setInstalledVersion] = useState(getAppVersion);

  useEffect(() => {
    void loadAppVersion().then(setInstalledVersion);
  }, []);

  useEffect(() => {
    if (state.supported && state.status === "idle") void checkForAppUpdate();
  }, [state.supported, state.status]);

  if (!state.supported) return null;

  return (
    <UpdatesSettingsView
      installedVersion={installedVersion}
      status={state.status}
      version={state.version}
      progress={state.progress}
      inPlace={state.inPlace}
      onCheck={() => void checkForAppUpdate()}
      onInstall={() => void installAppUpdate()}
      onOpenReleases={() =>
        void openExternalUrl(APP_RELEASES_URL).catch(() => undefined)
      }
    />
  );
}
