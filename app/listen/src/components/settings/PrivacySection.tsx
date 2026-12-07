import { useState } from "react";

import {
  crashReportsEnabled,
  setCrashReportsEnabled,
} from "../../../../shared/web/sentry";

import { PrivacySettingsView } from "./PrivacySettingsView";

export function PrivacySection() {
  const [crashReports, setCrashReports] = useState(() => crashReportsEnabled());

  return (
    <PrivacySettingsView
      crashReports={crashReports}
      onCrashReportsChange={(enabled) => {
        setCrashReportsEnabled(enabled);
        setCrashReports(enabled);
      }}
    />
  );
}
