import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithAdminProviders } from "@/test/render-with-admin-providers";
import type { RegistryEntryDetail } from "@/lib/catalog-registry";
import { SuppressValueButton } from "./SuppressValueButton";
import { SuppressValueDialog } from "./SuppressValueDialog";

const { suppressMock } = vi.hoisted(() => ({ suppressMock: vi.fn() }));

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("@/lib/catalog-facets", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/catalog-facets")>()),
  suppressCatalogFacet: suppressMock,
}));

function renderDialog(
  props: Partial<React.ComponentProps<typeof SuppressValueDialog>> = {},
) {
  const onClose = vi.fn();
  const onSaved = vi.fn();
  renderWithAdminProviders(
    <SuppressValueDialog
      dimension="scene"
      slug="madchester"
      name="Madchester"
      affectedArtists={12}
      hybridTags={[]}
      onClose={onClose}
      onSaved={onSaved}
      {...props}
    />,
  );
  return { onClose, onSaved };
}

beforeEach(() => {
  suppressMock.mockReset();
  suppressMock.mockResolvedValue({
    batch_id: 9,
    turned_active: 0,
    turned_inactive: 12,
  });
});

describe("SuppressValueDialog", () => {
  it("suppress dialog requires a reason and shows affected artists", async () => {
    const user = userEvent.setup();
    const { onSaved } = renderDialog();

    expect(screen.getByText(/12 artists/)).toBeInTheDocument();
    const submit = screen.getByRole("button", { name: "Suppress in Crate" });
    expect(submit).toBeDisabled();

    await user.type(screen.getByLabelText("Reason"), "  Not a real scene  ");
    expect(submit).toBeEnabled();
    await user.click(submit);

    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(suppressMock).toHaveBeenCalledWith({
      dimension: "scene",
      slug: "madchester",
      mode: "hidden",
      reason: "Not a real scene",
    });
  });

  it("warns when a hybrid tag gives the same value", () => {
    renderDialog({ hybridTags: [{ slug: "madchester", name: "Madchester" }] });

    expect(screen.getByRole("note")).toHaveTextContent(/Hybrid tag/i);
    expect(screen.getByRole("link", { name: /Madchester/ })).toHaveAttribute(
      "href",
      "/genres?view=tags&tagStatus=hybrid&tagQuery=madchester",
    );
  });

  it("shows the server error and stays open", async () => {
    const user = userEvent.setup();
    suppressMock.mockRejectedValue(new Error("boom"));
    const { onSaved } = renderDialog();

    await user.type(screen.getByLabelText("Reason"), "Wrong");
    await user.click(screen.getByRole("button", { name: "Suppress in Crate" }));

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("names the action after the chosen mode", async () => {
    const user = userEvent.setup();
    renderDialog({ demote: true });
    expect(
      screen.getByRole("button", { name: "Demote in Crate" }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("combobox", { name: "What to do" }));
    await user.click(
      await screen.findByRole("option", { name: "Hide for every artist" }),
    );

    expect(
      screen.getByRole("button", { name: "Suppress in Crate" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Suppress Madchester")).toBeInTheDocument();
  });

  it("demote starts at a minimum confidence", async () => {
    const user = userEvent.setup();
    renderDialog({ demote: true });

    await user.type(screen.getByLabelText("Reason"), "Too loose");
    await user.click(screen.getByRole("button", { name: "Demote in Crate" }));

    await waitFor(() => expect(suppressMock).toHaveBeenCalled());
    expect(suppressMock).toHaveBeenCalledWith({
      dimension: "scene",
      slug: "madchester",
      mode: "min_confidence",
      min_confidence: "high",
      reason: "Too loose",
    });
  });
});

const detail: RegistryEntryDetail = {
  kind: "scene",
  entry_key: "madchester",
  catalog_version: "2026-12-05",
  state: "published",
  slug: "madchester",
  name: "Madchester",
  mark: "fixed",
  record: {},
  evidence: {},
  synced_at: "2026-12-06T10:30:00Z",
  crate_usage: {
    catalog_active: 12,
    catalog_inactive: 1,
    curated: {},
    hybrid_tag: 0,
  },
  hybrid_tags: [],
  facets_href: null,
};

describe("SuppressValueButton", () => {
  it("buttons hidden without library.metadata.write", () => {
    renderWithAdminProviders(
      <SuppressValueButton detail={detail} onChanged={vi.fn()} />,
      {
        auth: {
          hasCapability: vi.fn((c: string) => c !== "library.metadata.write"),
        },
      },
    );
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("offers a demotion for the fixed scenes and a suppression otherwise", () => {
    const { unmount } = renderWithAdminProviders(
      <SuppressValueButton detail={detail} onChanged={vi.fn()} />,
    );
    expect(
      screen.getByRole("button", { name: "Demote in Crate…" }),
    ).toBeInTheDocument();
    unmount();

    renderWithAdminProviders(
      <SuppressValueButton
        detail={{ ...detail, mark: "reviewed" }}
        onChanged={vi.fn()}
      />,
    );
    expect(
      screen.getByRole("button", { name: "Suppress in Crate…" }),
    ).toBeInTheDocument();
  });

  it("has nothing to offer for an entry without a slug", () => {
    renderWithAdminProviders(
      <SuppressValueButton
        detail={{ ...detail, slug: null, crate_usage: null }}
        onChanged={vi.fn()}
      />,
    );
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
