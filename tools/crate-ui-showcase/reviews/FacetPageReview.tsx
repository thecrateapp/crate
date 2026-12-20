import "../../../app/listen/src/components/layout/listen-shell-metrics.css";
import { useMemo, useState } from "react";
import { MemoryRouter } from "react-router";
import i18next from "i18next";
import ICU from "i18next-icu";
import {
  I18nextProvider,
  initReactI18next,
  useTranslation,
} from "react-i18next";
import english from "../../../app/listen/src/i18n/catalogs/en.json";
import { GenreTileView } from "../../../app/listen/src/components/explore/GenreTileView";
import { FacetBackdropView } from "../../../app/listen/src/components/facet/FacetBackdropView";
import { FacetHeroView } from "../../../app/listen/src/components/facet/FacetHeroView";
import { FacetListeningLine } from "../../../app/listen/src/components/facet/FacetListeningLine";
import { buildFacetPageModel } from "../../../app/listen/src/components/facet/facet-page-model";
import type {
  EntityKind,
  EntityMember,
  FacetArtistFilter,
  FacetContextTile,
  FacetPageModel,
  FacetSummary,
  LabelDetail,
  SceneDetail,
} from "../../../app/listen/src/components/facet/facet-types";
import { action } from "@crate/ui/domain/actions";
import { EntityCard } from "@crate/ui/domain/entity/EntityCard";
import { FacetPillRow } from "@crate/ui/domain/genres/FacetPill";
import { HeroActionBar } from "@crate/ui/domain/hero";
import { MediaGrid, SectionHeader } from "@crate/ui/domain/lists";
import { EmptyState } from "@crate/ui/domain/states";
import { PageHeader } from "@crate/ui/domain/navigation/PageHeader";
import {
  CRATE_ICON_SIZE,
  Copy,
  Play,
  Radio,
  Share2,
  Tag,
} from "@crate/ui/icons";
import { FormField } from "@crate/ui/primitives/FormField";
import { SegmentedControl } from "@crate/ui/primitives/SegmentedControl";
import { useIsDesktop } from "@crate/ui/lib/use-breakpoint";
import { IMAGE_SAMPLES } from "../fixtures/image-identity";

const i18n = i18next.createInstance();
void i18n
  .use(new ICU())
  .use(initReactI18next)
  .init({
    resources: { en: { translation: english } },
    lng: "en",
    fallbackLng: "en",
    keySeparator: false,
    interpolation: { escapeValue: false },
  });

type Data = "full" | "sparse";
type Artwork = "cover" | "mosaic" | "none";
/** How many member photos the mosaic shows: one, two, three or the full four. */
type MosaicArtists = "1" | "2" | "3" | "4";

const MOBILE_GRID_LIMIT = 12;

/** What the signed-in user's summary says about the facet. */
type Listening = "played" | "all-heard" | "none";

/**
 * Fixture shaped like `GET /api/me/facets/{kind}/{slug}/summary`; never
 * fetched. Plays and heard artists are the last 90 days, new is all time.
 * `heardMembers` is how many of the loaded members the all-time Heard list
 * holds; New to you lists the rest.
 */
function summaryFor(
  model: FacetPageModel,
  listening: Exclude<Listening, "none">,
): { summary: FacetSummary; heardMembers: number } {
  const total = model.artistCount;
  const allHeard = listening === "all-heard";
  const heardAllTime = allHeard ? total : Math.round(total * 0.55);
  return {
    heardMembers: allHeard
      ? model.members.length
      : Math.ceil(model.members.length * 0.4),
    summary: {
      kind: model.kind,
      slug: model.slug,
      window: "90d",
      plays: allHeard ? 31 : 12,
      heard_artists: Math.min(3, heardAllTime),
      total_artists: total,
      new_artists: total - heardAllTime,
      last_played_at: "2026-12-10T21:14:00Z",
    },
  };
}

function member(
  artist_id: number,
  name: string,
  album_count: number,
  top_albums: [string, string][] = [],
): EntityMember {
  return {
    artist_id,
    name,
    slug: name.toLowerCase().replace(/[^a-z0-9]+/g, "-"),
    album_count,
    top_albums: top_albums.map(([albumName, year], index) => ({
      id: artist_id * 100 + index,
      name: albumName,
      year,
    })),
  };
}

/** Fixture shaped like `GET /api/scenes/madchester`; never fetched. */
const SCENE: SceneDetail = {
  slug: "madchester",
  name: "Madchester",
  kind: "city",
  place: "Manchester",
  country: "United Kingdom",
  genre_slug: "indie-dance",
  first_year: 1988,
  last_year: 1992,
  description:
    "Dance-leaning indie from Manchester that borrowed acid house rhythms and psychedelic guitars. It grew around a handful of clubs and one label.",
  artist_count: 23,
  aliases: ["Baggy"],
  broader: {
    slug: "british-indie",
    name: "British indie",
    artist_count: 7,
    cover_url: null,
    top_artist_ids: [2, 5, 6],
  },
  narrower: [
    {
      slug: "rave-indie",
      name: "Rave indie",
      artist_count: 12,
      cover_url: IMAGE_SAMPLES[2],
      top_artist_ids: [4, 7],
    },
  ],
  anchors: [
    {
      slug: "factory-records",
      name: "Factory Records",
      artist_count: 9,
      cover_url: null,
      top_artist_ids: [11, 12, 1, 13],
    },
    {
      slug: "heavenly",
      name: "Heavenly",
      artist_count: 0,
      cover_url: null,
      top_artist_ids: [],
    },
  ],
  members: [
    member(1, "Happy Mondays", 5, [
      ["Pills 'n' Thrills and Bellyaches", "1990"],
    ]),
    member(2, "The Stone Roses", 3, [["The Stone Roses", "1989"]]),
    member(3, "Inspiral Carpets", 4, [["Life", "1990"]]),
    member(4, "808 State", 7, [["Ninety", "1989"]]),
    member(5, "The Charlatans", 12, [["Some Friendly", "1990"]]),
    member(6, "James", 14, [["Gold Mother", "1990"]]),
    member(7, "Northside", 2),
    member(8, "World of Twist", 1),
  ],
};

/** Fixture shaped like `GET /api/labels/factory-records`; never fetched. */
const LABEL: LabelDetail = {
  slug: "factory-records",
  name: "Factory Records",
  country: "United Kingdom",
  description:
    "Independent label that released Joy Division, New Order and Happy Mondays, and owned the club that gave a city its sound.",
  artist_count: 9,
  aliases: ["FAC"],
  anchored_scenes: [
    {
      slug: "madchester",
      name: "Madchester",
      artist_count: 23,
      cover_url: null,
      top_artist_ids: [1, 2, 3, 4],
    },
    {
      slug: "post-punk-revival",
      name: "Post-punk revival",
      artist_count: 0,
      cover_url: null,
      top_artist_ids: [],
    },
  ],
  members: [
    member(11, "Joy Division", 4, [
      ["Unknown Pleasures", "1979"],
      ["Closer", "1980"],
    ]),
    member(12, "New Order", 9, [["Power, Corruption and Lies", "1983"]]),
    member(1, "Happy Mondays", 5, [["Bummed", "1988"]]),
    member(13, "A Certain Ratio", 11),
    member(14, "Durutti Column", 14),
    member(15, "Section 25", 6),
  ],
};

/** A young entity: no description, origin, aliases or relations yet. */
function sparse<T extends SceneDetail | LabelDetail>(detail: T): T {
  return {
    ...detail,
    description: "",
    country: null,
    aliases: [],
    artist_count: 3,
    members: detail.members
      .slice(0, 3)
      .map((entry) => ({ ...entry, top_albums: [] })),
    ...("kind" in detail
      ? { genre_slug: null, broader: null, narrower: [], anchors: [] }
      : { anchored_scenes: [] }),
  };
}

/**
 * Mirrors FacetPage's ContextTile: the count only above zero, and a dimmed
 * backdrop (cover, else the mosaic of top artists, else none). Fixture photos
 * replace `/api` artist photo URLs; images load lazily like the tile variant.
 */
function ContextTile({
  tile,
  onOpen,
}: {
  tile: FacetContextTile;
  onOpen: () => void;
}) {
  const { t } = useTranslation();
  const hasBackdrop = Boolean(tile.coverUrl) || tile.mosaicArtistIds.length > 0;

  return (
    <GenreTileView
      variant="related"
      name={tile.name}
      kicker={tile.relation}
      detail={
        tile.artistCount != null && tile.artistCount > 0
          ? t("common.artistCountLabel", { count: tile.artistCount })
          : null
      }
      renderImage={
        hasBackdrop
          ? (className) => (
              <FacetBackdropView
                coverUrl={tile.coverUrl}
                photoUrls={tile.mosaicArtistIds.map(
                  (artistId) => IMAGE_SAMPLES[artistId % IMAGE_SAMPLES.length]!,
                )}
                alt=""
                className={className}
                renderImage={({ src, alt, className: imageClassName }) => (
                  <img
                    src={src}
                    alt={alt}
                    aria-hidden="true"
                    decoding="async"
                    loading="lazy"
                    className={imageClassName}
                  />
                )}
              />
            )
          : undefined
      }
      onOpen={onOpen}
    />
  );
}

function FacetReviewPage({
  model,
  artwork,
  mosaicArtists,
  listening,
  onEvent,
}: {
  model: FacetPageModel;
  artwork: Artwork;
  mosaicArtists: MosaicArtists;
  listening: Listening;
  onEvent: (event: string) => void;
}) {
  const { t } = useTranslation();
  const isDesktop = useIsDesktop();
  const { kind } = model;
  const [chosen, setChosen] = useState<FacetArtistFilter>("all");
  // Mirrors useFacetArtists' helpers (they live behind Listen's `@/` alias):
  // the filter shows only with plays, New to you only while some artist is new
  // to the user, and a hidden chip falls back to All.
  const { summary, heardMembers } =
    listening === "none"
      ? { summary: null, heardMembers: 0 }
      : summaryFor(model, listening);
  const showsFilter = Boolean(summary && summary.plays > 0);
  const showsNew = Boolean(summary && summary.new_artists > 0);
  const filter: FacetArtistFilter =
    chosen === "all" || !showsFilter || (chosen === "new" && !showsNew)
      ? "all"
      : chosen;
  const filterItems: { value: FacetArtistFilter; label: string }[] = [
    { value: "all", label: t("facet.filter.all") },
    { value: "heard", label: t("facet.filter.heard") },
    ...(showsNew
      ? [{ value: "new" as const, label: t("facet.filter.new") }]
      : []),
  ];
  const listed =
    filter === "heard"
      ? model.members.slice(0, heardMembers)
      : filter === "new"
        ? model.members.slice(heardMembers)
        : model.members;
  // Like FacetPage: the section shows while members are loaded or a filter is
  // active (a filtered empty list keeps the control and says so), and the
  // phone limit applies to whatever list is shown.
  const hasMembers = model.members.length > 0;
  const members = isDesktop ? listed : listed.slice(0, MOBILE_GRID_LIMIT);
  const albums = isDesktop
    ? model.albums
    : model.albums.slice(0, MOBILE_GRID_LIMIT);
  // Local stand-ins for useFacetPageActions: no radio, share sheet or clipboard.
  const share = () => onEvent(`Share ${model.name} requested`);
  const menuActions = [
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
      onSelect: () => onEvent(`Copy ${model.name} link`),
    }),
  ];

  return (
    <div className="space-y-6">
      <FacetHeroView
        name={model.name}
        eyebrow={model.eyebrow}
        subtitle={model.subtitle}
        description={model.description}
        counts={{ artists: model.artistCount }}
        renderImage={(className) => (
          <FacetBackdropView
            coverUrl={model.coverUrl}
            photoUrls={
              artwork === "none"
                ? []
                : model.mosaicArtistIds
                    .slice(0, Number(mosaicArtists))
                    .map(
                      (_, index) =>
                        IMAGE_SAMPLES[index % IMAGE_SAMPLES.length]!,
                    )
            }
            alt={t("facet.coverAlt", { name: model.name })}
            className={className}
            renderImage={({ src, alt, className: imageClassName }) => (
              <img src={src} alt={alt} className={imageClassName} />
            )}
          />
        )}
        actions={
          <HeroActionBar
            moreLabel={t("common.more")}
            primaryLabel={t("facet.actions.primaryGroup", { kind })}
            secondaryLabel={
              isDesktop
                ? t("facet.actions.secondaryGroup", { kind })
                : undefined
            }
            primaryActions={[
              {
                key: "play",
                label: t("player.play"),
                icon: <Play size={CRATE_ICON_SIZE.md} fill="currentColor" />,
                onClick: () => onEvent(`${model.name} play requested`),
                ariaLabel: t("facet.actions.play", { kind }),
              },
              {
                key: "radio",
                label: t("radio.title"),
                icon: <Radio size={CRATE_ICON_SIZE.md} />,
                tone: "neutral" as const,
                onClick: () => onEvent(`${model.name} radio requested`),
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
                      onClick: share,
                      ariaLabel: t("facet.actions.share", { kind }),
                    },
                  ]
                : []
            }
            menu={{
              actions: menuActions,
              sheetLabel: t("actions.menu.sheetLabel"),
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
        }
      />

      {model.facets.length ? <FacetPillRow items={model.facets} /> : null}

      <FacetListeningLine summary={summary} />

      {model.context.tiles.length ? (
        <section className="space-y-3">
          <SectionHeader
            title={model.context.title}
            subtitle={model.context.subtitle}
          />
          <MediaGrid>
            {model.context.tiles.map((tile) => (
              <ContextTile
                key={`${tile.kind}-${tile.slug}`}
                tile={tile}
                onOpen={() => onEvent(`Open ${tile.href}`)}
              />
            ))}
          </MediaGrid>
        </section>
      ) : null}

      {hasMembers || filter !== "all" ? (
        <section className="space-y-3" data-testid="facet-artists">
          <SectionHeader
            title={model.membersTitle}
            subtitle={showsFilter ? t("facet.filter.allTime") : undefined}
            action={
              showsFilter ? (
                <SegmentedControl<FacetArtistFilter>
                  items={filterItems}
                  value={filter}
                  onValueChange={setChosen}
                  as="radio"
                  size="sm"
                  label={t("facet.filter.label")}
                />
              ) : undefined
            }
          />
          {filter !== "all" && !members.length ? (
            <EmptyState message={t("facet.filter.empty", { filter })} />
          ) : (
            <MediaGrid density="compact">
              {members.map((entry) => (
                <EntityCard
                  key={entry.artistId}
                  title={entry.name}
                  subtitle={
                    entry.albumCount != null
                      ? t("common.albumCountLabel", { count: entry.albumCount })
                      : undefined
                  }
                  shape="circle"
                  compact
                  layout="grid"
                  cover={{
                    src: IMAGE_SAMPLES[
                      model.members.indexOf(entry) % IMAGE_SAMPLES.length
                    ],
                  }}
                  openLabel={`Open ${entry.name}`}
                  onOpen={() => onEvent(`Open ${entry.name}`)}
                />
              ))}
            </MediaGrid>
          )}
        </section>
      ) : null}

      {albums.length ? (
        <section className="space-y-3">
          <SectionHeader title={model.albumsTitle} />
          <MediaGrid>
            {albums.map((album, index) => (
              <EntityCard
                key={album.albumId}
                title={album.name}
                subtitle={album.artist}
                meta={album.year ?? undefined}
                layout="grid"
                cover={{
                  src: IMAGE_SAMPLES[(index + 2) % IMAGE_SAMPLES.length],
                }}
                openLabel={`Open ${album.name}`}
                onOpen={() => onEvent(`Open ${album.name}`)}
              />
            ))}
          </MediaGrid>
        </section>
      ) : null}
    </div>
  );
}

function Scene() {
  const { t } = useTranslation();
  const [kind, setKind] = useState<EntityKind>("scene");
  const [data, setData] = useState<Data>("full");
  const [artwork, setArtwork] = useState<Artwork>("cover");
  const [mosaicArtists, setMosaicArtists] = useState<MosaicArtists>("4");
  const [listening, setListening] = useState<Listening>("played");
  const [event, setEvent] = useState("No action yet");

  const model = useMemo(() => {
    const base = kind === "scene" ? SCENE : LABEL;
    const detail = data === "sparse" ? sparse(base) : base;
    return buildFacetPageModel(
      kind,
      {
        ...detail,
        cover_url: artwork === "cover" ? IMAGE_SAMPLES[1] : null,
      },
      t,
    );
  }, [artwork, data, kind, t]);

  return (
    <main className="mx-auto grid max-w-6xl gap-8 p-4 sm:p-6">
      <PageHeader
        title="Scene and label pages"
        eyebrow="1BF · Facet pages"
        subtitle="Actual FacetHeroView, FacetBackdropView, GenreTileView, FacetListeningLine and page model with fixture data. The Heard filter is mirrored. Local actions, no API calls."
      />
      <div className="flex flex-wrap items-end gap-4">
        <FormField label="Page">
          {(props) => (
            <SegmentedControl
              {...props}
              label="Page"
              as="radio"
              value={kind}
              onValueChange={(value) => setKind(value as EntityKind)}
              items={[
                { value: "scene", label: "Scene" },
                { value: "label", label: "Label" },
              ]}
            />
          )}
        </FormField>
        <FormField label="Data">
          {(props) => (
            <SegmentedControl
              {...props}
              label="Data"
              as="radio"
              value={data}
              onValueChange={(value) => setData(value as Data)}
              items={[
                { value: "full", label: "Full" },
                { value: "sparse", label: "Sparse" },
              ]}
            />
          )}
        </FormField>
        <FormField label="Artwork">
          {(props) => (
            <SegmentedControl
              {...props}
              label="Artwork"
              as="radio"
              value={artwork}
              onValueChange={(value) => setArtwork(value as Artwork)}
              items={[
                { value: "cover", label: "Admin cover" },
                { value: "mosaic", label: "Mosaic" },
                { value: "none", label: "None" },
              ]}
            />
          )}
        </FormField>
        <FormField label="Artists">
          {(props) => (
            <SegmentedControl
              {...props}
              label="Artists"
              as="radio"
              value={mosaicArtists}
              onValueChange={(value) =>
                setMosaicArtists(value as MosaicArtists)
              }
              items={[
                { value: "1", label: "1" },
                { value: "2", label: "2" },
                { value: "3", label: "3" },
                { value: "4", label: "4" },
              ]}
            />
          )}
        </FormField>
        <FormField label="Listening">
          {(props) => (
            <SegmentedControl
              {...props}
              label="Listening"
              as="radio"
              value={listening}
              onValueChange={(value) => setListening(value as Listening)}
              items={[
                { value: "played", label: "Played" },
                { value: "all-heard", label: "All heard" },
                { value: "none", label: "No plays" },
              ]}
            />
          )}
        </FormField>
      </div>
      <output aria-live="polite" aria-label="Fixture event">
        {event}
      </output>
      <FacetReviewPage
        key={`${kind}-${data}`}
        model={model}
        artwork={artwork}
        mosaicArtists={mosaicArtists}
        listening={listening}
        onEvent={setEvent}
      />
    </main>
  );
}

export function FacetPageReview() {
  return (
    <MemoryRouter>
      <I18nextProvider i18n={i18n}>
        <Scene />
      </I18nextProvider>
    </MemoryRouter>
  );
}
