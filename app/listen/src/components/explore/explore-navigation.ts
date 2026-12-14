// Relative and dependency-free so the showcase review hosts, which do not
// resolve Listen's `@/` alias, can mount the Explore review.
import { facetPagePath } from "../../lib/facet-routes";

export type ExploreSelection = "decade" | "playlistCategory";

const SELECTION_PARAMS = ["genre", "decade", "playlistCategory"];

/** Browse selections are exclusive; unrelated state, duplicate params and the hash survive. */
export function exploreSelectionLocation(
  location: { pathname: string; search: string; hash: string },
  key?: ExploreSelection,
  value?: string,
) {
  const search = new URLSearchParams(location.search);
  for (const name of SELECTION_PARAMS) search.delete(name);
  if (key && value) search.set(key, value);
  return {
    pathname: location.pathname,
    search: search.toString() ? `?${search}` : "",
    hash: location.hash,
  };
}

/**
 * Old `/explore?genre=` links now live at `/genres/:slug`. Returns the target
 * (selection params dropped, unrelated params and hash kept) or null when the
 * location carries no usable genre.
 */
export function legacyGenreRedirect(location: {
  search: string;
  hash: string;
}): string | null {
  const search = new URLSearchParams(location.search);
  const genre = search.get("genre");
  if (!genre?.trim()) return null;
  for (const name of SELECTION_PARAMS) search.delete(name);
  const rest = search.toString();
  return `${facetPagePath("genre", genre)}${rest ? `?${rest}` : ""}${
    location.hash
  }`;
}
