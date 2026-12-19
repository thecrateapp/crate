import { render, screen, waitFor } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AlbumHeader } from "./AlbumHeader";
import userEvent from "@testing-library/user-event";
import { api } from "@/lib/api";
import { waitForTask } from "@/lib/tasks";
vi.mock("@/lib/api", () => ({ api: vi.fn() }));
vi.mock("@/lib/tasks", () => ({ waitForTask: vi.fn() }));
vi.mock("sonner", () => ({
  toast: { error: vi.fn(), info: vi.fn(), success: vi.fn() },
}));
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api).mockResolvedValue({ task_id: "album-task" });
  vi.mocked(waitForTask).mockResolvedValue({ status: "completed" } as Awaited<
    ReturnType<typeof waitForTask>
  >);
});

const baseProps = {
  albumId: 1,
  artist: "Converge",
  album: "Jane Doe",
  albumTags: {
    artist: "Converge",
    album: "Jane Doe",
    year: "2001",
    genre: "hardcore",
  },
  trackCount: 12,
  totalLengthSec: 2700,
  totalSizeMb: 420,
  hasCover: true,
};

function renderHeader(ui: ReactElement) {
  return render(<MemoryRouter>{ui}</MemoryRouter>);
}

describe("AlbumHeader", () => {
  it("keeps legacy admin actions hidden for partial metadata editors", () => {
    renderHeader(
      <AlbumHeader
        {...baseProps}
        isAdmin={false}
        canDownload
        canEditArtwork={false}
        canEnrich={false}
        canQueueMetadata={false}
      >
        <button>Edit Tags</button>
      </AlbumHeader>,
    );

    expect(screen.getByText("Edit Tags")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Download" })).toHaveAttribute(
      "download",
    );
    expect(
      screen.queryByRole("button", { name: "Enrich" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Lyrics" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Metadata" }),
    ).not.toBeInTheDocument();
  });

  it("uses discoverable shared icon actions for album operations", () => {
    renderHeader(
      <AlbumHeader
        {...baseProps}
        canEditArtwork={false}
        canEnrich
        canDownload
        canQueueMetadata
      />,
    );

    for (const label of [
      "Enrich",
      "Download",
      "Lyrics",
      "Metadata",
      "Export",
    ]) {
      const action =
        label === "Download"
          ? screen.getByRole("link", { name: label })
          : screen.getByRole("button", { name: label });
      expect(action).toHaveAttribute("data-size", "icon-lg");
      expect(action).not.toHaveAttribute("title");
      expect(action.textContent).toBe("");
      expect(action.querySelector("svg")).toHaveAttribute(
        "aria-hidden",
        "true",
      );
    }
  });
});

it.each([
  [
    "Lyrics",
    "lyrics",
    "/api/manage/sync-lyrics",
    { album_id: 1, refresh_mode: "due", limit: 500 },
  ],
  [
    "Metadata",
    "portable",
    "/api/manage/portable-metadata",
    { album_id: 1, write_audio_tags: true, write_sidecars: true, limit: 1 },
  ],
  [
    "Export",
    "export",
    "/api/manage/portable-metadata/export-rich",
    { album_id: 1, include_audio: false, write_rich_tags: false, limit: 1 },
  ],
])(
  "preserves %s task and queued callback from the compact action",
  async (label, action, endpoint, body) => {
    const queued = vi.fn();
    renderHeader(
      <AlbumHeader
        {...baseProps}
        canEditArtwork={false}
        canQueueMetadata
        onMetadataTaskQueued={queued}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: String(label) }));
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith(
        endpoint,
        "POST",
        expect.objectContaining(body),
      ),
    );
    expect(queued).toHaveBeenCalledWith(action, "album-task");
  },
);
it("preserves album enrichment completion and refresh", async () => {
  const refreshed = vi.fn();
  renderHeader(
    <AlbumHeader
      {...baseProps}
      canEditArtwork={false}
      canEnrich
      onAnalysisComplete={refreshed}
    />,
  );
  await userEvent.click(screen.getByRole("button", { name: "Enrich" }));
  await waitFor(() =>
    expect(waitForTask).toHaveBeenCalledWith("album-task", 120000),
  );
  expect(refreshed).toHaveBeenCalledOnce();
});

it("shows the searching orb while enrichment runs and the idle orb at rest", async () => {
  let finish!: (value: Awaited<ReturnType<typeof waitForTask>>) => void;
  vi.mocked(waitForTask).mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve;
    }),
  );
  renderHeader(<AlbumHeader {...baseProps} canEditArtwork={false} canEnrich />);
  const idle = screen.getByRole("button", { name: "Enrich" });
  // No robot glyph: the idle orb (idle, blink) is the control's resting glyph.
  expect(idle.querySelector('[data-admin-ux="ai-bot"]')).toBeNull();
  const idleOrb = idle.querySelector('[data-admin-ux="ai-thinking-orb"]');
  expect(idleOrb).toHaveAttribute("data-ai-orb-state", "idle");
  expect(idleOrb).toHaveAttribute("data-ai-orb-variant", "blink");

  await userEvent.click(idle);
  const running = await screen.findByRole("button", {
    name: "Enriching album",
  });
  expect(running).toBe(idle);
  expect(running).toBeDisabled();
  expect(running).toHaveAttribute("aria-busy", "true");
  expect(running.style.opacity).toBe("1");
  expect(
    running.querySelector('[data-admin-ux="ai-thinking-orb"]'),
  ).toHaveAttribute("data-ai-orb-state", "searching");
  expect(
    running.querySelectorAll('[data-admin-ux="ai-thinking-orb"]'),
  ).toHaveLength(1);

  finish({ status: "completed" } as Awaited<ReturnType<typeof waitForTask>>);
  expect(await screen.findByRole("button", { name: "Enrich" })).toBeEnabled();
});

it("uses MonoLabel for release, collection and popularity metadata", () => {
  renderHeader(<AlbumHeader {...baseProps} popularityScore={0.67} />);
  for (const label of [
    "2001",
    "12 tracks",
    "45:00",
    "420 MB",
    "Popularity 67%",
  ]) {
    expect(screen.getByText(label)).toHaveClass("crate-mono-label");
    expect(screen.getByTestId("page-hero-meta")).toContainElement(
      screen.getByText(label),
    );
  }
});
it("keeps the hero and action inset on the same Admin content edge", () => {
  const { container } = renderHeader(<AlbumHeader {...baseProps} />);
  const hero = container.querySelector('[data-testid="page-hero"]')!;
  expect(hero.querySelector(".max-w-content, .px-4")).toBeNull();
  const actions = screen.getByRole("group", { name: "Album actions" });
  expect(actions.parentElement).toHaveClass("py-4");
  expect(actions.parentElement).not.toHaveClass("p-4");
});

describe("AlbumHeader diagnosis", () => {
  it("runs the album's artist health checks and offers to review findings", async () => {
    const { toast } = await import("sonner");
    vi.mocked(api).mockResolvedValue({ task_id: "diagnosis-task" });
    vi.mocked(waitForTask).mockResolvedValue({
      status: "completed",
      result: { issue_count: 2 },
    } as Awaited<ReturnType<typeof waitForTask>>);
    renderHeader(
      <AlbumHeader
        {...baseProps}
        artistId={9}
        artistSlug="type-o-negative"
        canDiagnose
      />,
    );

    await userEvent.click(screen.getByRole("button", { name: "Diagnose" }));

    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith(
        "Diagnosis found 2 issues",
        expect.objectContaining({
          action: expect.objectContaining({ label: "Review" }),
        }),
      ),
    );
    expect(api).toHaveBeenCalledWith(
      "/api/manage/albums/1/health-recheck",
      "POST",
    );
    expect(waitForTask).toHaveBeenCalledWith("diagnosis-task", 300000);
  });

  it("hides the diagnosis action without the repair capability", () => {
    renderHeader(<AlbumHeader {...baseProps} isAdmin canDiagnose={false} />);

    expect(
      screen.queryByRole("button", { name: "Diagnose" }),
    ).not.toBeInTheDocument();
  });
});
