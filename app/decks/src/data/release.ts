// The release shown by this build: GitHub's when DECKS_RELEASES=live (the
// image), a recorded one otherwise (dev and tests).
import { fetchRelease, fetchReleases, fixtureFetch, type Release, type ReleaseNote } from "../lib/releases";
import fixture from "./release.fixture.json";

const live = () => process.env.DECKS_RELEASES === "live";
const from = (): [typeof fetch, { token?: string }] =>
  live() ? [fetch, { token: process.env.GITHUB_TOKEN ?? "" }] : [fixtureFetch(fixture), {}];

let release: Promise<Release> | undefined;
let releases: Promise<ReleaseNote[]> | undefined;

export function loadRelease(): Promise<Release> {
  release ??= fetchRelease(...from());
  return release;
}

export function loadReleases(): Promise<ReleaseNote[]> {
  releases ??= fetchReleases(...from());
  return releases;
}
