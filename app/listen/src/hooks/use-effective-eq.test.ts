import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  clearAlbumEqPreset,
  saveAlbumEqPreset,
} from "@/hooks/use-effective-eq";
import type { Track } from "@/contexts/player-types";

const apiMock = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  api: apiMock,
}));

const track: Track = {
  id: "10",
  libraryTrackId: 10,
  title: "Track",
  artist: "Artist",
};

describe("album EQ preset requests", () => {
  beforeEach(() => {
    apiMock.mockReset();
    apiMock.mockResolvedValue({
      ok: true,
      preset: { source: "user_album_preset" },
    });
  });

  it("saves the curve for the album of the track", async () => {
    const gains = Array(10).fill(2);

    const result = await saveAlbumEqPreset(track, gains);

    expect(apiMock).toHaveBeenCalledWith(
      "/api/tracks/10/eq-preset/album",
      "PUT",
      { gains, label: "", reasoning: "" },
    );
    expect(result).toEqual({ source: "user_album_preset" });
  });

  it("clears it with a DELETE on the same path", async () => {
    await clearAlbumEqPreset(track);

    expect(apiMock).toHaveBeenCalledWith(
      "/api/tracks/10/eq-preset/album",
      "DELETE",
    );
  });

  it("does nothing for a track that is not in the local library", async () => {
    const remote: Track = { id: "remote", title: "Remote", artist: "Artist" };

    expect(await saveAlbumEqPreset(remote, Array(10).fill(0))).toBeNull();
    expect(await clearAlbumEqPreset(remote)).toBeNull();
    expect(apiMock).not.toHaveBeenCalled();
  });
});
