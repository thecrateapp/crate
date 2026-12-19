import { useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { notify } from "@crate/ui/lib/notify";
import { useIsDesktop } from "@crate/ui/lib/use-breakpoint";
import { Copy, Share2 } from "@crate/ui/icons";

import { type ItemActionMenuEntry } from "@/components/actions/ItemActionMenu";
import { action } from "@/components/actions/shared";
import { usePlayerActions } from "@/contexts/PlayerContext";
import { api } from "@/lib/api";
import { facetPagePath } from "@/lib/facet-routes";
import { startShapedRadio } from "@/lib/radio";
import { toRadioTrack, type RadioTrackPayload } from "@/lib/radio-model";
import { publicShareUrl } from "@/lib/share-url";
import { openShareSheet } from "@/lib/social-share";

import type { EntityKind } from "./facet-types";

/** Hero actions for scene and label pages; `slug` is the canonical one. */
export function useFacetPageActions({
  kind,
  slug,
  name,
  imageUrl,
}: {
  kind: EntityKind;
  slug: string;
  name: string;
  imageUrl: string | null;
}) {
  const { t } = useTranslation();
  const isDesktop = useIsDesktop();
  const { playAll } = usePlayerActions();
  const [startingRadio, setStartingRadio] = useState(false);
  const [startingPlay, setStartingPlay] = useState(false);

  // Play queues the page's own artists, best tracks first; the radio is the
  // separate action that goes beyond them.
  const playMembers = useCallback(async () => {
    if (!slug || startingPlay) return;
    setStartingPlay(true);
    try {
      const { items } = await api<{ items: RadioTrackPayload[] }>(
        `/api/${kind}s/${encodeURIComponent(slug)}/tracks`,
      );
      if (!items.length) {
        notify.info(t("facet.toasts.playUnavailable", { kind }));
        return;
      }
      playAll(items.map(toRadioTrack), 0, { type: "queue", name });
    } catch {
      notify.error(t("facet.toasts.playFailed", { kind }));
    } finally {
      setStartingPlay(false);
    }
  }, [kind, name, playAll, slug, startingPlay, t]);

  const playRadio = useCallback(async () => {
    if (!slug || startingRadio) return;
    setStartingRadio(true);
    try {
      const radio = await startShapedRadio(
        "seeded",
        "facet",
        `${kind}:${slug}`,
      );
      if (!radio?.tracks.length) {
        notify.info(t("facet.toasts.radioUnavailable", { kind }));
        return;
      }
      // The backend seed label reads "scene: Madchester"; the player shows the
      // page's own name instead.
      playAll(radio.tracks, 0, { ...radio.source, name: `${name} Radio` });
    } catch {
      notify.error(t("facet.toasts.radioFailed", { kind }));
    } finally {
      setStartingRadio(false);
    }
  }, [kind, name, playAll, slug, startingRadio, t]);

  const share = useCallback(() => {
    if (!slug) return;
    openShareSheet({
      kind,
      title: name,
      subtitle: t(`facet.kind.${kind}`),
      imageUrl,
      url: publicShareUrl(facetPagePath(kind, slug)),
    });
  }, [imageUrl, kind, name, slug, t]);

  const copyLink = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(
        publicShareUrl(facetPagePath(kind, slug)),
      );
      notify.success(t("share.toasts.linkCopied"));
    } catch {
      notify.error(t("share.toasts.copyFailed"));
    }
  }, [kind, slug, t]);

  const menuActions = useMemo<ItemActionMenuEntry[]>(
    () => [
      ...(isDesktop
        ? []
        : [
            action({
              key: "share",
              label: t("facet.actions.share", { kind }),
              icon: Share2,
              onSelect: share,
            }),
          ]),
      action({
        key: "copy-link",
        label: t("share.copyLink"),
        icon: Copy,
        onSelect: copyLink,
      }),
    ],
    [copyLink, isDesktop, kind, share, t],
  );

  return {
    startingPlay,
    playMembers,
    startingRadio,
    playRadio,
    share,
    menuActions,
  };
}
