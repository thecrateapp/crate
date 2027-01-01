import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes, useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { apiMock, toastMock, taskStore, taskEventIds, ApiErrorMock } =
  vi.hoisted(() => {
    const EMPTY = {
      events: [] as { id: number }[],
      done: null as { status: string } | null,
      connected: true,
      reset: () => {},
    };
    const listeners = new Set<() => void>();
    return {
      apiMock: vi.fn(),
      toastMock: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
      taskStore: {
        EMPTY,
        state: EMPTY,
        subscribe(listener: () => void) {
          listeners.add(listener);
          return () => listeners.delete(listener);
        },
        get() {
          return taskStore.state;
        },
        set(next: typeof EMPTY) {
          taskStore.state = next;
          listeners.forEach((listener) => listener());
        },
      },
      taskEventIds: [] as (string | null)[],
      ApiErrorMock: class ApiErrorMock extends Error {
        constructor(
          public status: number,
          message: string,
        ) {
          super(message);
        }
      },
    };
  });

vi.mock("@/lib/api", () => ({ api: apiMock, ApiError: ApiErrorMock }));
vi.mock("sonner", () => ({ toast: toastMock }));
vi.mock("@/hooks/use-task-events", async () => {
  const { useSyncExternalStore } = await import("react");
  return {
    useTaskEvents: (taskId: string | null) => {
      taskEventIds.push(taskId);
      return useSyncExternalStore(taskStore.subscribe, taskStore.get);
    },
  };
});

import { renderWithAdminProviders } from "@/test/render-with-admin-providers";
import type {
  DiscographyBatch,
  DiscographyItem,
  DiscographyView,
} from "@/components/acquisition/discography/discographyTypes";

import { SoulseekDiscography } from "./SoulseekDiscography";

const MBID = "11111111-1111-4111-8111-111111111111";
const BATCH_ID = "22222222-2222-4222-8222-222222222222";

const VIEW: DiscographyView = {
  artist_mbid: MBID,
  artist_name: "Sonic Youth",
  local_artist_name: "Sonic Youth",
  max_albums: 50,
  release_groups: [
    {
      release_group_mbid: "rg-daydream",
      title: "Daydream Nation",
      primary_type: "Album",
      secondary_types: [],
      first_release_date: "1988-10-18",
      year: "1988",
      in_library: false,
      local_album_id: null,
      local_quality: null,
      default_selected: true,
    },
    {
      release_group_mbid: "rg-bad-moon",
      title: "Bad Moon Rising",
      primary_type: "EP",
      secondary_types: [],
      first_release_date: "1985-03-01",
      year: "1985",
      in_library: false,
      local_album_id: null,
      local_quality: null,
      default_selected: true,
    },
    {
      release_group_mbid: "rg-goo",
      title: "Goo",
      primary_type: "Album",
      secondary_types: [],
      first_release_date: "1990-06-26",
      year: "1990",
      in_library: true,
      local_album_id: 7,
      local_quality: { format: "mp3", bit_depth: null },
      default_selected: false,
    },
    {
      release_group_mbid: "rg-live",
      title: "Live at CBGB",
      primary_type: "Album",
      secondary_types: ["Live"],
      first_release_date: "2001-01-01",
      year: "2001",
      in_library: false,
      local_album_id: null,
      local_quality: null,
      default_selected: false,
    },
  ],
};

function candidate(
  username: string,
  quality: string,
  audio = 10,
  cannotComplete = false,
) {
  return {
    username,
    folder: `Music\\Sonic Youth\\${username}`,
    audio_count: audio,
    expected_track_count: 10,
    quality,
    ...(cannotComplete ? { cannot_complete: true } : {}),
  };
}

function item(
  id: number,
  title: string,
  status: DiscographyItem["status"],
  extra: Partial<DiscographyItem> = {},
): DiscographyItem {
  return {
    id,
    batch_id: BATCH_ID,
    position: id,
    release_group_mbid: `rg-${id}`,
    title,
    primary_type: "Album",
    secondary_types: [],
    first_release_date: "1988-10-18",
    local_album_id: null,
    upgrade: false,
    status,
    edition_track_counts: null,
    search_id: null,
    search_started_at: null,
    search_query_index: 0,
    candidates: [],
    selected_candidate: null,
    download_task_id: null,
    result: null,
    error: null,
    updated_at: null,
    ...extra,
  };
}

function batch(
  status: DiscographyBatch["status"],
  items: DiscographyItem[],
  extra: Partial<DiscographyBatch> = {},
): DiscographyBatch {
  return {
    id: BATCH_ID,
    artist_name: "Sonic Youth",
    artist_mbid: MBID,
    library_artist_id: null,
    status,
    task_id: "task-1",
    created_by: 1,
    next_search_at: null,
    last_dispatched_at: null,
    error: null,
    created_at: null,
    updated_at: null,
    items,
    ...extra,
  };
}

const REVIEW_BATCH = batch("review", [
  item(1, "Daydream Nation", "found", {
    candidates: [
      candidate("peer-a", "FLAC 16/44"),
      candidate("peer-b", "MP3 320"),
    ],
  }),
  item(2, "Washing Machine", "doubtful", {
    candidates: [candidate("peer-c", "MP3 320", 9)],
  }),
  item(3, "Murray Street", "not_found"),
]);

interface Routes_ {
  discography?: () => unknown;
  batch?: () => unknown;
  task?: () => unknown;
  post?: Record<string, () => unknown>;
}

function routeApi(routes: Routes_ = {}) {
  apiMock.mockImplementation(async (url: string, method = "GET") => {
    if (method === "GET" && url.includes("/discography?artist_name=")) {
      return (routes.discography ?? (() => VIEW))();
    }
    if (
      method === "GET" &&
      url === `/api/acquisition/discography/${BATCH_ID}`
    ) {
      return (routes.batch ?? (() => REVIEW_BATCH))();
    }
    if (method === "GET" && url.startsWith("/api/tasks/")) {
      return (routes.task ?? (() => ({ id: "task-1", status: "running" })))();
    }
    const key = `${method} ${url}`;
    if (routes.post && key in routes.post) return routes.post[key]!();
    throw new Error(`Unexpected ${key}`);
  });
}

function Location() {
  return <div data-testid="location">{useLocation().pathname}</div>;
}

function renderPage(route: string) {
  return renderWithAdminProviders(
    <>
      <Routes>
        <Route
          path="/download/discography/new"
          element={<SoulseekDiscography />}
        />
        <Route
          path="/download/discography/:batchId"
          element={<SoulseekDiscography />}
        />
      </Routes>
      <Location />
    </>,
    { route },
  );
}

const NEW_ROUTE = `/download/discography/new?mbid=${MBID}&artist=Sonic%20Youth&artistId=5`;
const BATCH_ROUTE = `/download/discography/${BATCH_ID}`;

beforeEach(() => {
  apiMock.mockReset();
  Object.values(toastMock).forEach((fn) => fn.mockReset());
  taskEventIds.length = 0;
  taskStore.state = taskStore.EMPTY;
  routeApi();
});

describe("SoulseekDiscography selection", () => {
  it("preselects albums and EPs and leaves owned albums unchecked", async () => {
    renderPage(NEW_ROUTE);
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "Soulseek discography",
      }),
    ).toBeInTheDocument();
    expect(await screen.findByText("Daydream Nation")).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Daydream Nation" }),
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Bad Moon Rising" }),
    ).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Goo" })).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Live at CBGB" }),
    ).not.toBeChecked();
    expect(screen.getByText("In library")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Search 2 albums on Soulseek" }),
    ).toBeEnabled();
    // Only owned albums offer the better-quality switch.
    expect(
      screen.getAllByRole("switch", { name: /Search better quality/ }),
    ).toHaveLength(1);
  });

  it("shows the batch limit and the current selection count", async () => {
    renderPage(NEW_ROUTE);
    await screen.findByText("Daydream Nation");
    expect(screen.getByText("2 / 50 selected")).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Live at CBGB" }),
    );
    expect(screen.getByText("3 / 50 selected")).toBeInTheDocument();
  });

  it("caps the default selection at the batch limit", async () => {
    routeApi({
      discography: () => ({ ...VIEW, max_albums: 1 }),
    });
    renderPage(NEW_ROUTE);
    await screen.findByText("Daydream Nation");
    expect(screen.getByText("1 / 1 selected")).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Daydream Nation" }),
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Bad Moon Rising" }),
    ).not.toBeChecked();
    expect(
      screen.getByRole("button", { name: "Search 1 albums on Soulseek" }),
    ).toBeEnabled();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("disables the search with an explanation when the selection exceeds the limit", async () => {
    const user = userEvent.setup();
    routeApi({
      discography: () => ({ ...VIEW, max_albums: 2 }),
    });
    renderPage(NEW_ROUTE);
    await screen.findByText("Daydream Nation");
    await user.click(screen.getByRole("checkbox", { name: "Live at CBGB" }));

    expect(screen.getByText("3 / 2 selected")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "A batch holds at most 2 albums. Deselect 1 to continue.",
    );
    expect(
      screen.getByRole("button", { name: "Search 3 albums on Soulseek" }),
    ).toBeDisabled();

    await user.click(screen.getByRole("checkbox", { name: "Live at CBGB" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Search 2 albums on Soulseek" }),
    ).toBeEnabled();
  });

  it("counts a better-quality upgrade against the limit", async () => {
    const user = userEvent.setup();
    routeApi({
      discography: () => ({ ...VIEW, max_albums: 2 }),
    });
    renderPage(NEW_ROUTE);
    await screen.findByText("Daydream Nation");
    await user.click(
      screen.getByRole("switch", { name: /Search better quality.*Goo/ }),
    );
    expect(screen.getByText("3 / 2 selected")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Search 3 albums on Soulseek" }),
    ).toBeDisabled();
  });

  it("keeps the owned album checkbox disabled and driven by better quality", async () => {
    const user = userEvent.setup();
    renderPage(NEW_ROUTE);
    await screen.findByText("Daydream Nation");
    const goo = screen.getByRole("checkbox", { name: "Goo" });
    expect(goo).toBeDisabled();
    expect(goo).not.toBeChecked();
    const toggle = screen.getByRole("switch", {
      name: /Search better quality.*Goo/,
    });
    await user.click(toggle);
    expect(goo).toBeDisabled();
    expect(goo).toBeChecked();
    expect(
      screen.getByRole("button", { name: "Search 3 albums on Soulseek" }),
    ).toBeEnabled();
    await user.click(toggle);
    expect(goo).toBeDisabled();
    expect(goo).not.toBeChecked();
  });

  it("offers a retry when MusicBrainz lists no albums", async () => {
    const user = userEvent.setup();
    let empty = true;
    routeApi({
      discography: () => (empty ? { ...VIEW, release_groups: [] } : VIEW),
    });
    renderPage(NEW_ROUTE);
    expect(
      await screen.findByText("MusicBrainz lists no albums for this artist."),
    ).toBeInTheDocument();
    empty = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Daydream Nation")).toBeInTheDocument();
  });

  it("shows the MusicBrainz outage message with a retry action", async () => {
    const user = userEvent.setup();
    let fail = true;
    routeApi({
      discography: () => {
        if (fail)
          throw new ApiErrorMock(
            503,
            JSON.stringify({ detail: "MusicBrainz is not responding" }),
          );
        return VIEW;
      },
    });
    renderPage(NEW_ROUTE);
    expect(
      await screen.findByText(
        "MusicBrainz is not responding. Try again in a minute.",
      ),
    ).toBeInTheDocument();
    fail = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Daydream Nation")).toBeInTheDocument();
    const calls = apiMock.mock.calls.filter(([url]) =>
      String(url).includes("/discography?artist_name="),
    );
    expect(calls).toHaveLength(2);
  });

  it("creates a batch with the checked albums and opens it", async () => {
    const user = userEvent.setup();
    const create = vi.fn(() => ({ batch_id: BATCH_ID, task_id: "task-1" }));
    routeApi({ post: { "POST /api/acquisition/discography": create } });
    renderPage(NEW_ROUTE);
    await screen.findByText("Daydream Nation");

    await user.click(
      screen.getByRole("switch", { name: /Search better quality.*Goo/ }),
    );
    await user.click(
      screen.getByRole("button", { name: "Search 3 albums on Soulseek" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/api/acquisition/discography",
        "POST",
        {
          artist_mbid: MBID,
          artist_name: "Sonic Youth",
          library_artist_id: 5,
          items: [
            { release_group_mbid: "rg-daydream", upgrade: false },
            { release_group_mbid: "rg-bad-moon", upgrade: false },
            { release_group_mbid: "rg-goo", upgrade: true },
          ],
        },
      ),
    );
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent(
        `/download/discography/${BATCH_ID}`,
      ),
    );
  });

  it("opens the existing batch on conflict", async () => {
    const user = userEvent.setup();
    routeApi({
      post: {
        "POST /api/acquisition/discography": () => {
          throw new ApiErrorMock(
            409,
            JSON.stringify({
              detail:
                "An active discography batch already exists for this artist",
              batch_id: BATCH_ID,
            }),
          );
        },
      },
    });
    renderPage(NEW_ROUTE);
    await screen.findByText("Daydream Nation");
    await user.click(
      screen.getByRole("button", { name: "Search 2 albums on Soulseek" }),
    );
    await waitFor(() =>
      expect(toastMock.info).toHaveBeenCalledWith(
        "This artist already has an active batch",
      ),
    );
    await waitFor(() =>
      expect(screen.getByTestId("location")).toHaveTextContent(
        `/download/discography/${BATCH_ID}`,
      ),
    );
  });
});

describe("SoulseekDiscography batch", () => {
  it("shows found, doubtful and not found items with their candidate", async () => {
    renderPage(BATCH_ROUTE);
    const found = (await screen.findByText("Daydream Nation")).closest("li")!;
    expect(within(found).getByText("Found")).toBeInTheDocument();
    expect(within(found).getByText(/peer-a/)).toBeInTheDocument();
    expect(within(found).getByText(/FLAC 16\/44/)).toBeInTheDocument();
    expect(within(found).getByText(/10\/10 tracks/)).toBeInTheDocument();

    const doubtful = screen.getByText("Washing Machine").closest("li")!;
    expect(within(doubtful).getByText("Doubtful")).toBeInTheDocument();
    expect(within(doubtful).getByText(/9\/10 tracks/)).toBeInTheDocument();

    const missing = screen.getByText("Murray Street").closest("li")!;
    expect(within(missing).getByText("Not found")).toBeInTheDocument();
    expect(within(missing).queryByRole("checkbox")).not.toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Daydream Nation" }),
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: "Washing Machine" }),
    ).not.toBeChecked();
  });

  it("warns about an incomplete candidate and does not preselect it", async () => {
    const user = userEvent.setup();
    routeApi({
      batch: () =>
        batch("review", [
          item(1, "Daydream Nation", "found", {
            candidates: [candidate("peer-a", "FLAC 16/44", 6, true)],
          }),
          item(2, "Goo", "found", {
            candidates: [candidate("peer-b", "MP3 320")],
          }),
        ]),
    });
    renderPage(BATCH_ROUTE);
    const row = (await screen.findByText("Daydream Nation")).closest("li")!;
    expect(
      within(row).getByText(/fewer audio files than the album needs/),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: "Daydream Nation" }),
    ).not.toBeChecked();
    const clean = screen.getByText("Goo").closest("li")!;
    expect(
      within(clean).queryByText(/fewer audio files than the album needs/),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Goo" })).toBeChecked();
    expect(
      screen.getByRole("button", { name: "Download 1 albums" }),
    ).toBeEnabled();

    // The admin may still choose it.
    await user.click(screen.getByRole("checkbox", { name: "Daydream Nation" }));
    expect(
      screen.getByRole("button", { name: "Download 2 albums" }),
    ).toBeEnabled();
  });

  it("does not preselect an item when switching to an incomplete candidate", async () => {
    const user = userEvent.setup();
    routeApi({
      batch: () =>
        batch("review", [
          item(1, "Daydream Nation", "found", {
            candidates: [
              candidate("peer-a", "FLAC 16/44"),
              candidate("peer-b", "MP3 320", 6, true),
            ],
          }),
        ]),
    });
    renderPage(BATCH_ROUTE);
    await screen.findByText("Daydream Nation");
    expect(
      screen.getByRole("checkbox", { name: "Daydream Nation" }),
    ).toBeChecked();
    expect(
      screen.queryByText(/fewer audio files than the album needs/),
    ).not.toBeInTheDocument();

    await user.click(
      screen.getByRole("combobox", { name: "Candidate for Daydream Nation" }),
    );
    await user.click(
      await screen.findByRole("option", { name: /peer-b.*incomplete/ }),
    );
    expect(
      screen.getByText(/fewer audio files than the album needs/),
    ).toBeInTheDocument();
  });

  it("changes the candidate and downloads the selected albums", async () => {
    const user = userEvent.setup();
    const download = vi.fn(() => ({
      task_id: "task-2",
      status: "queued",
      deduplicated: false,
    }));
    routeApi({
      post: {
        [`POST /api/acquisition/discography/${BATCH_ID}/download`]: download,
      },
    });
    renderPage(BATCH_ROUTE);
    await screen.findByText("Daydream Nation");

    await user.click(
      screen.getByRole("combobox", { name: "Candidate for Daydream Nation" }),
    );
    await user.click(await screen.findByRole("option", { name: /peer-b/ }));
    await user.click(screen.getByRole("checkbox", { name: "Washing Machine" }));
    await user.click(screen.getByRole("button", { name: "Download 2 albums" }));

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        `/api/acquisition/discography/${BATCH_ID}/download`,
        "POST",
        {
          selections: [
            { item_id: 1, candidate_index: 1 },
            { item_id: 2, candidate_index: 0 },
          ],
        },
      ),
    );
  });

  it("toasts and refetches when the download start conflicts", async () => {
    const user = userEvent.setup();
    routeApi({
      post: {
        [`POST /api/acquisition/discography/${BATCH_ID}/download`]: () => {
          throw new ApiErrorMock(
            409,
            JSON.stringify({ detail: "The batch is not in review" }),
          );
        },
      },
    });
    renderPage(BATCH_ROUTE);
    await screen.findByText("Daydream Nation");
    const before = apiMock.mock.calls.filter(
      ([url]) => url === `/api/acquisition/discography/${BATCH_ID}`,
    ).length;
    await user.click(screen.getByRole("button", { name: "Download 1 albums" }));
    await waitFor(() =>
      expect(toastMock.error).toHaveBeenCalledWith(
        "The batch is not in review",
      ),
    );
    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(
          ([url]) => url === `/api/acquisition/discography/${BATCH_ID}`,
        ).length,
      ).toBeGreaterThan(before),
    );
  });

  it("refreshes the batch when its task reports progress", async () => {
    let searched = 1;
    routeApi({
      batch: () =>
        batch("searching", [
          item(1, "Daydream Nation", searched > 1 ? "found" : "searching"),
        ]),
    });
    renderPage(BATCH_ROUTE);
    const row = (await screen.findByText("Daydream Nation")).closest("li")!;
    expect(within(row).getByText("Searching")).toBeInTheDocument();
    expect(taskEventIds).toContain("task-1");

    searched = 2;
    act(() => {
      taskStore.set({ ...taskStore.EMPTY, events: [{ id: 1 }] });
    });
    await waitFor(() =>
      expect(
        within(screen.getByText("Daydream Nation").closest("li")!).getByText(
          "Found",
        ),
      ).toBeInTheDocument(),
    );
  });

  it("polls an active batch even when its task emits no events", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let searched = 1;
      routeApi({
        batch: () =>
          batch("searching", [
            item(1, "Daydream Nation", searched > 1 ? "found" : "pending"),
          ]),
      });
      renderPage(BATCH_ROUTE);
      const row = (await screen.findByText("Daydream Nation")).closest("li")!;
      expect(within(row).getByText("Pending")).toBeInTheDocument();

      searched = 2;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5_000);
      });
      await waitFor(() =>
        expect(
          within(screen.getByText("Daydream Nation").closest("li")!).getByText(
            "Found",
          ),
        ).toBeInTheDocument(),
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it("stops polling once the batch is no longer active", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      routeApi({
        batch: () =>
          batch("review", [
            item(1, "Daydream Nation", "found", {
              candidates: [candidate("peer-a", "FLAC 16/44")],
            }),
          ]),
      });
      renderPage(BATCH_ROUTE);
      await screen.findByText("Daydream Nation");
      const batchCalls = () =>
        apiMock.mock.calls.filter(
          ([url]) => url === `/api/acquisition/discography/${BATCH_ID}`,
        ).length;
      const before = batchCalls();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(15_000);
      });
      expect(batchCalls()).toBe(before);
    } finally {
      vi.useRealTimers();
    }
  });

  it("hides download controls while the batch is searching", async () => {
    routeApi({
      batch: () =>
        batch("searching", [
          item(1, "Daydream Nation", "found", {
            candidates: [candidate("peer-a", "FLAC 16/44")],
          }),
          item(2, "Washing Machine", "searching"),
          item(3, "Murray Street", "pending"),
        ]),
    });
    renderPage(BATCH_ROUTE);
    await screen.findByText("Daydream Nation");
    expect(
      screen.queryByRole("button", { name: /^Download/ }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toBeInTheDocument();
    expect(
      screen.queryByText("This batch stopped before finishing."),
    ).not.toBeInTheDocument();
  });

  it("shows the download progress of each item", async () => {
    routeApi({
      batch: () =>
        batch("downloading", [
          item(1, "Daydream Nation", "completed"),
          item(2, "Washing Machine", "downloading"),
          item(3, "Murray Street", "queued"),
          item(4, "Goo", "failed", { error: "peer went offline" }),
        ]),
    });
    renderPage(BATCH_ROUTE);
    await screen.findByText("Daydream Nation");
    const rows: [string, string][] = [
      ["Daydream Nation", "Completed"],
      ["Washing Machine", "Downloading"],
      ["Murray Street", "Queued"],
      ["Goo", "Failed"],
    ];
    for (const [title, label] of rows)
      expect(
        within(screen.getByText(title).closest("li")!).getByText(label),
      ).toBeInTheDocument();
    expect(screen.getByText("peer went offline")).toBeInTheDocument();
    expect(
      screen.getByRole("progressbar", { name: "Download progress" }),
    ).toHaveAttribute("aria-valuenow", "50");
  });

  it("totals the albums of the batch by status under the counter", async () => {
    routeApi({
      batch: () =>
        batch("downloading", [
          item(1, "Daydream Nation", "completed"),
          item(2, "Washing Machine", "completed"),
          item(3, "Murray Street", "downloading"),
          item(4, "Goo", "queued"),
          item(5, "Sister", "queued"),
          item(6, "Evol", "failed"),
          item(7, "Confusion", "not_found"),
        ]),
    });
    renderPage(BATCH_ROUTE);
    const summary = await screen.findByRole("region", {
      name: "Download progress",
    });
    expect(
      within(summary).getByText("3 of 6 albums finished"),
    ).toBeInTheDocument();
    const totals = Object.fromEntries(
      within(summary)
        .getAllByRole("term")
        .map((term) => [
          term.textContent,
          term.nextElementSibling?.textContent,
        ]),
    );
    expect(totals).toEqual({
      Completed: "2",
      Downloading: "1",
      Queued: "2",
      Failed: "1",
    });
  });

  it("renders an unknown item status without crashing", async () => {
    routeApi({
      batch: () =>
        batch("downloading", [
          item(1, "Daydream Nation", "mystery" as DiscographyItem["status"]),
        ]),
    });
    renderPage(BATCH_ROUTE);
    const row = (await screen.findByText("Daydream Nation")).closest("li")!;
    expect(within(row).getByText("mystery")).toBeInTheDocument();
  });

  it("offers to resume a batch whose task stopped", async () => {
    const user = userEvent.setup();
    let task = "task-1";
    routeApi({
      batch: () =>
        batch("downloading", [item(1, "Daydream Nation", "downloading")], {
          task_id: task,
        }),
      task: () => ({
        id: task,
        status: task === "task-1" ? "failed" : "running",
      }),
      post: {
        [`POST /api/acquisition/discography/${BATCH_ID}/resume`]: () => {
          task = "task-2";
          return { task_id: "task-2", status: "queued", deduplicated: false };
        },
      },
    });
    renderPage(BATCH_ROUTE);
    expect(
      await screen.findByText("This batch stopped before finishing."),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Resume" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        `/api/acquisition/discography/${BATCH_ID}/resume`,
        "POST",
      ),
    );
    await waitFor(() => expect(taskEventIds).toContain("task-2"));
    await waitFor(() =>
      expect(
        screen.queryByText("This batch stopped before finishing."),
      ).not.toBeInTheDocument(),
    );
  });

  it.each(["searching", "review", "downloading"] as const)(
    "cancels a %s batch after confirmation",
    async (status) => {
      const user = userEvent.setup();
      let current: DiscographyBatch["status"] = status;
      const cancel = vi.fn(() => {
        current = "cancelled";
        return batch("cancelled", REVIEW_BATCH.items);
      });
      routeApi({
        batch: () => batch(current, REVIEW_BATCH.items),
        post: {
          [`POST /api/acquisition/discography/${BATCH_ID}/cancel`]: cancel,
        },
      });
      renderPage(BATCH_ROUTE);
      await screen.findByText("Daydream Nation");

      await user.click(screen.getByRole("button", { name: "Cancel batch" }));
      const dialog = await screen.findByRole("alertdialog");
      expect(
        within(dialog).getByText("Cancel this batch?"),
      ).toBeInTheDocument();
      expect(
        within(dialog).getByText(
          "Albums already downloading will finish; the rest are skipped.",
        ),
      ).toBeInTheDocument();
      expect(cancel).not.toHaveBeenCalled();
      await user.click(
        within(dialog).getByRole("button", { name: "Cancel batch" }),
      );

      await waitFor(() => expect(cancel).toHaveBeenCalledTimes(1));
      await waitFor(() =>
        expect(toastMock.success).toHaveBeenCalledWith("Batch cancelled"),
      );
      expect(
        await screen.findByText("This batch was cancelled."),
      ).toBeInTheDocument();
      expect(
        screen.queryByRole("button", { name: "Cancel batch" }),
      ).not.toBeInTheDocument();
    },
  );

  it("refetches the task after cancelling a batch", async () => {
    const user = userEvent.setup();
    let current: DiscographyBatch["status"] = "searching";
    const taskCalls = () =>
      apiMock.mock.calls.filter(([url]) => url === "/api/tasks/task-1").length;
    routeApi({
      batch: () => batch(current, REVIEW_BATCH.items),
      post: {
        [`POST /api/acquisition/discography/${BATCH_ID}/cancel`]: () => {
          current = "cancelled";
          return batch("cancelled", REVIEW_BATCH.items);
        },
      },
    });
    renderPage(BATCH_ROUTE);
    await screen.findByText("Daydream Nation");
    await waitFor(() => expect(taskCalls()).toBeGreaterThan(0));
    const before = taskCalls();

    await user.click(screen.getByRole("button", { name: "Cancel batch" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Cancel batch" }),
    );

    await waitFor(() => expect(taskCalls()).toBeGreaterThan(before));
  });

  it("keeps the batch when the cancel dialog is dismissed", async () => {
    const user = userEvent.setup();
    const cancel = vi.fn();
    routeApi({
      post: {
        [`POST /api/acquisition/discography/${BATCH_ID}/cancel`]: cancel,
      },
    });
    renderPage(BATCH_ROUTE);
    await screen.findByText("Daydream Nation");
    await user.click(screen.getByRole("button", { name: "Cancel batch" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Keep batch" }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
    );
    expect(cancel).not.toHaveBeenCalled();
  });

  it("toasts the error and refetches when the cancel fails", async () => {
    const user = userEvent.setup();
    routeApi({
      post: {
        [`POST /api/acquisition/discography/${BATCH_ID}/cancel`]: () => {
          throw new ApiErrorMock(
            409,
            JSON.stringify({ detail: "batch is done" }),
          );
        },
      },
    });
    renderPage(BATCH_ROUTE);
    await screen.findByText("Daydream Nation");
    const before = apiMock.mock.calls.filter(
      ([url]) => url === `/api/acquisition/discography/${BATCH_ID}`,
    ).length;
    await user.click(screen.getByRole("button", { name: "Cancel batch" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Cancel batch" }),
    );
    await waitFor(() =>
      expect(toastMock.error).toHaveBeenCalledWith("batch is done"),
    );
    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(
          ([url]) => url === `/api/acquisition/discography/${BATCH_ID}`,
        ).length,
      ).toBeGreaterThan(before),
    );
  });

  it("offers no cancel action for a finished batch", async () => {
    routeApi({ batch: () => batch("done", REVIEW_BATCH.items) });
    renderPage(BATCH_ROUTE);
    await screen.findByText("Daydream Nation");
    expect(
      screen.queryByRole("button", { name: "Cancel batch" }),
    ).not.toBeInTheDocument();
  });
});

const LIVE_STATUS = {
  phase: "trying",
  attempt: 2,
  attempts: 4,
  username: "peer-b",
  previous_reason: "stalled",
  last_resort: false,
  folder: "Music\\Sonic Youth\\Goo",
  quality: "FLAC 16/44",
  abandoned: [{ attempt: 1, username: "peer-a", reason: "stalled" }],
};

const LIVE_PROGRESS = {
  files_done: 3,
  files_failed: 0,
  files_total: 10,
  bytes_done: 150 * 1024 * 1024,
  bytes_total: 400 * 1024 * 1024,
  speed: 512 * 1024,
  attempt: 2,
  attempts: 4,
};

const TRANSFERS_URL = `/api/acquisition/discography/${BATCH_ID}/items/2/transfers`;

function transfer(
  filename: string,
  state: string,
  percent = 0,
): Record<string, unknown> {
  return {
    filename,
    path: `Music\\Sonic Youth\\Goo\\${filename}`,
    size: 1000,
    bytes_transferred: percent * 10,
    percent,
    speed: state === "downloading" ? 1024 : 0,
    state,
  };
}

const TRANSFERS = {
  item_id: 2,
  item_status: "downloading",
  live: true,
  slskd_available: true,
  phase: "trying",
  username: "peer-b",
  folder: "Music\\Sonic Youth\\Goo",
  quality: "FLAC 16/44",
  attempt: 2,
  attempts: 4,
  last_resort: false,
  abandoned: [
    { attempt: 1, username: "peer-a", reason: "stalled" },
    { attempt: 2, username: "peer-c", reason: "queued_timeout" },
  ],
  files: [
    transfer("01 Dirty Boots.flac", "completed", 100),
    transfer("02 Tunic.flac", "downloading", 42),
    transfer("03 Mary-Christ.flac", "queued"),
    transfer("04 Kool Thing.flac", "failed"),
    transfer("05 Mote.flac", "pending"),
  ],
  progress: LIVE_PROGRESS,
};

function liveBatch(extra: Partial<DiscographyBatch> = {}) {
  return batch(
    "downloading",
    [
      item(1, "Daydream Nation", "completed"),
      item(2, "Goo", "downloading", {
        result: { download_status: LIVE_STATUS },
        progress: LIVE_PROGRESS,
      }),
    ],
    { slskd_available: true, ...extra },
  );
}

function routeLive(
  transfers: () => unknown = () => TRANSFERS,
  batchExtra: Partial<DiscographyBatch> = {},
) {
  routeApi({ batch: () => liveBatch(batchExtra) });
  const base = apiMock.getMockImplementation()!;
  apiMock.mockImplementation(async (url: string, method = "GET") =>
    method === "GET" && url === TRANSFERS_URL ? transfers() : base(url, method),
  );
}

const transferCalls = () =>
  apiMock.mock.calls.filter(([url]) => url === TRANSFERS_URL).length;

describe("SoulseekDiscography downloads", () => {
  it("shows the real progress, speed and peer of a live download", async () => {
    routeLive();
    renderPage(BATCH_ROUTE);
    const row = (await screen.findByText("Goo")).closest("li")!;
    expect(within(row).getByText("peer-b")).toBeInTheDocument();
    expect(within(row).getByText("FLAC 16/44")).toBeInTheDocument();
    expect(within(row).getByText("Peer 2 of 4")).toBeInTheDocument();
    expect(within(row).getByText("512 KB/s")).toBeInTheDocument();
    expect(within(row).getByText("3 of 10 files")).toBeInTheDocument();
    expect(within(row).getByText("150 MB of 400 MB")).toBeInTheDocument();
    expect(
      within(row).getByRole("progressbar", { name: "Goo download progress" }),
    ).toHaveAttribute("aria-valuenow", "37.5");
  });

  it("fetches the transfer detail only when a row is expanded", async () => {
    const user = userEvent.setup();
    routeLive();
    renderPage(BATCH_ROUTE);
    const row = (await screen.findByText("Goo")).closest("li")!;
    const toggle = within(row).getByRole("button", {
      name: "Show details for Goo",
    });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(transferCalls()).toBe(0);
    // A finished album has no transfers to inspect.
    expect(
      within(screen.getByText("Daydream Nation").closest("li")!).queryByRole(
        "button",
      ),
    ).not.toBeInTheDocument();

    const chevron = toggle.querySelector("svg")!;
    expect(chevron).toHaveAttribute("aria-hidden", "true");
    expect(chevron).not.toHaveClass("rotate-90");

    await user.click(toggle);

    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(toggle.querySelector("svg")).toHaveClass("rotate-90");
    const controlled = document.getElementById(
      toggle.getAttribute("aria-controls")!,
    )!;
    expect(controlled).toBeInTheDocument();
    await within(controlled).findByText("02 Tunic.flac");
    expect(transferCalls()).toBe(1);

    await user.click(
      within(row).getByRole("button", { name: "Hide details for Goo" }),
    );
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("02 Tunic.flac")).not.toBeInTheDocument();
  });

  it("lists every file with its state and the abandoned peers", async () => {
    const user = userEvent.setup();
    routeLive();
    renderPage(BATCH_ROUTE);
    const row = (await screen.findByText("Goo")).closest("li")!;
    await user.click(within(row).getByRole("button", { name: /Show details/ }));

    const files = await within(row).findByRole("list", { name: "Files" });
    const states = within(files)
      .getAllByRole("listitem")
      .map((file) => file.textContent);
    expect(states).toEqual([
      "01 Dirty Boots.flac Completed",
      "02 Tunic.flac 42%Downloading",
      "03 Mary-Christ.flac Queued",
      "04 Kool Thing.flac Failed",
      "05 Mote.flac Pending",
    ]);
    const peers = within(row).getByRole("list", { name: "Abandoned peers" });
    expect(within(peers).getByText("peer-a")).toBeInTheDocument();
    expect(within(peers).getByText("Stalled")).toBeInTheDocument();
    expect(within(peers).getByText("Queued too long")).toBeInTheDocument();
    expect(within(row).getByText("Current peer")).toBeInTheDocument();
  });

  it("shows item status only when slskd is not responding", async () => {
    const user = userEvent.setup();
    routeApi({
      batch: () =>
        batch(
          "downloading",
          [
            item(2, "Goo", "downloading", {
              result: { download_status: LIVE_STATUS },
              progress: null,
            }),
          ],
          { slskd_available: false },
        ),
    });
    const base = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (url: string, method = "GET") =>
      method === "GET" && url === TRANSFERS_URL
        ? {
            ...TRANSFERS,
            slskd_available: false,
            files: [],
            progress: null,
          }
        : base(url, method),
    );
    renderPage(BATCH_ROUTE);
    const row = (await screen.findByText("Goo")).closest("li")!;
    expect(
      screen.getByText(
        "Live Soulseek progress is unavailable. Showing album status only.",
      ),
    ).toBeInTheDocument();
    expect(within(row).getByText("Downloading")).toBeInTheDocument();
    expect(within(row).getByText("Peer 2 of 4")).toBeInTheDocument();
    expect(within(row).queryByRole("progressbar")).not.toBeInTheDocument();

    await user.click(within(row).getByRole("button", { name: /Show details/ }));
    expect(
      await within(row).findByText("Live file progress is unavailable."),
    ).toBeInTheDocument();
    expect(
      within(row).queryByRole("list", { name: "Files" }),
    ).not.toBeInTheDocument();
  });

  it("expands a finished album to show the peers it abandoned", async () => {
    const user = userEvent.setup();
    routeApi({
      batch: () =>
        batch("done", [
          item(1, "Daydream Nation", "completed", {
            result: { moved: 10, username: "peer-a", folder: "x" },
          }),
          item(2, "Goo", "failed", {
            error: "incomplete: 7/10",
            result: {
              set_aside: "/downloads/_discography_failed/b/2",
              abandoned: [
                { attempt: 1, username: "peer-a", reason: "stalled" },
                { attempt: 2, username: "peer-b", reason: "impossible" },
              ],
            },
          }),
        ]),
    });
    renderPage(BATCH_ROUTE);
    const row = (await screen.findByText("Goo")).closest("li")!;
    // Nothing to inspect on an album that finished without abandoned peers.
    expect(
      within(screen.getByText("Daydream Nation").closest("li")!).queryByRole(
        "button",
      ),
    ).not.toBeInTheDocument();

    await user.click(
      within(row).getByRole("button", { name: "Show details for Goo" }),
    );

    const peers = within(row).getByRole("list", { name: "Abandoned peers" });
    expect(
      within(peers)
        .getAllByRole("listitem")
        .map((peer) => peer.textContent),
    ).toEqual(["01 peer-a Stalled", "02 peer-b Cannot complete"]);
    expect(within(row).getByText("incomplete: 7/10")).toBeInTheDocument();
    // The history comes with the batch: no live transfer read for it.
    expect(
      apiMock.mock.calls.some(([url]) => String(url).includes("/transfers")),
    ).toBe(false);
  });

  it("refreshes an expanded row's transfers every 5 seconds", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const user = userEvent.setup({
        advanceTimers: vi.advanceTimersByTime.bind(vi),
      });
      routeLive();
      renderPage(BATCH_ROUTE);
      const row = (await screen.findByText("Goo")).closest("li")!;
      await user.click(
        within(row).getByRole("button", { name: "Show details for Goo" }),
      );
      await within(row).findByText("02 Tunic.flac");
      expect(transferCalls()).toBe(1);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(5_000);
      });
      expect(transferCalls()).toBe(2);

      await user.click(
        within(row).getByRole("button", { name: "Hide details for Goo" }),
      );
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10_000);
      });
      // A collapsed row stops reading its transfers.
      expect(transferCalls()).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("says so when the transfers of an album cannot be loaded", async () => {
    const user = userEvent.setup();
    routeLive(() => {
      throw new ApiErrorMock(500, JSON.stringify({ detail: "boom" }));
    });
    renderPage(BATCH_ROUTE);
    const row = (await screen.findByText("Goo")).closest("li")!;
    await user.click(within(row).getByRole("button", { name: /Show details/ }));

    expect(await within(row).findByRole("alert")).toHaveTextContent(
      "Could not load the transfers of this album.",
    );
  });

  it("shows no slskd notice when the batch did not need slskd", async () => {
    routeLive(() => TRANSFERS, { slskd_available: null });
    renderPage(BATCH_ROUTE);
    await screen.findByText("Goo");

    expect(
      screen.queryByText(/progress is unavailable/),
    ).not.toBeInTheDocument();
  });

  it("keeps the summary card once the batch is done", async () => {
    routeApi({
      batch: () =>
        batch("done", [
          item(1, "Daydream Nation", "completed"),
          item(2, "Washing Machine", "completed"),
          item(3, "Goo", "failed", { error: "incomplete: 7/10" }),
          item(4, "Confusion", "not_found"),
        ]),
    });
    renderPage(BATCH_ROUTE);
    const summary = await screen.findByRole("region", {
      name: "Download progress",
    });
    expect(
      within(summary).getByText("3 of 3 albums finished"),
    ).toBeInTheDocument();
    expect(
      within(summary).getByRole("progressbar", { name: "Download progress" }),
    ).toHaveAttribute("aria-valuenow", "100");
    // Same word and tone as the album badges.
    const failedTotal =
      within(summary).getByText("Failed").nextElementSibling!
        .firstElementChild!;
    const failedBadge = within(
      screen.getByText("Goo").closest("li")!,
    ).getByText("Failed");
    expect(failedTotal).toHaveTextContent("1");
    expect(failedTotal.className).toContain("text-state-danger-text");
    expect(failedBadge.className).toContain("text-state-danger-text");
    expect(within(summary).getByText("Completed")).toBeInTheDocument();
    expect(
      within(screen.getByText("Daydream Nation").closest("li")!).getByText(
        "Completed",
      ),
    ).toBeInTheDocument();
  });

  it("shows a last-resort search instead of a peer", async () => {
    routeApi({
      batch: () =>
        batch("downloading", [
          item(2, "Goo", "downloading", {
            result: {
              download_status: {
                phase: "searching",
                attempts: 3,
                previous_reason: "stalled",
                abandoned: [],
              },
            },
          }),
        ]),
    });
    renderPage(BATCH_ROUTE);
    const row = (await screen.findByText("Goo")).closest("li")!;
    expect(
      within(row).getByText("Searching Soulseek for new peers"),
    ).toBeInTheDocument();
    expect(within(row).queryByText(/^Peer /)).not.toBeInTheDocument();
  });
});
