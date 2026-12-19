import { useTranslation } from "react-i18next";
import { FacetPillRow } from "@crate/ui/domain/genres/FacetPill";
import { MediaGrid, SectionHeader } from "@crate/ui/domain/lists";
import { CRATE_ICON_SIZE, Play, Radio, Share2, Tag } from "@crate/ui/icons";
import { useIsDesktop } from "@crate/ui/lib/use-breakpoint";

import { AlbumCard } from "@/components/cards/AlbumCard";
import { ArtistCard } from "@/components/cards/ArtistCard";
import { ListenHeroActionBar } from "@/components/hero/ListenHeroActionBar";

import { FacetBackdrop } from "./FacetBackdrop";
import {
  FacetArtistFilterControl,
  FacetFilteredArtistsBody,
  type FacetFilteredArtists,
  type FacetListening,
  useFacetArtistFilterCaption,
} from "./FacetArtistFilter";
import { FacetHeroView } from "./FacetHeroView";
import { FacetListeningLine } from "./FacetListeningLine";
import { FacetTile } from "./FacetTile";
import { toFacetTileData } from "./facet-page-model";
import type { FacetMember, FacetPageModel } from "./facet-types";
import type { useFacetPageActions } from "./use-facet-page-actions";

const MOBILE_GRID_LIMIT = 12;

const NO_FILTERED_ARTISTS: FacetFilteredArtists<FacetMember> = {
  items: null,
  error: null,
  refetch: () => {},
};

type FacetPageActions = ReturnType<typeof useFacetPageActions>;

function FacetActionBar({
  model,
  actions,
  isDesktop,
}: {
  model: FacetPageModel;
  actions: FacetPageActions;
  isDesktop: boolean;
}) {
  const { t } = useTranslation();
  const { kind } = model;

  return (
    <ListenHeroActionBar
      primaryLabel={t("facet.actions.primaryGroup", { kind })}
      secondaryLabel={
        isDesktop ? t("facet.actions.secondaryGroup", { kind }) : undefined
      }
      primaryActions={[
        {
          key: "play",
          label: t("player.play"),
          icon: <Play size={CRATE_ICON_SIZE.md} fill="currentColor" />,
          onClick: () => void actions.playMembers(),
          loading: actions.startingPlay,
          ariaLabel: t("facet.actions.play", { kind }),
        },
        {
          key: "radio",
          label: t("radio.title"),
          icon: <Radio size={CRATE_ICON_SIZE.md} />,
          tone: "neutral" as const,
          onClick: () => void actions.playRadio(),
          loading: actions.startingRadio,
          ariaLabel: t("facet.actions.playRadio", { kind }),
        },
      ]}
      secondaryActions={
        isDesktop
          ? [
              {
                key: "share",
                label: t("common.share"),
                icon: <Share2 size={CRATE_ICON_SIZE.lg} />,
                onClick: actions.share,
                ariaLabel: t("facet.actions.share", { kind }),
              },
            ]
          : []
      }
      menu={{
        actions: actions.menuActions,
        header: {
          type: "media",
          title: model.name,
          subtitle: model.eyebrow,
          detail: t("facet.menu.detail", { artists: model.artistCount }),
          imageUrl: model.coverUrl,
          imageAlt: model.name,
          imageShape: "square",
          fallbackIcon: Tag,
        },
      }}
    />
  );
}

/**
 * The scene and label page body, from hero to top albums. `listening` adds the
 * signed-in user's line and the Heard / New to you filter over the artists.
 */
export function FacetPage({
  model,
  actions,
  listening,
}: {
  model: FacetPageModel;
  actions: FacetPageActions;
  listening?: FacetListening<FacetMember>;
}) {
  const { t } = useTranslation();
  const isDesktop = useIsDesktop();
  const gridLimit = isDesktop ? undefined : MOBILE_GRID_LIMIT;
  const members = isDesktop
    ? model.members
    : model.members.slice(0, MOBILE_GRID_LIMIT);
  const filter = listening?.filter ?? "all";
  const filterCaption = useFacetArtistFilterCaption(listening?.summary);
  const albums = isDesktop
    ? model.albums
    : model.albums.slice(0, MOBILE_GRID_LIMIT);

  return (
    <div className="space-y-6">
      <FacetHeroView
        name={model.name}
        eyebrow={model.eyebrow}
        subtitle={model.subtitle}
        description={model.description}
        counts={{ artists: model.artistCount }}
        renderImage={(className) => (
          <FacetBackdrop
            coverUrl={model.coverUrl}
            artistIds={model.mosaicArtistIds}
            alt={t("facet.coverAlt", { name: model.name })}
            className={className}
          />
        )}
        actions={
          <FacetActionBar
            model={model}
            actions={actions}
            isDesktop={isDesktop}
          />
        }
      />

      {model.facets.length ? <FacetPillRow items={model.facets} /> : null}

      {listening ? <FacetListeningLine summary={listening.summary} /> : null}

      {model.context.tiles.length ? (
        <section className="space-y-3">
          <SectionHeader
            title={model.context.title}
            subtitle={model.context.subtitle}
          />
          <MediaGrid>
            {model.context.tiles.map((tile) => (
              <FacetTile
                key={`${tile.kind}-${tile.slug}`}
                tile={toFacetTileData(tile)}
                kicker={tile.relation}
              />
            ))}
          </MediaGrid>
        </section>
      ) : null}

      {members.length || filter !== "all" ? (
        <section className="space-y-3">
          <SectionHeader
            title={model.membersTitle}
            subtitle={filterCaption}
            action={
              listening ? (
                <FacetArtistFilterControl
                  summary={listening.summary}
                  value={filter}
                  onChange={listening.onFilterChange}
                />
              ) : undefined
            }
          />
          <FacetFilteredArtistsBody
            filter={filter}
            all={members}
            filtered={listening?.filtered ?? NO_FILTERED_ARTISTS}
            limit={gridLimit}
            renderGrid={(items) => (
              <MediaGrid density="compact">
                {items.map((member) => (
                  <ArtistCard
                    key={member.artistId}
                    name={member.name}
                    artistId={member.artistId}
                    artistSlug={member.slug ?? undefined}
                    subtitle={
                      member.albumCount != null
                        ? t("common.albumCountLabel", {
                            count: member.albumCount,
                          })
                        : undefined
                    }
                    compact
                    layout="grid"
                  />
                ))}
              </MediaGrid>
            )}
          />
        </section>
      ) : null}

      {albums.length ? (
        <section className="space-y-3">
          <SectionHeader title={model.albumsTitle} />
          <MediaGrid>
            {albums.map((album) => (
              <AlbumCard
                key={album.albumId}
                artist={album.artist}
                album={album.name}
                albumId={album.albumId}
                albumSlug={album.slug ?? undefined}
                year={album.year ?? undefined}
                layout="grid"
              />
            ))}
          </MediaGrid>
        </section>
      ) : null}
    </div>
  );
}
