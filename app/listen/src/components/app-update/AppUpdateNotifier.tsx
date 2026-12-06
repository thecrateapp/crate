import { useEffect } from "react";
import { useTranslation } from "react-i18next";

import { notify } from "@crate/ui/lib/notify";

import { useAppUpdate } from "@/hooks/use-app-update";
import { checkForAppUpdate } from "@/lib/app-update";

const FIRST_CHECK_DELAY_MS = 15_000;
const CHECK_INTERVAL_MS = 6 * 60 * 60 * 1000;
const NOTICE_DURATION_MS = 12_000;

const announced = new Set<string>();

export function AppUpdateNotifier() {
  const { t } = useTranslation();
  const { supported, status, version } = useAppUpdate();

  useEffect(() => {
    if (!supported) return;
    const first = window.setTimeout(
      () => void checkForAppUpdate(),
      FIRST_CHECK_DELAY_MS,
    );
    const interval = window.setInterval(
      () => void checkForAppUpdate(),
      CHECK_INTERVAL_MS,
    );
    return () => {
      window.clearTimeout(first);
      window.clearInterval(interval);
    };
  }, [supported]);

  useEffect(() => {
    if (status !== "available" || !version || announced.has(version)) return;
    announced.add(version);
    notify.info(t("settings.updates.notice", { version }), {
      id: "app-update",
      duration: NOTICE_DURATION_MS,
    });
  }, [status, version, t]);

  return null;
}
