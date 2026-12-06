import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderWithAdminProviders } from "@/test/render-with-admin-providers";
vi.mock("@/hooks/use-pending-approvals", () => ({
  usePendingApprovals: () => 4,
}));
vi.mock("@/hooks/use-backups-failing", () => ({
  useBackupsFailingCount: () => 2,
}));
vi.mock("@/contexts/OpsSnapshotContext", () => ({
  useOpsSnapshot: () => ({
    data: { status: { issue_count: 3, running_tasks: 12 } },
  }),
}));
import { Sidebar, SIDEBAR_KEY, SIDEBAR_EVENT } from "./Sidebar";
const only = (...granted: string[]) => ({
  hasAnyCapability: (required: readonly string[]) =>
    required.some((item) => granted.includes(item)),
});
function Location() {
  return <output aria-label="Current route">{useLocation().pathname}</output>;
}
describe("Sidebar", () => {
  beforeEach(() => localStorage.removeItem(SIDEBAR_KEY));
  it.each(["expanded", "compact", "drawer"] as const)(
    "uses shared MonoLabel navigation in the %s sidebar",
    (mode) => {
      if (mode === "compact") localStorage.setItem(SIDEBAR_KEY, "false");
      renderWithAdminProviders(
        <Sidebar presentation={mode === "drawer" ? "drawer" : "rail"} />,
      );
      const nav = screen.getByRole("navigation", { name: "Admin navigation" });
      expect(nav).toHaveClass("overflow-y-auto");
      for (const link of within(nav).getAllByRole("link")) {
        expect(link.querySelector(".crate-mono-label")).toHaveClass(
          "font-mono",
          "uppercase",
          "font-normal",
        );
        expect(link).toHaveClass("hover:text-accent-action-hi");
        expect(link.className).not.toMatch(/hover:bg-/);
      }
      expect(within(nav).getByText("Tools")).toHaveClass(
        "crate-mono-label",
        "uppercase",
        "text-accent-action-hi",
      );
      expect(screen.queryByRole("button", { name: "Logout" })).toBeNull();
      expect(screen.queryByRole("link", { name: "Admin profile" })).toBeNull();
    },
  );
  it("keeps library destinations without the retired Timeline page", () => {
    renderWithAdminProviders(<Sidebar />, { auth: only("library.view") });
    expect(
      screen.queryByRole("link", { name: "Timeline" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Browse" })).toHaveAttribute(
      "href",
      "/browse",
    );
    expect(screen.getByRole("link", { name: "Insights" })).toHaveAttribute(
      "href",
      "/insights",
    );
    expect(screen.getByRole("link", { name: "Genres" })).toHaveAttribute(
      "href",
      "/genres",
    );
  });
  it("links metadata curators to catalog facets", () => {
    const { unmount } = renderWithAdminProviders(<Sidebar />, {
      auth: only("library.metadata.write"),
    });
    expect(
      screen.getByRole("link", { name: "Catalog Facets" }),
    ).toHaveAttribute("href", "/catalog-facets");
    unmount();
    renderWithAdminProviders(<Sidebar />, { auth: only("library.view") });
    expect(screen.queryByRole("link", { name: "Catalog Facets" })).toBeNull();
  });
  it("links settings administrators to translation review", () => {
    renderWithAdminProviders(<Sidebar />, { auth: only("admin.access") });
    expect(screen.getByRole("link", { name: "Translations" })).toHaveAttribute(
      "href",
      "/i18n",
    );
    expect(
      screen.queryByRole("link", { name: "Browse" }),
    ).not.toBeInTheDocument();
  });
  it("keeps complete text destinations, callbacks and user actions in the compact rail", async () => {
    const user = userEvent.setup(),
      onNavigate = vi.fn(),
      sync = vi.fn();
    window.addEventListener(SIDEBAR_EVENT, sync);
    const { container } = renderWithAdminProviders(
      <>
        <Sidebar onNavigate={onNavigate} />
        <Location />
      </>,
      { auth: only("admin.access") },
    );
    await user.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(localStorage.getItem(SIDEBAR_KEY)).toBe("false");
    expect(sync).toHaveBeenCalledOnce();
    const link = screen.getByRole("link", { name: "Translations" });
    expect(link).toHaveTextContent("Translations");
    expect(container.querySelectorAll("nav svg")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Logout" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Admin profile" })).toBeNull();
    await user.click(link);
    expect(onNavigate).toHaveBeenCalledOnce();
    expect(screen.getByLabelText("Current route")).toHaveTextContent("/i18n");
    await user.click(screen.getByRole("button", { name: "Expand sidebar" }));
    expect(localStorage.getItem(SIDEBAR_KEY)).toBe("true");
    window.removeEventListener(SIDEBAR_EVENT, sync);
  });
  it("restores a compact preference without hiding full destination names or counts", () => {
    localStorage.setItem(SIDEBAR_KEY, "false");
    renderWithAdminProviders(<Sidebar />, {
      auth: only("ops.tasks.manage", "library.repair.run"),
    });
    const nav = screen.getByRole("navigation", { name: "Admin navigation" });
    expect(within(nav).getByRole("link", { name: /Tasks/ })).toHaveTextContent(
      "Tasks12",
    );
    expect(
      within(nav).getByRole("link", { name: /Library Health/ }),
    ).toHaveTextContent("Library Health3");
    expect(
      screen
        .getByRole("button", { name: "Expand sidebar" })
        .querySelector('[data-admin-ux="sidebar-expand"]'),
    ).toBeInTheDocument();
    expect(within(nav).queryByText("Insights")).not.toBeInTheDocument();
    expect(within(nav).queryByText("Music")).not.toBeInTheDocument();
  });
  it("shows complete drawer navigation with a text close without changing the stored rail preference", async () => {
    localStorage.setItem(SIDEBAR_KEY, "false");
    const close = vi.fn(),
      user = userEvent.setup();
    renderWithAdminProviders(
      <Sidebar presentation="drawer" onNavigate={close} />,
    );
    expect(
      screen.getByRole("link", { name: "System Playlists" }),
    ).toHaveTextContent("System Playlists");
    expect(
      screen.queryByRole("button", { name: "Expand sidebar" }),
    ).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close navigation" }));
    expect(close).toHaveBeenCalledOnce();
    expect(localStorage.getItem(SIDEBAR_KEY)).toBe("false");
  });
});

it("links agents reviewers to the unified Agents section with the pending badge", () => {
  renderWithAdminProviders(<Sidebar />, { auth: only("agents.plans.review") });
  const link = screen.getByRole("link", { name: /Agents/i });
  expect(link).toHaveAttribute("href", "/agents");
  expect(link).toHaveTextContent("4");
  expect(
    screen.queryByRole("link", { name: /Agent plans/i }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("link", { name: /Agent integrations/i }),
  ).not.toBeInTheDocument();
});
it("gates AI navigation by configuration read capability", () => {
  const { unmount } = renderWithAdminProviders(<Sidebar />, {
    auth: only("library.view"),
  });
  expect(
    screen.queryByRole("link", { name: /AI models/i }),
  ).not.toBeInTheDocument();
  unmount();
  renderWithAdminProviders(<Sidebar />, { auth: only("ai.config.read") });
  expect(screen.getByRole("link", { name: /AI models/i })).toHaveAttribute(
    "href",
    "/ai",
  );
});
it("lists Errors between Logs and Stack for error viewers", () => {
  renderWithAdminProviders(<Sidebar />, {
    auth: only("ops.logs.view", "ops.errors.view", "ops.runtime.manage"),
  });
  const nav = screen.getByRole("navigation", { name: "Admin navigation" });
  const names = within(nav)
    .getAllByRole("link")
    .map((link) => link.textContent);
  expect(
    names.slice(names.indexOf("Logs"), names.indexOf("Stack") + 1),
  ).toEqual(["Logs", "Errors", "Stack"]);
  expect(screen.getByRole("link", { name: "Errors" })).toHaveAttribute(
    "href",
    "/errors",
  );
});
it("hides Errors from people without the inbox capability", () => {
  renderWithAdminProviders(<Sidebar />, { auth: only("ops.logs.view") });
  expect(
    screen.queryByRole("link", { name: "Errors" }),
  ).not.toBeInTheDocument();
});
describe("Backups navigation", () => {
  it("shows Backups under System with the failing destinations counter", () => {
    renderWithAdminProviders(<Sidebar />, {
      auth: only("system.backups.manage"),
    });
    const nav = screen.getByRole("navigation", { name: "Admin navigation" });
    const link = within(nav).getByRole("link", { name: /Backups/ });
    expect(link).toHaveAttribute("href", "/backups");
    expect(link).toHaveTextContent("Backups2");
    expect(within(nav).getByText("System")).toBeInTheDocument();
  });
  it("hides Backups without system.backups.manage", () => {
    renderWithAdminProviders(<Sidebar />, { auth: only("settings.manage") });
    expect(screen.queryByRole("link", { name: /Backups/ })).toBeNull();
  });
});
