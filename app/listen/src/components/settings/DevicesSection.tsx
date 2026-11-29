import { useEffect, useEffectEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@crate/ui/composites/ConfirmDialog";
import { notify } from "@crate/ui/lib/notify";

import { useCrateConnectEnabled } from "@/hooks/use-crate-connect-enabled";
import {
  CRATE_CONNECT_FEATURE_ENABLED,
  CRATE_CONNECT_V2_TRANSPORT_ENABLED,
  setCrateConnectEnabled,
} from "@/lib/crate-connect";
import { registerCurrentConnectDevice } from "@/lib/remote-playback-state";

import type { DeviceRow } from "./devices-model";
import { DevicesView, type DeviceViewItem } from "./DevicesView";
import { useSettingsPanelActive } from "./settings-panel-activity";
import { useDevices } from "./use-devices";

function formatSeenAt(value: string | null): string | null {
  if (!value) return null;
  const timestamp = Date.parse(value);
  return Number.isFinite(timestamp)
    ? new Date(timestamp).toLocaleString()
    : null;
}

function toViewItem(row: DeviceRow): DeviceViewItem {
  return {
    id: row.id,
    name: row.name,
    meta: row.meta,
    lastSeen: formatSeenAt(row.lastSeenAt),
    current: row.current,
    connect: row.connect ? { active: row.connect.active } : null,
    native: row.nativeTokenIds.length > 0,
  };
}

/**
 * Settings > Connections > Devices (D6): every device of the listener, with
 * its Crate Connect registration and its Android Auto and Cast access. While
 * Connect is release-gated off, only devices with that access are listed.
 */
export function DevicesSection({ ruled }: { ruled?: boolean } = {}) {
  const panelActive = useSettingsPanelActive();
  const { t } = useTranslation();
  const connectEnabled = useCrateConnectEnabled();
  const { rows, loading, error, revokingId, retry, revoke } = useDevices({
    connectEnabled: CRATE_CONNECT_FEATURE_ENABLED,
  });
  const [updatingPreference, setUpdatingPreference] = useState(false);
  const [pending, setPending] = useState<DeviceRow | null>(null);
  useEffect(() => {
    if (!panelActive) setPending(null);
  }, [panelActive]);

  const showLoadError = useEffectEvent(() => {
    notify.error(t("settings.devices.toasts.loadFailed"));
  });
  useEffect(() => {
    if (error) showLoadError();
  }, [error]);

  async function confirmRevoke(row: DeviceRow) {
    const result = await revoke(row);
    if (result === "reset") {
      notify.success(t("settings.devices.toasts.reset"));
    } else if (result === "revoked") {
      notify.success(t("settings.devices.toasts.revoked"));
    } else {
      notify.error(
        row.current
          ? t("settings.devices.toasts.resetFailed")
          : t("settings.devices.toasts.revokeFailed"),
      );
    }
  }

  async function handleToggleConnect() {
    const nextEnabled = !connectEnabled;
    setUpdatingPreference(true);
    try {
      await setCrateConnectEnabled(nextEnabled);
      if (nextEnabled && !CRATE_CONNECT_V2_TRANSPORT_ENABLED) {
        void registerCurrentConnectDevice().catch(() => {});
      }
      notify.success(
        nextEnabled
          ? t("settings.devices.toasts.connectEnabled")
          : t("settings.devices.toasts.connectDisabled"),
      );
    } catch {
      notify.error(t("settings.devices.toasts.connectUpdateFailed"));
    } finally {
      setUpdatingPreference(false);
    }
  }

  const resetting = pending?.current ?? false;
  const confirmTitle = resetting
    ? t("settings.devices.resetConfirmTitle")
    : t("settings.devices.revokeConfirmTitle");

  return (
    <>
      <DevicesView
        ruled={ruled}
        devices={rows.map(toViewItem)}
        loading={loading}
        error={error}
        connect={
          CRATE_CONNECT_FEATURE_ENABLED
            ? {
                enabled: connectEnabled,
                updating: updatingPreference,
                onToggle: () => void handleToggleConnect(),
              }
            : null
        }
        revokingId={revokingId}
        onRetry={retry}
        onRevoke={(id) => setPending(rows.find((row) => row.id === id) ?? null)}
      />
      <ConfirmDialog
        eyebrow={t("actions.confirmation.eyebrow")}
        open={panelActive && pending !== null}
        onOpenChange={(open) => {
          if (!open) setPending(null);
        }}
        onConfirm={async () => {
          if (pending) await confirmRevoke(pending);
        }}
        tone="danger"
        title={confirmTitle}
        description={
          pending
            ? resetting
              ? t("settings.devices.resetConfirmDescription")
              : t("settings.devices.revokeConfirmDescription", {
                  name: pending.name,
                })
            : undefined
        }
        confirmLabel={
          resetting ? t("settings.devices.reset") : t("settings.devices.revoke")
        }
        cancelLabel={t("common.cancel")}
        closeLabel={t("common.close")}
        ariaLabel={confirmTitle}
        backdropLabel={t("common.close")}
      />
    </>
  );
}
