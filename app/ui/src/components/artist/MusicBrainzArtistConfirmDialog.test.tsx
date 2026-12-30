import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";

const { mockApi } = vi.hoisted(() => ({ mockApi: vi.fn() }));
vi.mock("@/lib/api", () => ({ api: mockApi }));
vi.mock("sonner", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

import { MusicBrainzArtistConfirmDialog } from "./MusicBrainzArtistConfirmDialog";

const MBID = "11111111-1111-4111-8111-111111111111";
const SAVED = "99999999-9999-4999-8999-999999999999";

beforeEach(() => mockApi.mockReset());

it("saves the confirmed MBID and reports it", async () => {
  mockApi.mockImplementation(async (_path: string, method?: string) => {
    if (method === "PUT") return { saved: true, mbid: SAVED };
    return {
      items: [
        {
          mbid: MBID,
          name: "Sonic Youth",
          disambiguation: "US noise rock",
          country: "US",
          begin: "1981",
          end: "2011",
          score: 100,
        },
      ],
    };
  });
  const onConfirmed = vi.fn();
  const user = userEvent.setup();
  render(
    <MusicBrainzArtistConfirmDialog
      open
      artistId={5}
      artistName="Sonic Youth"
      onOpenChange={vi.fn()}
      onConfirmed={onConfirmed}
    />,
  );
  expect(screen.getByText("Is this the artist?")).toBeVisible();
  await user.click(
    await screen.findByRole("button", { name: "Use this artist" }),
  );
  expect(mockApi).toHaveBeenCalledWith(
    "/api/acquisition/discography/artists/5/mbid",
    "PUT",
    { mbid: MBID },
  );
  expect(onConfirmed).toHaveBeenCalledWith(SAVED);
});
