import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { FacetBackdrop } from "./FacetBackdrop";

const COVER = "/api/scenes/madchester/cover?size=1280&format=webp";

function images(container: HTMLElement) {
  return Array.from(container.querySelectorAll("img"));
}

describe("FacetBackdrop", () => {
  it("shows the cover when one is set", () => {
    const { container } = renderWithListenProviders(
      <FacetBackdrop
        coverUrl={COVER}
        artistIds={[1, 2, 3, 4]}
        alt="Madchester cover"
        className="backdrop"
      />,
    );

    const cover = screen.getByAltText("Madchester cover");
    expect(cover).toHaveAttribute("src", COVER);
    expect(images(container)).toHaveLength(1);
  });

  it("falls back to an artist mosaic when the cover fails", () => {
    const { container } = renderWithListenProviders(
      <FacetBackdrop
        coverUrl={COVER}
        artistIds={[11, 12, 13, 14]}
        alt="Madchester cover"
        className="backdrop"
      />,
    );

    fireEvent.error(screen.getByAltText("Madchester cover"));

    const cells = images(container);
    expect(cells).toHaveLength(4);
    [11, 12, 13, 14].forEach((id, index) => {
      expect(cells[index]?.getAttribute("src")).toContain(
        `/artists/${id}/photo`,
      );
    });
    expect(screen.queryByAltText("Madchester cover")).toBeNull();
  });

  it("renders one mosaic cell per artist when there is no cover", () => {
    const { container } = renderWithListenProviders(
      <FacetBackdrop
        coverUrl={null}
        artistIds={[21, 22]}
        alt="Madchester cover"
        className="backdrop"
      />,
    );

    expect(images(container)).toHaveLength(2);
  });

  it.each([
    [1, "1"],
    [3, "3"],
    [7, "4"],
  ])("adapts the mosaic to %i artists (%s cells)", (count, expectedCells) => {
    const { container } = renderWithListenProviders(
      <FacetBackdrop
        coverUrl={null}
        artistIds={Array.from({ length: count }, (_, index) => 30 + index)}
        alt="Madchester cover"
        className="backdrop"
      />,
    );

    const root = container.firstElementChild as HTMLElement;
    expect(root).toHaveAttribute("data-mosaic-count", expectedCells);
    expect(images(container)).toHaveLength(Number(expectedCells));
  });

  it("loads the hero cover eagerly at high priority and hero photos at 640", () => {
    const { container, unmount } = renderWithListenProviders(
      <FacetBackdrop
        coverUrl={COVER}
        artistIds={[1, 2]}
        alt="Madchester cover"
        className="backdrop"
      />,
    );
    const [cover] = images(container);
    expect(cover).toHaveAttribute("fetchpriority", "high");
    expect(cover).not.toHaveAttribute("loading");
    fireEvent.error(cover!);
    for (const cell of images(container)) {
      expect(cell.getAttribute("src")).toContain("size=640");
      expect(cell).not.toHaveAttribute("loading");
    }
    unmount();
  });

  it("loads a tile backdrop lazily, at low priority and with small photos", () => {
    const { container } = renderWithListenProviders(
      <FacetBackdrop
        coverUrl={COVER}
        artistIds={[1, 2, 3]}
        alt=""
        className="backdrop"
        variant="tile"
      />,
    );
    const [cover] = images(container);
    expect(cover).toHaveAttribute("src", COVER);
    expect(cover).toHaveAttribute("loading", "lazy");
    expect(cover).toHaveAttribute("decoding", "async");
    expect(cover).toHaveAttribute("aria-hidden", "true");
    expect(cover).not.toHaveAttribute("fetchpriority");

    fireEvent.error(cover!);

    const cells = images(container);
    expect(cells).toHaveLength(3);
    for (const cell of cells) {
      expect(cell.getAttribute("src")).toContain("size=256");
      expect(cell).toHaveAttribute("loading", "lazy");
      expect(cell).toHaveAttribute("decoding", "async");
    }
  });

  it("renders nothing with no cover and no artists", () => {
    const { container } = renderWithListenProviders(
      <FacetBackdrop
        coverUrl={null}
        artistIds={[]}
        alt="Madchester cover"
        className="backdrop"
      />,
    );

    expect(container).toBeEmptyDOMElement();
  });
});
