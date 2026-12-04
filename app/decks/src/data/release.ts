// The release shown by this build: GitHub's when DECKS_RELEASES=live (the
// image), a recorded one otherwise (dev and tests).
import { fetchRelease, fixtureFetch, type Release } from "../lib/releases";
import fixture from "./release.fixture.json";

let release: Promise<Release> | undefined;

export function loadRelease(): Promise<Release> {
  release ??=
    process.env.DECKS_RELEASES === "live"
      ? fetchRelease(fetch, { token: process.env.GITHUB_TOKEN })
      : fetchRelease(fixtureFetch(fixture));
  return release;
}
