import { useTranslation } from "react-i18next";
import { SettingsPageView, SETTINGS_TABS } from "./SettingsPageView";
import { useTabParam } from "@/hooks/use-tab-param";
import { DevicesSection } from "@/components/settings/DevicesSection";

import { AccessTokensSection } from "@/components/settings/AccessTokensSection";
import { AccountSection } from "@/components/settings/AccountSection";
import { BandcampSection } from "@/components/settings/BandcampSection";
import { LanguageSection } from "@/components/settings/LanguageSection";
import { OpenSubsonicCredentialsSection } from "@/components/settings/OpenSubsonicCredentialsSection";
import { OfflineSection } from "@/components/settings/OfflineSection";
import { PlaybackSection } from "@/components/settings/PlaybackSection";
import { ScrobbleSection } from "@/components/settings/ScrobbleSection";
import { ShowsLocationSection } from "@/components/settings/ShowsLocationSection";
import { SleepTimerSection } from "@/components/settings/SleepTimerSection";
import { ServersSection } from "@/components/settings/ServersSection";
import { InterfacePreferencesSection } from "@/components/settings/InterfacePreferencesSection";
import { PrivacySection } from "@/components/settings/PrivacySection";
import { UpdatesSection } from "@/components/settings/UpdatesSection";

export function Settings() {
  const { i18n } = useTranslation();

  const [tab, setTab] = useTabParam(SETTINGS_TABS, "preferences");

  return (
    <SettingsPageView
      value={tab}
      onValueChange={setTab}
      panels={{
        preferences: (
          <>
            <InterfacePreferencesSection ruled={false} />
            <LanguageSection i18n={i18n} />
            <ShowsLocationSection />
            <UpdatesSection />
            <PrivacySection />
          </>
        ),
        playback: (
          <>
            <PlaybackSection ruled={false} />
            <SleepTimerSection />
          </>
        ),
        account: <AccountSection ruled={false} />,
        connections: (
          <>
            {/* Devices renders with or without Crate Connect (D6), so it
                is always the unruled first section of Connections. */}
            <DevicesSection ruled={false} />
            <OpenSubsonicCredentialsSection />
            <AccessTokensSection />
            <ScrobbleSection />
            <BandcampSection />
            <ServersSection />
          </>
        ),
        offline: <OfflineSection ruled={false} />,
      }}
    />
  );
}
