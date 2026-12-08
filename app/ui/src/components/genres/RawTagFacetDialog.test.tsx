import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { RawTagFacetDialog } from "./RawTagFacetDialog";

it("has no scene or label option", async () => {
  render(<RawTagFacetDialog genre={{ slug: "raw-tag", name: "Raw tag" }} onClose={vi.fn()} onSaved={vi.fn()} />);
  await userEvent.click(screen.getByRole("combobox", { name: "Dimension" }));
  expect(screen.getByRole("option", { name: "Origin" })).toBeVisible();
  expect(screen.queryByRole("option", { name: "Scene" })).toBeNull();
  expect(screen.queryByRole("option", { name: "Label" })).toBeNull();
});
