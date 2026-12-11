import { act, fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { EqualizerPopover } from "@/components/player/EqualizerPopover";
import { renderWithListenProviders } from "@/test/render-with-listen-providers";

const saveForCurrentAlbum = vi.hoisted(() => vi.fn());

// The real panel view and the real dismissible layer; only the data is faked.
vi.mock("@/hooks/use-equalizer", () => ({
  useEqualizer: () => ({
    enabled: true,
    preset: "flat",
    gains: Array.from({ length: 10 }, () => 0),
    smart: false,
    adaptive: false,
    genreAdaptive: false,
    smartStatus: "idle",
    effectiveEq: null,
    adaptiveStatus: "idle",
    adaptiveFeatures: null,
    genreAdaptiveStatus: "idle",
    trackGenre: null,
    saveForCurrentAlbum,
  }),
}));
vi.mock("@/hooks/use-track-eq-curves", () => ({
  useTrackEqCurves: () => ({
    status: "ready",
    curves: [
      {
        source: "user_album_preset",
        gains: Array(10).fill(1),
        label: "",
        reasoning: "",
        genre: null,
      },
    ],
  }),
}));
vi.mock("@crate/ui/lib/notify", () => ({
  notify: { success: vi.fn(), error: vi.fn() },
}));

async function openConfirmation(onClose: () => void) {
  renderWithListenProviders(<EqualizerPopover open onClose={onClose} />);
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Save for album" }));
  });
}

describe("EqualizerPopover replace confirmation", () => {
  it("replaces the preset without closing the equalizer", async () => {
    const onClose = vi.fn();
    await openConfirmation(onClose);

    await userEvent.click(screen.getByRole("button", { name: "Replace" }));

    expect(saveForCurrentAlbum).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("closes only the confirmation on Escape", async () => {
    const onClose = vi.fn();
    await openConfirmation(onClose);

    await userEvent.keyboard("{Escape}");

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });
});
