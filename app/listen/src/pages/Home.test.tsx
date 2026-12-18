import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import type { HomeDiscoveryPayload } from "@/components/home/home-model";
import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { Home } from "./Home";

const viewportState = vi.hoisted(() => ({ isDesktop: false }));

vi.mock("@crate/ui/lib/use-breakpoint", () => ({
  useIsDesktop: () => viewportState.isDesktop,
}));

vi.mock("@/hooks/use-api", () => ({
  useApi: vi.fn(),
}));

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    api: vi.fn(),
    apiSseUrl: vi.fn((path: string) => path),
  };
});

vi.mock("@/contexts/ArtistFollowsContext", () => ({
  useArtistFollows: () => ({
    isFollowing: vi.fn(() => false),
    toggleArtistFollow: vi.fn(async () => true),
  }),
}));

vi.mock("@/contexts/SavedAlbumsContext", () => ({
  useSavedAlbums: () => ({
    isSaved: vi.fn(() => false),
    toggleAlbumSaved: vi.fn(async () => false),
  }),
}));

class MockEventSource {
  onopen: (() => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;

  constructor(public readonly url: string) {}

  addEventListener = vi.fn();
  close = vi.fn();
}

function homeDiscoveryPayload(): HomeDiscoveryPayload {
  return {
    snapshot: {
      scope: "home",
      subject_key: "user:1",
      version: 1,
      stale: false,
      generation_ms: 1,
    },
    hero: [
      {
        id: 7,
        slug: "converge",
        name: "Converge",
        genres: ["Hardcore"],
        listeners: 639_200,
        scrobbles: 52_600_000,
        album_count: 9,
        track_count: 118,
        bio: "Converge are a Massachusetts hardcore band.",
        artwork_provenance: "fallback",
      },
    ],
    recently_played: [],
    custom_mixes: [],
    suggested_albums: [],
    recommended_tracks: [],
    radio_stations: [],
    favorite_artists: [],
    essentials: [],
    recent_global_artists: [],
    upcoming: {
      items: [],
      insights: [],
      summary: {
        followed_artists: 0,
        show_count: 0,
        release_count: 0,
        attending_count: 0,
        insight_count: 0,
      },
    },
    replay: {
      window: "month:2026-06",
      title: "Crate DNA",
      subtitle: "June 2026",
      track_count: 0,
      minutes_listened: 0,
      items: [],
    },
  };
}

function homeDiscoveryPayloadWithDiscoveryRails(): HomeDiscoveryPayload {
  return {
    ...homeDiscoveryPayload(),
    custom_mixes: [
      {
        id: "mix-1",
        name: "Hardcore Rotation",
        description: "A focused mix.",
        artwork_tracks: [],
        artwork_artists: [],
        track_count: 18,
        badge: "For you",
        kind: "mix",
      },
    ],
    recent_global_artists: [
      {
        id: 12,
        name: "Rival Schools",
        album_count: 2,
        track_count: 20,
        has_photo: false,
      },
    ],
  };
}

const FACET_MAP_ITEMS: NonNullable<HomeDiscoveryPayload["facet_map"]> = [
  {
    kind: "genre",
    slug: "post-punk",
    name: "Post-punk",
    artist_count: 31,
    cover_url: null,
    top_artist_ids: [],
  },
  {
    kind: "scene",
    slug: "madchester",
    name: "Madchester",
    artist_count: 12,
    cover_url: null,
    top_artist_ids: [],
  },
];

function homeDiscoveryPayloadWithFacetMap(): HomeDiscoveryPayload {
  return {
    ...homeDiscoveryPayloadWithDiscoveryRails(),
    essentials: [
      {
        id: "essentials-1",
        name: "Essentials Rotation",
        description: "The core.",
        artwork_tracks: [],
        artwork_artists: [],
        track_count: 20,
        badge: "Core",
        kind: "core",
      },
    ],
    facet_map: FACET_MAP_ITEMS,
  };
}

describe("Home", () => {
  beforeEach(() => {
    viewportState.isDesktop = false;
    vi.stubGlobal("EventSource", MockEventSource);
    vi.mocked(useApi).mockReturnValue({
      data: homeDiscoveryPayload(),
      loading: false,
      error: null,
      refetch: vi.fn(),
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it("uses the taste hero on mobile instead of the old quick action buttons", () => {
    renderWithListenProviders(<Home />);

    expect(
      screen.getByRole("heading", { name: "Converge" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Play Radio/i }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^DNA$/i })).toBeNull();
  });

  it("does not render the greeting or date on mobile", () => {
    renderWithListenProviders(<Home />);

    expect(
      screen.queryByRole("heading", {
        name: /Good (morning|afternoon|evening)/,
      }),
    ).toBeNull();
    expect(screen.queryByTestId("mobile-hero-intro-layout")).toBeNull();
  });

  it("does not show an infinite loader when discovery fails", () => {
    vi.mocked(useApi).mockReturnValue({
      data: null,
      loading: false,
      error: "401 Unauthorized",
      refetch: vi.fn(),
    });

    renderWithListenProviders(<Home />);

    expect(screen.queryByText("Loading home.")).toBeNull();
    expect(screen.getByText("Try again in a moment.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
  });

  it("keeps Custom mixes out of the desktop home but shows Just landed", () => {
    viewportState.isDesktop = true;
    vi.mocked(useApi).mockReturnValue({
      data: homeDiscoveryPayloadWithDiscoveryRails(),
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    renderWithListenProviders(<Home />);

    expect(screen.queryByText("Custom mixes")).toBeNull();
    expect(screen.getByText("Featured Artist")).toBeInTheDocument();
    expect(screen.getByText("Just landed")).toBeInTheDocument();
  });

  it("shows no greeting or date over the desktop hero and keeps the rails clear", () => {
    viewportState.isDesktop = true;

    renderWithListenProviders(<Home />);

    expect(screen.queryByTestId("desktop-hero-intro")).toBeNull();
    expect(
      screen.queryByRole("heading", {
        name: /Good (morning|afternoon|evening)/,
      }),
    ).toBeNull();
    expect(screen.getByTestId("home-discovery-content")).toHaveClass(
      "max-w-content",
      "relative",
      "z-30",
      "mt-0",
      "pt-8",
      "2xl:-mt-16",
      "2xl:pt-0",
    );
    expect(screen.getByTestId("home-discovery-content")).not.toHaveClass(
      "absolute",
    );
    expect(
      within(screen.getByTestId("home-discovery-content")).queryByRole(
        "heading",
        { name: /Good (morning|afternoon|evening)/ },
      ),
    ).toBeNull();
  });

  it("shows the featured artist and Just landed rail on the mobile home", () => {
    vi.mocked(useApi).mockReturnValue({
      data: homeDiscoveryPayloadWithDiscoveryRails(),
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    renderWithListenProviders(<Home />);

    expect(screen.getByText("Featured Artist")).toBeInTheDocument();
    expect(screen.getByText("Just landed")).toBeInTheDocument();
  });

  it("does not treat the featured artist as a recommendation surface", () => {
    renderWithListenProviders(<Home />);

    expect(vi.mocked(api)).not.toHaveBeenCalledWith(
      expect.stringMatching(/recommendations\/(feedback|exposures)/),
      expect.anything(),
      expect.anything(),
    );
  });

  it("renders the facet map section after Essentials on desktop and in HomeCommonRails on mobile", () => {
    viewportState.isDesktop = true;
    vi.mocked(useApi).mockReturnValue({
      data: homeDiscoveryPayloadWithFacetMap(),
      loading: false,
      error: null,
      refetch: vi.fn(),
    });

    const desktop = renderWithListenProviders(<Home />);
    const content = screen.getByTestId("home-discovery-content");
    const text = content.textContent ?? "";
    expect(text).toContain("Your map");
    expect(text.indexOf("Artist Sets")).toBeGreaterThan(-1);
    expect(text.indexOf("Your map")).toBeGreaterThan(
      text.indexOf("Artist Sets"),
    );
    expect(text.indexOf("Your map")).toBeLessThan(text.indexOf("Just landed"));
    expect(screen.getByText("Post-punk")).toBeInTheDocument();
    desktop.unmount();

    viewportState.isDesktop = false;
    renderWithListenProviders(<Home />);
    const mobile =
      screen.getByTestId("home-discovery-content").textContent ?? "";
    expect(mobile).toContain("Your map");
    expect(mobile).not.toContain("Artist Sets");
    expect(mobile.indexOf("Your map")).toBeLessThan(
      mobile.indexOf("Just landed"),
    );
  });

  it("omits the facet map section when the payload has none", () => {
    renderWithListenProviders(<Home />);
    expect(screen.queryByText("Your map")).not.toBeInTheDocument();
  });
});
