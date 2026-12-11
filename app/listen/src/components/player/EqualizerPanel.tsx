import { useState } from "react";
import { useTranslation } from "react-i18next";
import { notify } from "@crate/ui/lib/notify";

import { usePlayerActions } from "@/contexts/PlayerContext";
import { useTrackEqCurves } from "@/hooks/use-track-eq-curves";

import { useEqualizer } from "@/hooks/use-equalizer";

import { EqualizerPanelView } from "./EqualizerPanelSections";

interface EqualizerPanelProps {
  /** Shown as a header action — optional, typically the close button. */
  onClose?: () => void;
}

export function EqualizerPanel({ onClose }: EqualizerPanelProps) {
  const { t } = useTranslation();
  const eq = useEqualizer();
  const { currentTrack } = usePlayerActions();
  const inventory = useTrackEqCurves(currentTrack);
  const [saving, setSaving] = useState(false);

  const handleSaveTrack = async () => {
    setSaving(true);
    try {
      const result = await eq.saveForCurrentTrack();
      inventory.refetch?.();
      if (result) notify.success(t("player.equalizer.toasts.saved"));
      else notify.error(t("player.equalizer.toasts.cannotSave"));
    } catch (error) {
      console.error("[eq] failed to save track preset", error);
      notify.error(t("player.equalizer.toasts.saveFailed"));
    } finally {
      setSaving(false);
    }
  };

  const handleSaveAlbum = async () => {
    setSaving(true);
    try {
      const result = await eq.saveForCurrentAlbum();
      inventory.refetch?.();
      if (!result) notify.error(t("player.equalizer.toasts.cannotSave"));
      else if (result.source === "user_track_preset")
        notify.success(t("player.equalizer.toasts.albumSavedTrackWins"));
      else notify.success(t("player.equalizer.toasts.albumSaved"));
    } catch (error) {
      console.error("[eq] failed to save album preset", error);
      notify.error(t("player.equalizer.toasts.saveFailed"));
    } finally {
      setSaving(false);
    }
  };

  const handleClearAlbum = async () => {
    setSaving(true);
    try {
      await eq.clearCurrentAlbumPreset();
      inventory.refetch?.();
      notify.success(t("player.equalizer.toasts.albumCleared"));
    } catch (error) {
      console.error("[eq] failed to clear album preset", error);
      notify.error(t("player.equalizer.toasts.albumClearFailed"));
    } finally {
      setSaving(false);
    }
  };

  const handleClearTrack = async () => {
    setSaving(true);
    try {
      await eq.clearCurrentTrackPreset();
      inventory.refetch?.();
      notify.success(t("player.equalizer.toasts.cleared"));
    } catch (error) {
      console.error("[eq] failed to clear track preset", error);
      notify.error(t("player.equalizer.toasts.clearFailed"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <EqualizerPanelView
      eq={eq}
      curves={inventory.curves}
      curvesStatus={inventory.status}
      trackKey={currentTrack?.id}
      onClose={onClose}
      onClear={() => void handleClearTrack()}
      onSave={() => void handleSaveTrack()}
      onClearAlbum={() => void handleClearAlbum()}
      onSaveAlbum={() => void handleSaveAlbum()}
      saving={saving}
      t={t}
    />
  );
}
