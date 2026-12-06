import { useTranslation } from "react-i18next";

import { Section, ToggleRow } from "./SettingsPrimitives";

export function PrivacySettingsView({
  crashReports,
  onCrashReportsChange,
}: {
  crashReports: boolean;
  onCrashReportsChange: (enabled: boolean) => void;
}) {
  const { t } = useTranslation();

  return (
    <Section
      title={t("settings.privacy.title")}
      description={t("settings.privacy.description")}
    >
      <ToggleRow
        label={t("settings.privacy.crashReports")}
        description={t("settings.privacy.crashReportsDescription")}
        checked={crashReports}
        onChange={onCrashReportsChange}
      />
    </Section>
  );
}
