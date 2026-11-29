import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { renderWithAdminProviders } from "@/test/render-with-admin-providers";
import type { OpsOverviewProblem } from "./overview-model";
import { OverviewProblems } from "./OverviewProblems";

vi.mock("@/lib/api", () => ({ api: vi.fn() }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const now = Date.parse("2026-11-29T10:00:00Z");

function problem(
  overrides: Partial<OpsOverviewProblem> = {},
): OpsOverviewProblem {
  return {
    key: "backups:late:offsite",
    subsystem: "backups",
    severity: "critical",
    title: "Offsite backup is late",
    detail: "No copy for 3 days; a restore would lose recent changes.",
    href: "/backups",
    since: "2026-11-29T08:00:00Z",
    silenced: null,
    escalated: false,
    ...overrides,
  };
}

const silencedProblem = problem({
  key: "storage:disk:/music",
  subsystem: "storage",
  severity: "warning",
  title: "Music disk at 78 %",
  detail: "Imports stop when it is full.",
  href: "/system",
  silenced: { until: null, by: 1 },
});

function mount(
  problems: OpsOverviewProblem[],
  {
    capabilities,
    silenced = [],
    onChange = vi.fn(),
  }: {
    capabilities?: string[];
    silenced?: OpsOverviewProblem[];
    onChange?: () => void;
  } = {},
) {
  renderWithAdminProviders(
    <OverviewProblems
      problems={problems.slice(0, 5)}
      allProblems={problems}
      moreCount={Math.max(0, problems.length - 5)}
      silenced={silenced}
      now={now}
      onChange={onChange}
    />,
    {
      auth: {
        hasCapability: (capability) =>
          !capabilities || capabilities.includes(capability),
      },
    },
  );
  return onChange;
}

beforeEach(() => {
  vi.mocked(api).mockReset().mockResolvedValue(undefined);
  vi.mocked(toast.error).mockReset();
});

describe("OverviewProblems", () => {
  it("renders nothing without unsilenced or silenced problems", () => {
    mount([]);
    expect(
      screen.queryByRole("region", { name: "Problems" }),
    ).not.toBeInTheDocument();
  });

  it("shows a critical row with its state word, detail, since and owning page", () => {
    mount([problem()], { capabilities: ["system.backups.manage"] });
    const region = within(screen.getByRole("region", { name: "Problems" }));
    expect(region.getByText("Critical")).toBeVisible();
    expect(
      region.getByRole("link", { name: "Offsite backup is late" }),
    ).toHaveAttribute("href", "/backups");
    expect(
      region.getByText(
        "No copy for 3 days; a restore would lose recent changes.",
      ),
    ).toBeVisible();
    expect(region.getByText("2 hours ago")).toBeVisible();
  });

  it("renders the title as plain text without the owning page's capability", () => {
    mount([problem()], { capabilities: [] });
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByText("Offsite backup is late")).toBeVisible();
  });

  it("hides the Silence menu without ops.runtime.manage", () => {
    mount([problem()], {
      capabilities: ["system.backups.manage"],
      silenced: [silencedProblem],
    });
    expect(
      screen.queryByRole("button", { name: /^Silence/ }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /^Unsilence/ }),
    ).not.toBeInTheDocument();
  });

  it("silences for 7 days through the encoded problem URL", async () => {
    const user = userEvent.setup();
    const onChange = mount([problem()]);
    await user.click(
      screen.getByRole("button", { name: "Silence: Offsite backup is late" }),
    );
    const menu = await screen.findByRole("menu");
    for (const name of ["For 24 hours", "For 7 days", "Until it clears"])
      expect(within(menu).getByRole("menuitem", { name })).toBeVisible();
    await user.click(
      within(menu).getByRole("menuitem", { name: "For 7 days" }),
    );
    expect(api).toHaveBeenCalledExactlyOnceWith(
      "/api/admin/ops/problems/backups%3Alate%3Aoffsite/silence",
      "POST",
      { duration: "7d" },
    );
    expect(onChange).toHaveBeenCalledOnce();
    expect(toast.error).not.toHaveBeenCalled();
  });

  it("reports a rejected silence without an optimistic change", async () => {
    vi.mocked(api).mockRejectedValueOnce(new Error("offline"));
    const user = userEvent.setup();
    const onChange = mount([problem()]);
    await user.click(
      screen.getByRole("button", { name: "Silence: Offsite backup is late" }),
    );
    await user.click(
      await screen.findByRole("menuitem", { name: "Until it clears" }),
    );
    expect(api).toHaveBeenCalledWith(
      "/api/admin/ops/problems/backups%3Alate%3Aoffsite/silence",
      "POST",
      { duration: "until_change" },
    );
    expect(toast.error).toHaveBeenCalledWith("Could not silence the problem");
    expect(onChange).not.toHaveBeenCalled();
    expect(
      screen.getByRole("link", { name: "Offsite backup is late" }),
    ).toBeVisible();
  });

  it("keeps silenced problems behind their toggle and unsilences with DELETE", async () => {
    const user = userEvent.setup();
    const onChange = mount([], { silenced: [silencedProblem] });
    expect(screen.getByRole("region", { name: "Problems" })).toBeVisible();
    expect(screen.queryByText("Music disk at 78 %")).not.toBeInTheDocument();
    const toggle = screen.getByRole("button", { name: "1 silenced" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Music disk at 78 %")).toBeVisible();
    expect(screen.getByText("Warning · silenced")).toBeVisible();
    expect(screen.getByText("Until it clears")).toBeVisible();
    await user.click(
      screen.getByRole("button", { name: "Unsilence: Music disk at 78 %" }),
    );
    expect(api).toHaveBeenCalledExactlyOnceWith(
      "/api/admin/ops/problems/storage%3Adisk%3A%2Fmusic/silence",
      "DELETE",
    );
    expect(onChange).toHaveBeenCalledOnce();
  });

  it("marks a problem that escalated after its silence", () => {
    mount([problem({ escalated: true })]);
    const marker = screen.getByText("Escalated after silence");
    expect(marker).toBeVisible();
    expect(marker).toHaveClass("font-mono");
    expect(marker).toHaveClass("text-state-danger-text");
    expect(screen.getByText(/^Since/)).toBeVisible();
  });

  it("uses the warning tone for an escalated warning and omits the marker otherwise", () => {
    mount([
      problem({
        key: "storage:disk:/music",
        severity: "warning",
        title: "Music disk at 78 %",
        escalated: true,
      }),
      problem(),
    ]);
    const markers = screen.getAllByText("Escalated after silence");
    expect(markers).toHaveLength(1);
    expect(markers[0]).toHaveClass("text-state-warning-text");
  });

  it("offers no Silence menu for the injected stall problem", () => {
    mount([
      problem({
        key: "workers:overview_stalled",
        subsystem: "workers",
        title: "Health evaluation has not run for 4 min",
        href: "/tasks",
      }),
      problem(),
    ]);
    expect(
      screen.queryByRole("button", {
        name: "Silence: Health evaluation has not run for 4 min",
      }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Silence: Offsite backup is late" }),
    ).toBeVisible();
  });

  it("expands 'and N more' inline to the full unsilenced list", async () => {
    const user = userEvent.setup();
    const seven = Array.from({ length: 7 }, (_, index) =>
      problem({
        key: `errors:issue:${index}`,
        severity: "warning",
        title: `Problem ${index + 1}`,
        href: "/errors",
      }),
    );
    mount(seven);
    const region = within(screen.getByRole("region", { name: "Problems" }));
    expect(region.getAllByRole("listitem")).toHaveLength(5);
    expect(region.queryByText("Problem 6")).not.toBeInTheDocument();
    const more = region.getByRole("button", { name: "and 2 more" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    expect(region.queryByRole("link", { name: /more/ })).toBeNull();
    await user.click(more);
    expect(region.getAllByRole("listitem")).toHaveLength(7);
    expect(region.getByText("Problem 7")).toBeVisible();
    expect(region.getByRole("button", { name: "Show fewer" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });
});
