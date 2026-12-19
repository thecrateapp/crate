import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type {
  EntityMember,
  FacetSummary,
  LabelDetail,
  SceneDetail,
} from "@/components/facet/facet-types";
import { useEntityPage } from "@/components/facet/use-entity-page";
import { useFacetArtists } from "@/components/facet/use-facet-artists";
import { useFacetSummary } from "@/components/facet/use-facet-summary";
import { startShapedRadio } from "@/lib/radio";
import { SHARE_REQUEST_EVENT, type SharePayload } from "@/lib/social-share";
import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { FacetEntityPage } from "./FacetEntityPage";

const viewportState = vi.hoisted(() => ({ isDesktop: false }));

vi.mock("@/components/facet/use-entity-page", () => ({
  useEntityPage: vi.fn(),
}));

vi.mock("@/components/facet/use-facet-summary", () => ({
  useFacetSummary: vi.fn(),
}));

vi.mock("@/components/facet/use-facet-artists", async (importOriginal) => ({
  ...(await importOriginal<
    typeof import("@/components/facet/use-facet-artists")
  >()),
  useFacetArtists: vi.fn(),
}));

vi.mock("@/lib/radio", () => ({ startShapedRadio: vi.fn() }));

vi.mock("@crate/ui/lib/use-breakpoint", () => ({
  useIsDesktop: () => viewportState.isDesktop,
}));

vi.mock("@/contexts/SavedAlbumsContext", () => ({
  useSavedAlbums: () => ({
    isSaved: () => false,
    toggleAlbumSaved: vi.fn(async () => false),
  }),
}));

vi.mock("@/contexts/ArtistFollowsContext", () => ({
  useArtistFollows: () => ({
    isFollowing: vi.fn(() => false),
    toggleArtistFollow: vi.fn(),
  }),
}));

function member(
  id: number,
  name: string,
  overrides: Partial<EntityMember> = {},
): EntityMember {
  return {
    artist_id: id,
    name,
    slug: name.toLowerCase().replace(/[^a-z0-9]+/g, "-"),
    album_count: 3,
    top_albums: [],
    ...overrides,
  };
}

function scene(overrides: Partial<SceneDetail> = {}): SceneDetail {
  return {
    slug: "madchester",
    name: "Madchester",
    kind: "city",
    description: "Dance-leaning indie from Manchester.",
    country: "United Kingdom",
    place: "Manchester",
    genre_slug: "indie-dance",
    first_year: 1988,
    last_year: 1992,
    artist_count: 23,
    aliases: ["Baggy"],
    broader: { slug: "british-indie", name: "British indie" },
    narrower: [{ slug: "rave-indie", name: "Rave indie" }],
    anchors: [{ slug: "factory-records", name: "Factory Records" }],
    cover_url: null,
    members: [
      member(1, "Happy Mondays", {
        top_albums: [{ id: 101, name: "Bummed", slug: "bummed", year: "1988" }],
      }),
      member(2, "The Stone Roses"),
      member(3, "Northside", { slug: null }),
    ],
    ...overrides,
  };
}

function label(overrides: Partial<LabelDetail> = {}): LabelDetail {
  return {
    slug: "factory-records",
    name: "Factory Records",
    description: "Independent label from Manchester.",
    country: "United Kingdom",
    artist_count: 9,
    aliases: [],
    anchored_scenes: [{ slug: "madchester", name: "Madchester" }],
    cover_url: null,
    members: [
      member(4, "Joy Division", {
        top_albums: [
          { id: 201, name: "Unknown Pleasures", slug: null, year: "1979" },
        ],
      }),
    ],
    ...overrides,
  };
}

function mockPage(
  state: Partial<ReturnType<typeof useEntityPage>> & {
    data?: SceneDetail | LabelDetail | null;
  },
) {
  vi.mocked(useEntityPage).mockReturnValue({
    data: null,
    loading: false,
    error: null,
    status: 200,
    refetch: vi.fn(),
    ...state,
  } as ReturnType<typeof useEntityPage>);
}

function summary(overrides: Partial<FacetSummary> = {}): FacetSummary {
  return {
    kind: "scene",
    slug: "madchester",
    window: "90d",
    plays: 12,
    heard_artists: 2,
    total_artists: 23,
    new_artists: 20,
    last_played_at: null,
    ...overrides,
  };
}

function mockSummary(value: FacetSummary | null) {
  vi.mocked(useFacetSummary).mockReturnValue({
    summary: value,
    loading: false,
  });
}

type FilteredState = ReturnType<typeof useFacetArtists<EntityMember>>;

function mockFiltered(
  byFilter: Partial<Record<"heard" | "new", Partial<FilteredState>>>,
) {
  vi.mocked(useFacetArtists).mockImplementation((_kind, _slug, filter) => {
    const state = filter === "all" ? undefined : byFilter[filter];
    return {
      artists: null,
      loading: filter !== "all" && !state,
      error: null,
      refetch: vi.fn(),
      ...state,
    } as FilteredState;
  });
}

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}</output>;
}

function renderPage(kind: "scene" | "label", route: string) {
  const prefix = kind === "scene" ? "/scenes" : "/labels";
  return renderWithListenProviders(
    <>
      <FacetEntityPage kind={kind} />
      <LocationProbe />
    </>,
    { route, path: `${prefix}/:slug` },
  );
}

function sectionByHeading(name: string) {
  const heading = screen.getByRole("heading", { name });
  const section = heading.closest("section");
  if (!section) throw new Error(`no section for ${name}`);
  return section;
}

describe("FacetEntityPage", () => {
  beforeEach(() => {
    viewportState.isDesktop = false;
    vi.mocked(useEntityPage).mockReset();
    vi.mocked(startShapedRadio).mockReset();
    vi.mocked(useFacetSummary).mockReset();
    vi.mocked(useFacetArtists).mockReset();
    mockSummary(null);
    mockFiltered({});
  });

  it("renders a full scene with context tiles and members", () => {
    mockPage({ data: scene() });

    renderPage("scene", "/scenes/madchester");

    expect(useEntityPage).toHaveBeenCalledWith("scene", "madchester");
    expect(
      screen.getByRole("heading", { level: 1, name: "Madchester" }),
    ).toBeInTheDocument();
    expect(screen.getByText("23 artists")).toBeInTheDocument();
    // Play queues the members; the radio is its own button beside it.
    expect(
      screen.getByRole("button", { name: "Play scene" }),
    ).toHaveTextContent("Play");
    expect(
      screen.getByRole("button", { name: "Play scene radio" }),
    ).toHaveTextContent("Radio");
    expect(
      document.querySelector('[data-slot="facet-pill-row"]'),
    ).not.toBeNull();

    const context = sectionByHeading("Around this scene");
    const partOf = within(context).getByRole("button", {
      name: /Part of\s*British indie/,
    });
    fireEvent.click(partOf);
    expect(screen.getByTestId("location")).toHaveTextContent(
      "/scenes/british-indie",
    );
  });

  it("renders one artist card per member, including members without a slug", () => {
    mockPage({ data: scene() });

    renderPage("scene", "/scenes/madchester");

    const artists = sectionByHeading("Artists");
    for (const name of ["Happy Mondays", "The Stone Roses", "Northside"]) {
      expect(
        within(artists).getByRole("link", { name: `Open ${name}` }),
      ).toHaveAttribute("href", expect.stringContaining("/artists/"));
    }
    const albums = sectionByHeading("Top albums");
    expect(within(albums).getByText("Bummed")).toBeInTheDocument();
  });

  it("shows the scene not-found state without a hero on a 404", () => {
    mockPage({ data: null, error: "Not found", status: 404 });

    renderPage("scene", "/scenes/nowhere");

    expect(screen.getByText("Scene not found")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Play scene radio" })).toBe(
      null,
    );
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByRole("status", { name: "Loading..." })).toBeNull();
  });

  it("shows the read state while loading", () => {
    mockPage({ data: null, loading: true, status: null });

    renderPage("scene", "/scenes/madchester");

    expect(
      screen.getByRole("status", { name: "Loading..." }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Scene not found")).toBeNull();
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
  });

  it("shows the retry banner on a non-404 error", () => {
    mockPage({ data: null, error: "Server error", status: 500 });

    renderPage("scene", "/scenes/madchester");

    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(screen.queryByText("Scene not found")).toBeNull();
  });

  it("renders the hero alone when the scene has no members", () => {
    mockPage({
      data: scene({ members: [], artist_count: 0 }),
    });

    renderPage("scene", "/scenes/madchester");

    expect(
      screen.getByRole("heading", { level: 1, name: "Madchester" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Artists" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Top albums" })).toBeNull();
  });

  it("hides the pill row and the context section for sparse data", () => {
    mockPage({
      data: scene({
        description: "",
        country: null,
        genre_slug: null,
        aliases: [],
        broader: null,
        narrower: [],
        anchors: [],
      }),
    });

    renderPage("scene", "/scenes/madchester");

    expect(document.querySelector('[data-slot="facet-pill-row"]')).toBeNull();
    expect(
      screen.queryByRole("heading", { name: "Around this scene" }),
    ).toBeNull();
    expect(screen.getByRole("heading", { name: "Artists" })).toBeVisible();
  });

  it("uses the label section titles", () => {
    mockPage({ data: label() });

    renderPage("label", "/labels/factory-records");

    expect(useEntityPage).toHaveBeenCalledWith("label", "factory-records");
    expect(screen.getByRole("heading", { name: "Roster" })).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Top releases" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Scenes it anchors" }),
    ).toBeInTheDocument();
  });

  it("seeds the radio with the canonical slug when the URL is an alias", async () => {
    mockPage({ data: scene() });
    vi.mocked(startShapedRadio).mockResolvedValue(null);

    renderPage("scene", "/scenes/baggy");

    fireEvent.click(screen.getByRole("button", { name: "Play scene radio" }));

    await waitFor(() =>
      expect(startShapedRadio).toHaveBeenCalledWith(
        "seeded",
        "facet",
        "scene:madchester",
      ),
    );
  });

  it("shares and copies the canonical page link when the URL is an alias", async () => {
    viewportState.isDesktop = true;
    mockPage({ data: scene() });
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    let sharePayload: SharePayload | null = null;
    const onShare = (event: Event) => {
      sharePayload = (event as CustomEvent<SharePayload>).detail;
    };
    window.addEventListener(SHARE_REQUEST_EVENT, onShare);

    try {
      renderPage("scene", "/scenes/baggy");

      fireEvent.click(screen.getByRole("button", { name: "Share scene" }));
      expect(sharePayload).toMatchObject({
        kind: "scene",
        title: "Madchester",
        url: expect.stringMatching(/\/scenes\/madchester$/),
      });

      fireEvent.click(screen.getByRole("button", { name: "More" }));
      fireEvent.click(
        await screen.findByRole("menuitem", { name: "Copy link" }),
      );
      await waitFor(() =>
        expect(writeText).toHaveBeenCalledWith(
          expect.stringMatching(/\/scenes\/madchester$/),
        ),
      );
    } finally {
      window.removeEventListener(SHARE_REQUEST_EVENT, onShare);
    }
  });

  it("shows the first 12 members on mobile and all of them on desktop", () => {
    const members = Array.from({ length: 14 }, (_, index) =>
      member(index + 1, `Artist ${index + 1}`),
    );
    mockPage({ data: scene({ members }) });

    const { unmount } = renderPage("scene", "/scenes/madchester");
    expect(within(sectionByHeading("Artists")).queryByText("Artist 13")).toBe(
      null,
    );
    expect(
      within(sectionByHeading("Artists")).getByText("Artist 12"),
    ).toBeInTheDocument();
    unmount();

    viewportState.isDesktop = true;
    renderPage("scene", "/scenes/madchester");
    expect(
      within(sectionByHeading("Artists")).getByText("Artist 14"),
    ).toBeInTheDocument();
  });

  it("shows the first 12 albums on mobile and all of them on desktop", () => {
    const members = Array.from({ length: 14 }, (_, index) =>
      member(index + 1, `Artist ${index + 1}`, {
        top_albums: [
          { id: 1000 + index, name: `Album ${index + 1}`, year: "1990" },
        ],
      }),
    );
    mockPage({ data: scene({ members }) });

    const { unmount } = renderPage("scene", "/scenes/madchester");
    expect(
      within(sectionByHeading("Top albums")).getByText("Album 12"),
    ).toBeInTheDocument();
    expect(
      within(sectionByHeading("Top albums")).queryByText("Album 13"),
    ).toBeNull();
    unmount();

    viewportState.isDesktop = true;
    renderPage("scene", "/scenes/madchester");
    expect(
      within(sectionByHeading("Top albums")).getByText("Album 14"),
    ).toBeInTheDocument();
  });

  describe("context tiles", () => {
    function contextTile(name: RegExp) {
      const context = sectionByHeading("Around this scene");
      const button = within(context).getByRole("button", { name });
      const tile = button.closest("article");
      if (!tile) throw new Error("no tile article");
      return { button, tile };
    }

    function tileImages(tile: HTMLElement) {
      return Array.from(tile.querySelectorAll("img"));
    }

    it("shows the related scene's count and a mosaic of its top artists", () => {
      mockPage({
        data: scene({
          broader: {
            slug: "british-indie",
            name: "British indie",
            artist_count: 7,
            cover_url: null,
            top_artist_ids: [91, 92],
          },
        }),
      });

      renderPage("scene", "/scenes/madchester");

      const { button, tile } = contextTile(/^Part of\s*British indie/);
      expect(within(tile).getByText("7 artists")).toBeInTheDocument();
      expect(button).toHaveAccessibleName(
        expect.stringMatching(/^Part of\s*British indie\s*7 artists$/),
      );
      const images = tileImages(tile);
      expect(images).toHaveLength(2);
      [91, 92].forEach((id, index) => {
        expect(images[index]?.getAttribute("src")).toContain(
          `/artists/${id}/photo`,
        );
        expect(images[index]).toHaveAttribute("alt", "");
      });
      expect(images[0]?.closest('[aria-hidden="true"]')).not.toBeNull();
    });

    it("loads tile mosaics lazily and small, and the hero mosaic eagerly", () => {
      mockPage({
        data: scene({
          broader: {
            slug: "british-indie",
            name: "British indie",
            artist_count: 7,
            cover_url: null,
            top_artist_ids: [91, 92],
          },
        }),
      });

      renderPage("scene", "/scenes/madchester");

      const { tile } = contextTile(/^Part of\s*British indie/);
      expect(tileImages(tile)).toHaveLength(2);
      for (const image of tileImages(tile)) {
        expect(image).toHaveAttribute("loading", "lazy");
        expect(image.getAttribute("src")).toContain("size=256");
      }
      const hero = Array.from(document.querySelectorAll("img")).filter(
        (image) => !tile.contains(image),
      );
      const heroPhoto = hero.find(
        (image) => image.getAttribute("src")?.includes("/artists/1/photo"),
      );
      expect(heroPhoto).toBeDefined();
      expect(heroPhoto).not.toHaveAttribute("loading");
      expect(heroPhoto?.getAttribute("src")).toContain("size=640");
    });

    it("shows the related cover and falls back to the mosaic when it fails", () => {
      const cover = "/api/scenes/british-indie/cover";
      mockPage({
        data: scene({
          broader: {
            slug: "british-indie",
            name: "British indie",
            artist_count: 7,
            cover_url: cover,
            top_artist_ids: [93],
          },
        }),
      });

      renderPage("scene", "/scenes/madchester");

      const { tile } = contextTile(/^Part of\s*British indie/);
      const [image, ...rest] = tileImages(tile);
      expect(rest).toHaveLength(0);
      expect(image).toHaveAttribute("src", cover);
      expect(image).toHaveAttribute("alt", "");

      fireEvent.error(image!);

      const cells = tileImages(tile);
      expect(cells).toHaveLength(1);
      expect(cells[0]?.getAttribute("src")).toContain("/artists/93/photo");
    });

    it("renders a plain tile for a related scene with no members", () => {
      mockPage({
        data: scene({
          broader: {
            slug: "british-indie",
            name: "British indie",
            artist_count: 0,
            cover_url: null,
            top_artist_ids: [],
          },
        }),
      });

      renderPage("scene", "/scenes/madchester");

      const { button, tile } = contextTile(/^Part of\s*British indie/);
      expect(within(tile).queryByText(/artists?$/)).toBeNull();
      expect(button).toHaveAccessibleName(
        expect.stringMatching(/^Part of\s*British indie$/),
      );
      expect(tileImages(tile)).toHaveLength(0);
      expect(tile.querySelector(".explore-genre-card-overlay-image")).toBe(
        null,
      );
    });

    it("renders a plain tile for an old payload without the related fields", () => {
      mockPage({ data: scene() });

      renderPage("scene", "/scenes/madchester");

      const { tile } = contextTile(/^Part of\s*British indie/);
      expect(within(tile).queryByText(/artists?$/)).toBeNull();
      expect(tileImages(tile)).toHaveLength(0);
      expect(tile.querySelector(".explore-genre-card-overlay-image")).toBe(
        null,
      );
    });

    it("keeps the backdrop but hides the count when the count is missing", () => {
      mockPage({
        data: scene({
          anchors: [
            {
              slug: "factory-records",
              name: "Factory Records",
              top_artist_ids: [94],
            },
          ],
        }),
      });

      renderPage("scene", "/scenes/madchester");

      const { tile } = contextTile(/^Label\s*Factory Records/);
      expect(within(tile).queryByText(/artists?$/)).toBeNull();
      const images = tileImages(tile);
      expect(images).toHaveLength(1);
      expect(images[0]?.getAttribute("src")).toContain("/artists/94/photo");
    });
  });

  it("shares on desktop as a secondary action", () => {
    viewportState.isDesktop = true;
    mockPage({ data: scene() });

    renderPage("scene", "/scenes/madchester");

    const secondary = screen.getByRole("group", {
      name: "Secondary scene actions",
    });
    expect(
      within(secondary).getByRole("button", { name: "Share scene" }),
    ).toHaveTextContent("Share");
  });

  describe("your listening", () => {
    const HEARD = [
      member(1, "Happy Mondays"),
      member(9, "Inspiral Carpets", { album_count: 5 }),
    ];
    const NEW = [member(3, "Northside"), member(10, "The Charlatans")];

    function artistFilter() {
      return within(sectionByHeading("Artists")).getByRole("radiogroup");
    }

    it("hides the line and the filter without a summary", () => {
      mockPage({ data: scene() });

      renderPage("scene", "/scenes/madchester");

      expect(screen.queryByTestId("facet-listening-line")).toBeNull();
      expect(
        within(sectionByHeading("Artists")).queryByRole("radiogroup"),
      ).toBeNull();
      expect(
        within(sectionByHeading("Artists")).getByText("Happy Mondays"),
      ).toBeInTheDocument();
    });

    it("asks for the canonical facet and shows the line after the pills", () => {
      mockPage({ data: scene() });
      mockSummary(summary());

      renderPage("scene", "/scenes/baggy");

      expect(useFacetSummary).toHaveBeenCalledWith("scene", "madchester");
      const line = screen.getByTestId("facet-listening-line");
      expect(line).toHaveTextContent(
        "12 plays and 2 of 23 artists heard in the last 90 days",
      );
      expect(line).toHaveTextContent("20 new to you");
      const pills = document.querySelector('[data-slot="facet-pill-row"]');
      expect(pills).not.toBeNull();
      expect(
        pills!.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
    });

    it("switches the list to the filtered fetch and back to the loaded members", async () => {
      mockPage({ data: scene() });
      mockSummary(summary());
      mockFiltered({ heard: { artists: HEARD }, new: { artists: NEW } });

      renderPage("scene", "/scenes/madchester");

      const chips = artistFilter();
      expect(within(chips).getByRole("radio", { name: "All" })).toBeChecked();
      expect(useFacetArtists).toHaveBeenLastCalledWith(
        "scene",
        "madchester",
        "all",
      );

      fireEvent.click(within(chips).getByRole("radio", { name: "Heard" }));
      expect(useFacetArtists).toHaveBeenLastCalledWith(
        "scene",
        "madchester",
        "heard",
      );
      let artists = sectionByHeading("Artists");
      expect(within(artists).getByText("Inspiral Carpets")).toBeInTheDocument();
      expect(within(artists).getByText("5 albums")).toBeInTheDocument();
      expect(within(artists).queryByText("The Stone Roses")).toBeNull();

      fireEvent.click(
        within(artistFilter()).getByRole("radio", { name: "New to you" }),
      );
      artists = sectionByHeading("Artists");
      expect(within(artists).getByText("The Charlatans")).toBeInTheDocument();
      expect(within(artists).queryByText("Inspiral Carpets")).toBeNull();

      fireEvent.click(
        within(artistFilter()).getByRole("radio", { name: "All" }),
      );
      artists = sectionByHeading("Artists");
      expect(within(artists).getByText("The Stone Roses")).toBeInTheDocument();
      expect(within(artists).queryByText("The Charlatans")).toBeNull();
      expect(useFacetArtists).toHaveBeenLastCalledWith(
        "scene",
        "madchester",
        "all",
      );
      // Albums stay built from the loaded members.
      expect(
        within(sectionByHeading("Top albums")).getByText("Bummed"),
      ).toBeInTheDocument();
    });

    it("shows a visible all-time caption while the filter is shown", () => {
      mockPage({ data: scene() });
      mockSummary(summary());

      renderPage("scene", "/scenes/madchester");

      expect(
        within(sectionByHeading("Artists")).getByText("Filters: all time"),
      ).toBeVisible();
      expect(artistFilter()).toHaveAccessibleName(/all-time/i);
    });

    it("hides the filter when the summary has no plays", () => {
      mockPage({ data: scene() });
      mockSummary(summary({ plays: 0, heard_artists: 2 }));

      renderPage("scene", "/scenes/madchester");

      expect(screen.getByTestId("facet-listening-line")).toBeInTheDocument();
      expect(
        within(sectionByHeading("Artists")).queryByRole("radiogroup"),
      ).toBeNull();
      expect(screen.queryByText("Filters: all time")).toBeNull();
    });

    it("hides New to you when every artist has been heard", () => {
      mockPage({ data: scene() });
      mockSummary(summary({ new_artists: 0 }));

      renderPage("scene", "/scenes/madchester");

      const chips = artistFilter();
      expect(within(chips).getByRole("radio", { name: "Heard" })).toBeVisible();
      expect(
        within(chips).queryByRole("radio", { name: "New to you" }),
      ).toBeNull();
    });

    it("shows the empty copy for an empty filtered result", () => {
      mockPage({ data: scene() });
      mockSummary(summary());
      mockFiltered({ heard: { artists: [] } });

      renderPage("scene", "/scenes/madchester");
      fireEvent.click(
        within(artistFilter()).getByRole("radio", { name: "Heard" }),
      );

      const artists = sectionByHeading("Artists");
      expect(
        within(artists).getByText(
          "You have not played any of these artists yet.",
        ),
      ).toBeInTheDocument();
      expect(within(artists).queryByText("Happy Mondays")).toBeNull();
      // The control stays so the listener can go back.
      expect(within(artists).getByRole("radio", { name: "All" })).toBeVisible();
    });

    it("does not show the loaded members while the filtered list loads", () => {
      mockPage({ data: scene() });
      mockSummary(summary());
      mockFiltered({});

      renderPage("scene", "/scenes/madchester");
      fireEvent.click(
        within(artistFilter()).getByRole("radio", { name: "Heard" }),
      );

      const artists = sectionByHeading("Artists");
      expect(within(artists).queryByText("Happy Mondays")).toBeNull();
      expect(within(artists).getByTestId("loading-state")).toBeInTheDocument();
    });

    it("offers a retry when the filtered list fails", () => {
      const refetch = vi.fn();
      mockPage({ data: scene() });
      mockSummary(summary());
      mockFiltered({ heard: { error: "Server error", refetch } });

      renderPage("scene", "/scenes/madchester");
      fireEvent.click(
        within(artistFilter()).getByRole("radio", { name: "Heard" }),
      );

      fireEvent.click(
        within(sectionByHeading("Artists")).getByRole("button", {
          name: "Retry",
        }),
      );
      expect(refetch).toHaveBeenCalled();
    });

    it("shows the first 12 filtered artists on mobile", () => {
      const many = Array.from({ length: 14 }, (_, index) =>
        member(100 + index, `Heard ${index + 1}`),
      );
      mockPage({ data: scene() });
      mockSummary(summary());
      mockFiltered({ heard: { artists: many } });

      renderPage("scene", "/scenes/madchester");
      fireEvent.click(
        within(artistFilter()).getByRole("radio", { name: "Heard" }),
      );

      const artists = sectionByHeading("Artists");
      expect(within(artists).getByText("Heard 12")).toBeInTheDocument();
      expect(within(artists).queryByText("Heard 13")).toBeNull();
    });
  });
});
