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
});
