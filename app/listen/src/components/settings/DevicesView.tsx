import { useTranslation } from "react-i18next";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { EntityRow } from "@crate/ui/domain/entity/EntityRow";
import { EmptyState, ErrorState, LoadingState } from "@crate/ui/domain/states";
import { Button } from "@crate/ui/shadcn/button";
import { CRATE_ICON_SIZE, MonitorSpeaker, Smartphone } from "@crate/ui/icons";
import { Section, ToggleRow } from "./SettingsPrimitives";

export interface DeviceViewItem {
  id: string;
  name: string;
  meta: string | null;
  /** Formatted last activity, or null when the device never reported any. */
  lastSeen: string | null;
  current: boolean;
  /** Crate Connect registration state; null without one. */
  connect: { active: boolean } | null;
  /** Holds native device tokens (Android Auto, background Cast). */
  native: boolean;
}

export interface DevicesConnectControl {
  enabled: boolean;
  updating: boolean;
  onToggle: () => void;
}

/** The current device can only reset its tokens; another one is revoked. */
export function canRevokeDevice(device: DeviceViewItem): boolean {
  return device.current ? device.native : true;
}

export function DevicesView({
  ruled,
  devices,
  loading,
  error,
  connect,
  revokingId,
  onRetry,
  onRevoke,
}: {
  ruled?: boolean;
  devices: DeviceViewItem[];
  loading: boolean;
  error: boolean;
  /** The Crate Connect toggle; null while Connect is release-gated off. */
  connect: DevicesConnectControl | null;
  revokingId: string | null;
  onRetry: () => void;
  onRevoke: (id: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <Section
      ruled={ruled}
      title={t("settings.devices.title")}
      description={t("settings.devices.description")}
    >
      {connect ? (
        <ToggleRow
          label={t("settings.devices.connectToggle")}
          description={t("settings.devices.connectToggleDescription")}
          checked={connect.enabled}
          disabled={connect.updating}
          onChange={connect.onToggle}
        />
      ) : null}
      {error ? (
        <ErrorState
          message={t("settings.devices.toasts.loadFailed")}
          onRetry={onRetry}
          retryLabel={t("common.retry")}
        />
      ) : null}
      {loading && !devices.length ? (
        <LoadingState label={t("settings.devices.loading")} />
      ) : null}
      {!loading && !error && !devices.length ? (
        <EmptyState message={t("settings.devices.empty")} />
      ) : null}
      {devices.length ? (
        <div>
          {devices.map((device) => {
            const Icon = device.native ? Smartphone : MonitorSpeaker;
            return (
              <EntityRow
                key={device.id}
                title={device.name}
                truncate={false}
                leading={<Icon size={CRATE_ICON_SIZE.md} aria-hidden="true" />}
                titleAccessory={
                  <div className="flex flex-wrap gap-2">
                    {device.current ? (
                      <InfoBadge tone="accent">
                        {t("settings.devices.badges.thisDevice")}
                      </InfoBadge>
                    ) : null}
                    {device.connect ? (
                      <InfoBadge
                        tone={device.connect.active ? "success" : "neutral"}
                      >
                        {device.connect.active
                          ? t("settings.devices.badges.connectActive")
                          : t("settings.devices.badges.connect")}
                      </InfoBadge>
                    ) : null}
                    {device.native ? (
                      <InfoBadge>
                        {t("settings.devices.badges.native")}
                      </InfoBadge>
                    ) : null}
                  </div>
                }
                subtitle={
                  <span>
                    {device.lastSeen
                      ? t("settings.devices.lastSeen", {
                          value: device.lastSeen,
                        })
                      : t("settings.devices.neverSeen")}
                  </span>
                }
                meta={device.meta || undefined}
                trailing={
                  <Button
                    variant="danger-soft"
                    aria-label={
                      device.current
                        ? t("settings.devices.resetNamed", {
                            name: device.name,
                          })
                        : t("settings.devices.revokeNamed", {
                            name: device.name,
                          })
                    }
                    disabled={!canRevokeDevice(device)}
                    loading={revokingId === device.id}
                    onClick={() => onRevoke(device.id)}
                  >
                    {device.current
                      ? t("settings.devices.reset")
                      : t("settings.devices.revoke")}
                  </Button>
                }
              />
            );
          })}
        </div>
      ) : null}
    </Section>
  );
}
