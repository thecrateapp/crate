import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  FacetBackdropView,
  type FacetBackdropImageProps,
} from "./FacetBackdropView";

function renderImage({
  src,
  alt,
  className,
  onError,
}: FacetBackdropImageProps) {
  return <img src={src} alt={alt} className={className} onError={onError} />;
}

describe("FacetBackdropView", () => {
  it("renders the cover through the injected image renderer", () => {
    render(
      <FacetBackdropView
        coverUrl="cover.svg"
        photoUrls={["a.svg"]}
        alt="Madchester cover"
        className="backdrop"
        renderImage={renderImage}
      />,
    );

    const cover = screen.getByAltText("Madchester cover");
    expect(cover).toHaveAttribute("src", "cover.svg");
    expect(cover).toHaveClass("backdrop");
  });

  it("falls back to at most four injected photo URLs when the cover fails", () => {
    const { container } = render(
      <FacetBackdropView
        coverUrl="cover.svg"
        photoUrls={["a.svg", "b.svg", "c.svg", "d.svg", "e.svg"]}
        alt="Madchester cover"
        className="backdrop"
        renderImage={renderImage}
      />,
    );

    fireEvent.error(screen.getByAltText("Madchester cover"));

    const cells = Array.from(container.querySelectorAll("img"));
    expect(cells.map((cell) => cell.getAttribute("src"))).toEqual([
      "a.svg",
      "b.svg",
      "c.svg",
      "d.svg",
    ]);
  });

  describe("adaptive mosaic", () => {
    const urls = ["a.svg", "b.svg", "c.svg", "d.svg", "e.svg", "f.svg"];

    function mosaic(count: number) {
      const { container } = render(
        <FacetBackdropView
          coverUrl={null}
          photoUrls={urls.slice(0, count)}
          alt="Madchester cover"
          className="backdrop"
          renderImage={renderImage}
        />,
      );
      const root = container.firstElementChild as HTMLElement;
      return { root, cells: Array.from(root.querySelectorAll("img")) };
    }

    it.each([
      [1, 1, "grid-cols-1", "grid-rows-1"],
      [2, 2, "grid-cols-2", "grid-rows-1"],
      [3, 3, "grid-cols-2", "grid-rows-2"],
      [4, 4, "grid-cols-2", "grid-rows-2"],
      [5, 4, "grid-cols-2", "grid-rows-2"],
      [6, 4, "grid-cols-2", "grid-rows-2"],
    ])(
      "lays out %i artists as %i cells on %s %s",
      (count, expectedCells, columns, rows) => {
        const { root, cells } = mosaic(count);
        expect(root).toHaveAttribute(
          "data-mosaic-count",
          String(expectedCells),
        );
        expect(root).toHaveClass("backdrop", "grid", columns, rows);
        expect(cells).toHaveLength(expectedCells);
        // Every cell fills its grid area: no empty quadrants.
        cells.forEach((cell) => expect(cell).toHaveClass("size-full"));
      },
    );

    it("spans the first of three cells over both rows", () => {
      const { cells } = mosaic(3);
      expect(cells[0]).toHaveClass("row-span-2");
      expect(cells[1]).not.toHaveClass("row-span-2");
      expect(cells[2]).not.toHaveClass("row-span-2");
    });

    it.each([1, 2, 4])("does not span any of %i cells", (count) => {
      const { cells } = mosaic(count);
      cells.forEach((cell) => expect(cell).not.toHaveClass("row-span-2"));
    });

    it("renders nothing for no photos", () => {
      const { container } = render(
        <FacetBackdropView
          coverUrl={null}
          photoUrls={[]}
          alt="Madchester cover"
          className="backdrop"
          renderImage={renderImage}
        />,
      );
      expect(container).toBeEmptyDOMElement();
    });
  });
});
