import {
  Activity,
  CrateBox,
  CRATE_ICON_SIZE,
  Disc,
  Heart,
  Home,
  ListMusic,
  Music,
  Radar,
  Search,
  Upload,
  Users,
} from "@crate/ui/icons";
import { isFacetPagePath } from "../../lib/facet-routes";

import { COLLECTION_SECTIONS } from "./CollectionTabs";
import type { ListenNavItem } from "./ListenNavigation";

/** Explore stays highlighted on the genre, scene and label pages it opens. */
const exploreItem = {
  to: "/explore",
  icon: Search,
  key: "nav.explore",
  alsoActiveOn: isFacetPagePath,
};

/**
 * Main destinations. Route matching marks the current item; `pathname` adds
 * `active` for items that also own other routes (`alsoActiveOn`).
 */
export function listenNavigationItems(
  t: (key: string) => string,
  mobile: boolean,
  pathname = "",
): ListenNavItem[] {
  const items: {
    to: string;
    icon: typeof Home;
    key: string;
    alsoActiveOn?: (pathname: string) => boolean;
  }[] = mobile
    ? [
        { to: "/", icon: Home, key: "nav.home" },
        exploreItem,
        { to: "/upcoming", icon: Radar, key: "nav.radar" },
      ]
    : [
        { to: "/", icon: Music, key: "nav.music" },
        exploreItem,
        { to: "/upcoming", icon: Radar, key: "nav.radar" },
        { to: "/stats", icon: Activity, key: "nav.stats" },
      ];
  return items.map(({ to, icon: Icon, key, alsoActiveOn }) => ({
    to,
    label: t(key),
    icon: <Icon size={CRATE_ICON_SIZE.navMobile} />,
    active: alsoActiveOn?.(pathname) ?? false,
  }));
}

export function collectionNavigationItems(
  t: (key: string) => string,
  mobile: boolean,
  location: { pathname: string; search: string },
): ListenNavItem[] {
  const requested = location.pathname.startsWith("/collection/")
    ? location.pathname.split("/")[2]
    : new URLSearchParams(location.search).get("tab") || "playlists";
  const selected =
    COLLECTION_SECTIONS.find((section) => section === requested) ?? "playlists";
  const inCollection =
    location.pathname === "/library" ||
    location.pathname.startsWith("/collection");
  return [
    { section: "artists", icon: Users, key: "nav.collection.artists" },
    { section: "crates", icon: CrateBox, key: "nav.collection.crates" },
    { section: "playlists", icon: ListMusic, key: "nav.collection.playlists" },
    { section: "albums", icon: Disc, key: "nav.collection.albums" },
    { section: "liked", icon: Heart, key: "nav.collection.likedTracks" },
    {
      section: "contributions",
      icon: Upload,
      key: "nav.collection.contributions",
    },
  ].map(({ section, icon: Icon, key }) => ({
    to: mobile ? `/collection/${section}` : `/library?tab=${section}`,
    label: t(key),
    icon: <Icon size={CRATE_ICON_SIZE.xl} />,
    active: inCollection && selected === section,
  }));
}
