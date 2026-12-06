import { useTranslation } from "react-i18next";

import { Button } from "@crate/ui/shadcn/button";

import type { AppUpdateStatus } from "@/lib/app-update";

import { Section } from "./SettingsPrimitives";

export function UpdatesSettingsView({
  installedVersion,
  status,
  version,
  progress,
  inPlace,
  onCheck,
  onInstall,
  onOpenReleases,
}: {
  installedVersion: string | null;
  status: AppUpdateStatus;
  version: string | null;
  progress: number | null;
  inPlace: boolean;
  onCheck: () => void;
  onInstall: () => void;
  onOpenReleases: () => void;
}) {
  const { t } = useTranslation();
  const busy = status === "checking" || status === "downloading";
  const available =
    (status === "available" || status === "permission") && version !== null;

  let message: string | null = null;
  if (status === "checking") message = t("settings.updates.checking");
  else if (status === "upToDate") message = t("settings.updates.upToDate");
  else if (status === "error") message = t("settings.updates.error");
  else if (status === "permission") {
    message = t("settings.updates.permission");
  } else if (status === "downloading") {
    message =
      progress === null
        ? t("settings.updates.downloading", { version })
        : t("settings.updates.downloadingProgress", {
            version,
            percent: Math.round(progress * 100),
          });
  } else if (available) {
    message = t(
      inPlace
        ? "settings.updates.available"
        : "settings.updates.availableManual",
      { version },
    );
  }

  return (
    <Section
      title={t("settings.updates.title")}
      description={t("settings.updates.description")}
    >
      {installedVersion ? (
        <p className="text-caption text-text-muted">
          {t("settings.updates.installed", { version: installedVersion })}
        </p>
      ) : null}
      {message ? (
        <p className="text-caption text-text-muted" role="status">
          {message}
        </p>
      ) : null}
      {available && inPlace ? (
        <Button type="button" onClick={onInstall}>
          {t("settings.updates.install")}
        </Button>
      ) : available ? (
        <Button type="button" onClick={onOpenReleases}>
          {t("settings.updates.openReleases")}
        </Button>
      ) : (
        <Button type="button" disabled={busy} onClick={onCheck}>
          {t("settings.updates.check")}
        </Button>
      )}
    </Section>
  );
}
