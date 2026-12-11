import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "@/lib/api";
import type { ArtistEntity } from "@/lib/entities-api";
import { ArtistEntityPicker } from "./ArtistEntityPicker";

const { useApi } = vi.hoisted(() => ({ useApi: vi.fn() }));
vi.mock("@/hooks/use-api", () => ({ useApi }));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  api: vi.fn(),
}));

const manual: ArtistEntity = { slug: "east-bay-punk", name: "East Bay Punk", source: "manual", role: "core" };
const tag: ArtistEntity = { slug: "riot-grrrl", name: "Riot Grrrl", source: "tag" };
const catalog: ArtistEntity = { slug: "c86", name: "C86", source: "catalog" };

function mountPicker(assigned: ArtistEntity[] = [manual, tag, catalog]) {
  const onClose = vi.fn();
  const onChanged = vi.fn();
  render(<ArtistEntityPicker kind="scene" artistId={7} assigned={assigned} onClose={onClose} onChanged={onChanged} />);
  return { onClose, onChanged };
}

beforeEach(() => {
  vi.clearAllMocks();
  useApi.mockImplementation((url: string | null) => ({
    data: url?.includes("q=bristol")
      ? { items: [{ slug: "bristol-sound", name: "Bristol Sound" }, manual], total: 2 }
      : { items: [], total: 112 },
    error: null, loading: false, refetch: vi.fn(),
  }));
  vi.mocked(api).mockResolvedValue({});
});

describe("ArtistEntityPicker", () => {
  it("lists what is assigned and only offers removal for hand-made links", () => {
    mountPicker();
    const assigned = within(screen.getByRole("list", { name: "Assigned scenes" }));
    expect(assigned.getByText("East Bay Punk · core")).toBeInTheDocument();
    expect(assigned.getByRole("button", { name: "Remove East Bay Punk" })).toBeInTheDocument();
    expect(assigned.getByText("Raw tag")).toBeInTheDocument();
    expect(assigned.getByText("Catalog")).toBeInTheDocument();
    expect(assigned.queryByRole("button", { name: "Remove Riot Grrrl" })).toBeNull();
    expect(assigned.queryByRole("button", { name: "Remove C86" })).toBeNull();
  });

  it("says so when nothing is assigned and how many scenes can be searched", () => {
    mountPicker([]);
    expect(screen.getByText("No scenes assigned yet.")).toBeInTheDocument();
    expect(screen.getByText("Search 112 scenes by name.")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Available scenes" })).toBeNull();
  });

  it("adds a found scene, hiding the ones the artist already has", async () => {
    const { onChanged } = mountPicker();
    await userEvent.type(screen.getByRole("searchbox", { name: "Search scenes" }), "bristol");
    const available = within(await screen.findByRole("list", { name: "Available scenes" }));
    expect(available.queryByText("East Bay Punk")).toBeNull();
    await userEvent.click(available.getByRole("button", { name: "Add Bristol Sound" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/scenes/bristol-sound/artists/7", "PUT"));
    expect(onChanged).toHaveBeenCalled();
  });

  it("removes a hand-made scene", async () => {
    const { onChanged } = mountPicker();
    await userEvent.click(screen.getByRole("button", { name: "Remove East Bay Punk" }));
    await waitFor(() => expect(api).toHaveBeenCalledWith("/api/scenes/east-bay-punk/artists/7", "DELETE"));
    expect(onChanged).toHaveBeenCalled();
  });

  it("shows the failure instead of closing silently", async () => {
    vi.mocked(api).mockRejectedValue(new ApiError(409, "Already linked"));
    const { onChanged } = mountPicker();
    await userEvent.click(screen.getByRole("button", { name: "Remove East Bay Punk" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Already linked");
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("offers a retry when the list cannot be loaded", () => {
    const refetch = vi.fn();
    useApi.mockImplementation(() => ({ data: null, error: "boom", loading: false, refetch }));
    mountPicker([]);
    expect(screen.getByText("Could not load scenes.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
  });

  it("closes from the Done button", async () => {
    const { onClose } = mountPicker();
    await userEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(onClose).toHaveBeenCalled();
  });
});
