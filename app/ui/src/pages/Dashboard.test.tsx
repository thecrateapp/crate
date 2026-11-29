import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "sonner";
import data from "../../../../tests/admin-e2e/fixtures/dashboard-snapshot.json";
import { useOpsSnapshot } from "@/contexts/OpsSnapshotContext";
import type { OpsOverview } from "@/components/admin/overview/overview-model";
import { api } from "@/lib/api";
import { waitForTask } from "@/lib/tasks";
vi.mock("@/lib/tasks", () => ({ waitForTask: vi.fn() }));
import { renderWithAdminProviders } from "@/test/render-with-admin-providers";
import { Dashboard } from "./Dashboard";
vi.mock("@/contexts/OpsSnapshotContext", () => ({ useOpsSnapshot: vi.fn() }));
vi.mock("@/lib/api", () => ({ api: vi.fn() }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
const refresh = vi.fn(async () => {});
const now = Date.parse("2026-10-18T10:00:00Z");
function fresh() {
  const value = structuredClone(data);
  value.snapshot.built_at = "2026-10-18T09:59:45Z";
  value.snapshot.stale_after = "2026-10-18T10:00:45Z";
  value.live.running_tasks[0]!.status = "running";
  value.live.running_tasks[0]!.progress = JSON.stringify({
    done: 3,
    total: 12,
    phase: "processing",
    item: "Costa Norte",
  });
  return Object.assign(value, { overview: overview() });
}
const subsystemRows: [string, string, string, string | null][] = [
  ["services", "Services", "/stack", "14/14"],
  ["workers", "Workers and queues", "/tasks", "2 running · 14 waiting"],
  ["events", "Events", "/system", "0 dead letters"],
  ["api", "API", "/system", "max 420 ms"],
  ["errors", "Errors", "/errors", "0 critical"],
  ["storage", "Storage", "/system", "disk 62 %"],
  ["backups", "Backups", "/backups", "last copy 3 days ago"],
  ["playback", "Playback", "/playback", "98 % ready"],
  ["library", "Library and analysis", "/analysis", "analysis 97 %"],
  ["federation", "Federation", "/federation", null],
  ["acquisition", "Acquisition", "/imports", "4 pending"],
];
function overview(): OpsOverview {
  return {
    evaluated_at: "2026-10-18T09:58:00Z",
    verdict: "critical",
    scope: { checked: 11, no_signal: 1 },
    subsystems: subsystemRows.map(([id, label, href, figure]) => ({
      id,
      label,
      href,
      figure,
      state:
        id === "backups"
          ? "critical"
          : id === "errors"
            ? "warning"
            : id === "federation"
              ? "no_signal"
              : "ok",
      silenced: false,
      reason: id === "federation" ? "stale input" : null,
    })),
    problems: [
      {
        key: "backups:late:offsite",
        subsystem: "backups",
        severity: "critical",
        title: "Offsite backup is late",
        detail: "No copy for 3 days; a restore would lose recent changes.",
        href: "/backups",
        since: "2026-10-18T07:00:00Z",
        silenced: null,
        escalated: false,
      },
      {
        key: "errors:untriaged",
        subsystem: "errors",
        severity: "warning",
        title: "4 new issues untriaged",
        detail: "New errors in 24 h wait for triage in the Error Inbox.",
        href: "/errors",
        since: "2026-10-18T09:00:00Z",
        silenced: null,
        escalated: false,
      },
    ],
    pulse: {
      listeners_now: 3,
      streams_now: 2,
      plays_24h: 140,
      plays_typical: 120,
      imports_24h: 6,
      evaluated_at: "2026-10-18T09:58:00Z",
    },
  };
}
function withOverview(change: (value: OpsOverview) => OpsOverview | null) {
  const value = { ...fresh(), overview: change(overview()) };
  snapshot({
    data: value as unknown as ReturnType<typeof useOpsSnapshot>["data"],
  });
}
function snapshot(overrides: Partial<ReturnType<typeof useOpsSnapshot>> = {}) {
  vi.mocked(useOpsSnapshot).mockReturnValue({
    data: fresh() as unknown as ReturnType<typeof useOpsSnapshot>["data"],
    loading: false,
    error: null,
    refresh,
    ...overrides,
  });
}
function verdict() {
  // EmptyState rows are also status regions; the verdict sits under the page title.
  const title = screen.getByRole("heading", { level: 1, name: "Dashboard" });
  return within(title.parentElement!).getByRole("status");
}
function mount(isAdmin = true, capabilities?: string[]) {
  return renderWithAdminProviders(<Dashboard />, {
    auth: {
      isAdmin,
      hasCapability: (capability) =>
        !capabilities || capabilities.includes(capability),
    },
  });
}
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api).mockReset().mockResolvedValue({ task_id: "sample" });
  vi.mocked(waitForTask).mockReset().mockResolvedValue({ status: "completed" });
  vi.spyOn(Date, "now").mockReturnValue(now);
  snapshot();
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});
describe("Dashboard system overview", () => {
  it("states the verdict and scope in the header and drops the old signals copy", () => {
    mount();
    const line = verdict();
    expect(line).toHaveAttribute("aria-live", "polite");
    expect(line).toHaveTextContent("2 problems · 1 critical");
    expect(
      screen.getByText(
        "11 subsystems checked · 1 without signal · 2 minutes ago",
      ),
    ).toBeVisible();
    for (const text of [
      "Service signals, reported work and interruptions.",
      "Worker availability is not reported here.",
      "PostgreSQL",
      "Library watcher",
      "Needs attention",
    ])
      expect(screen.queryByText(new RegExp(text))).not.toBeInTheDocument();
    expect(
      screen
        .getAllByRole("region")
        .map((region) => region.getAttribute("aria-label")),
    ).toEqual(["Problems", "Subsystems", "Work in progress", "Pulse"]);
    for (const [name, marker] of [
      ["Refresh", "header-refresh"],
      ["Maintenance", "header-maintenance"],
    ]) {
      expect(
        screen.getByRole("button", { name }).querySelector("svg"),
      ).toHaveAttribute("data-admin-ux", marker);
    }
  });
  it("shows a critical problem with its owning page only when its capability is held", () => {
    const { unmount } = mount(true, ["system.backups.manage"]);
    const problems = within(screen.getByRole("region", { name: "Problems" }));
    expect(problems.getAllByText("Critical")[0]).toBeVisible();
    expect(
      problems.getByRole("link", { name: "Offsite backup is late" }),
    ).toHaveAttribute("href", "/backups");
    expect(
      problems.getByText(
        "No copy for 3 days; a restore would lose recent changes.",
      ),
    ).toBeVisible();
    expect(problems.getByText("3 hours ago")).toBeVisible();
    expect(
      problems.queryByRole("link", { name: "4 new issues untriaged" }),
    ).toBeNull();
    expect(problems.getByText("4 new issues untriaged")).toBeVisible();
    unmount();
    mount(true, []);
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByText("Offsite backup is late")).toBeVisible();
  });
  it("hides the Silence menu without ops.runtime.manage", () => {
    const { unmount } = mount();
    expect(
      screen.getByRole("button", { name: "Silence: Offsite backup is late" }),
    ).toBeVisible();
    unmount();
    mount(true, ["system.backups.manage", "ops.health.view"]);
    expect(
      screen.queryByRole("button", { name: /^Silence/ }),
    ).not.toBeInTheDocument();
  });
  it("silences from the page and refreshes the snapshot", async () => {
    const user = userEvent.setup();
    vi.mocked(api).mockResolvedValueOnce(undefined);
    mount();
    await user.click(
      screen.getByRole("button", { name: "Silence: Offsite backup is late" }),
    );
    await user.click(
      await screen.findByRole("menuitem", { name: "For 7 days" }),
    );
    expect(api).toHaveBeenCalledExactlyOnceWith(
      "/api/admin/ops/problems/backups%3Alate%3Aoffsite/silence",
      "POST",
      { duration: "7d" },
    );
    expect(refresh).toHaveBeenCalledWith(true);
  });
  it("omits the Problems panel when nothing is wrong", () => {
    withOverview((value) => ({ ...value, verdict: "ok", problems: [] }));
    mount();
    expect(verdict()).toHaveTextContent("Working");
    expect(
      screen.queryByRole("region", { name: "Problems" }),
    ).not.toBeInTheDocument();
    expect(screen.getAllByRole("region")).toHaveLength(3);
  });
  it("maps every subsystem to a state word, a figure and a capability-gated link", () => {
    const { unmount } = mount();
    const map = within(screen.getByRole("region", { name: "Subsystems" }));
    const list = map.getByRole("list");
    expect(list).toHaveClass("sm:grid-cols-2", "xl:grid-cols-3");
    expect(map.getAllByRole("listitem")).toHaveLength(11);
    for (const [, label, href] of subsystemRows)
      expect(map.getByRole("link", { name: label })).toHaveAttribute(
        "href",
        href,
      );
    expect(map.getByText("14/14")).toBeVisible();
    expect(map.getByText("No signal")).toBeVisible();
    expect(map.getByText("stale input")).toBeVisible();
    expect(map.queryByText("PostgreSQL")).not.toBeInTheDocument();
    unmount();
    mount(true, ["ops.runtime.manage"]);
    const gated = within(screen.getByRole("region", { name: "Subsystems" }));
    expect(gated.getAllByRole("link").map((link) => link.textContent)).toEqual([
      "Services",
    ]);
    expect(gated.getByText("Backups")).toBeVisible();
  });
  it("shows reported progress, trims work to three rows and keeps dated history", () => {
    const value = fresh();
    const [first] = value.live.running_tasks;
    value.live.running_tasks = [
      first!,
      ...[2, 3, 4].map((n) => ({
        ...first!,
        id: `extra-${n}`,
        type: `extra_task_${n}`,
      })),
    ];
    snapshot({
      data: value as unknown as ReturnType<typeof useOpsSnapshot>["data"],
    });
    mount();
    const work = within(
      screen.getByRole("region", { name: "Work in progress" }),
    );
    expect(
      work.getByRole("progressbar", {
        name: "Reported progress: Artist enrichment",
      }),
    ).toHaveAttribute("aria-valuenow", "25");
    expect(
      work.getByRole("link", { name: "Artist enrichment" }),
    ).toHaveAttribute("href", "/tasks?task=sample-running");
    expect(work.queryByText("extra task 4")).not.toBeInTheDocument();
    expect(work.getByText("Showing 3 of 4 reported tasks.")).toBeVisible();
    expect(work.getByText(/^Last recorded failure/)).toBeVisible();
    expect(work.getByRole("link", { name: "All tasks" })).toBeVisible();
  });
  it("prints the usage pulse as one mono line", () => {
    mount();
    expect(
      within(screen.getByRole("region", { name: "Pulse" })).getByText(
        "3 listening · 2 streams · 140 plays in 24 h (typical 120) · 6 imported in 24 h",
      ),
    ).toBeVisible();
  });
  it("expires an open report without polling and mutes every dot", async () => {
    vi.restoreAllMocks();
    vi.useFakeTimers();
    vi.setSystemTime(now);
    const value = fresh();
    value.snapshot.stale_after = "2026-10-18T10:00:01Z";
    snapshot({
      data: value as unknown as ReturnType<typeof useOpsSnapshot>["data"],
    });
    const { container, unmount } = mount();
    expect(verdict()).toHaveTextContent("2 problems · 1 critical");
    await act(async () => {
      vi.advanceTimersByTime(1001);
    });
    expect(verdict()).toHaveTextContent("No recent data");
    const dots = container.querySelectorAll("[data-overview-tone]");
    expect(dots.length).toBeGreaterThan(11);
    for (const dot of dots)
      expect(dot).toHaveAttribute("data-overview-tone", "muted");
    expect(
      within(
        screen.getByRole("region", { name: "Work in progress" }),
      ).getByText(/^Last report ·/),
    ).toBeVisible();
    expect(refresh).not.toHaveBeenCalled();
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
  it("preserves cached data after a refresh error without claiming fresh health", () => {
    snapshot({ error: "offline" });
    mount();
    expect(verdict()).toHaveTextContent("No recent data");
    expect(
      screen.getByRole("region", { name: "Work in progress" }),
    ).toBeVisible();
  });
  it("keeps unknown payloads honest and omits links and maintenance without capabilities", () => {
    snapshot({
      data: { snapshot: {} } as ReturnType<typeof useOpsSnapshot>["data"],
    });
    mount(false, []);
    expect(verdict()).toHaveTextContent("No recent data");
    expect(
      within(screen.getByRole("region", { name: "Subsystems" })).getByText(
        "No subsystem has reported yet",
      ),
    ).toBeVisible();
    expect(
      screen.queryByRole("region", { name: "Problems" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Maintenance" }),
    ).not.toBeInTheDocument();
  });
  it("says the evaluation has not reported yet on a current report without an overview", () => {
    withOverview(() => null);
    mount();
    expect(verdict()).toHaveTextContent(
      "Health evaluation has not reported yet",
    );
    expect(screen.getByText("Usage pulse not reported.")).toBeVisible();
  });
  it("keeps wipe pending and reports its terminal failure rather than announcing completion at enqueue", async () => {
    let finish!: (value: { status: string; error?: string }) => void;
    vi.mocked(waitForTask).mockReturnValue(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    const user = userEvent.setup();
    mount();
    await user.click(screen.getByRole("button", { name: "Maintenance" }));
    await user.click(screen.getByRole("button", { name: "Wipe database" }));
    await user.type(screen.getByLabelText("Type WIPE to confirm"), "WIPE");
    await user.click(screen.getByRole("button", { name: "Wipe Database" }));
    expect(toast.success).not.toHaveBeenCalledWith("Library database wiped");
    expect(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: "Cancel",
      }),
    ).toBeDisabled();
    await act(async () =>
      finish({ status: "failed", error: "worker could not wipe" }),
    );
    expect(toast.error).toHaveBeenCalledWith("worker could not wipe");
    expect(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: "Wipe Database",
      }),
    ).toBeEnabled();
  });
  it.each(["stale", "unavailable", "absent"])(
    "qualifies %s background analysis instead of claiming current activity",
    (kind) => {
      const value = fresh();
      if (kind !== "absent")
        Object.assign(value.analysis, {
          stale: true,
          unavailable: kind === "unavailable",
        });
      snapshot({
        data: value as unknown as ReturnType<typeof useOpsSnapshot>["data"],
      });
      mount();
      const work = within(
        screen.getByRole("region", { name: "Work in progress" }),
      );
      expect(
        work.getByText(
          kind === "stale"
            ? "Background analysis report out of date."
            : kind === "absent"
              ? "Background analysis report freshness unknown."
              : "Background analysis activity unavailable.",
        ),
      ).toBeVisible();
      if (kind === "unavailable")
        expect(
          work.queryByRole("list", { name: "Background analysis activity" }),
        ).not.toBeInTheDocument();
      else expect(work.getAllByText(/last reported active$/)).toHaveLength(2);
    },
  );
  it("names initial loading and first-load retry without invented counters", async () => {
    snapshot({ data: null, loading: true });
    const { unmount } = mount();
    expect(
      screen.getByRole("status", { name: "Loading dashboard" }),
    ).toBeVisible();
    unmount();
    snapshot({ data: null, error: "offline" });
    mount();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Failed to load dashboard",
    );
    await userEvent
      .setup()
      .click(screen.getByRole("button", { name: "Retry" }));
    expect(refresh).toHaveBeenCalledWith(true);
  });
  it("retains the last report while a background refresh is loading", () => {
    snapshot({ loading: true });
    mount();
    expect(screen.getByRole("region", { name: "Subsystems" })).toBeVisible();
  });
  it("keeps only sync available for a non-admin with import capability", async () => {
    mount(false, ["library.import.manage", "library.maintenance.manage"]);
    await userEvent
      .setup()
      .click(screen.getByRole("button", { name: "Maintenance" }));
    const dialog = screen.getByRole("dialog", { name: "Library maintenance" });
    expect(
      within(dialog).getByRole("button", { name: "Sync library" }),
    ).toBeVisible();
    expect(
      within(dialog).queryByRole("button", { name: "Wipe database" }),
    ).not.toBeInTheDocument();
  });
  it.each([false, true])(
    "preserves sync result and failure recovery: %s",
    async (fail) => {
      if (fail) vi.mocked(api).mockRejectedValueOnce(new Error("offline"));
      mount();
      const user = userEvent.setup();
      await user.click(screen.getByRole("button", { name: "Maintenance" }));
      await user.click(screen.getByRole("button", { name: "Sync library" }));
      expect(api).toHaveBeenCalledExactlyOnceWith(
        "/api/tasks/sync-library",
        "POST",
      );
      if (fail) {
        expect(toast.error).toHaveBeenCalledWith(
          "Sync already running or failed",
        );
        expect(refresh).not.toHaveBeenCalled();
      } else {
        expect(toast.success).toHaveBeenCalledWith("Library sync started");
        expect(refresh).toHaveBeenCalledWith(true);
      }
    },
  );
  it.each([
    [
      "Rebuild library",
      "Rebuild Library",
      "REBUILD",
      "/api/manage/rebuild",
      undefined,
      "Library rebuild started",
      "Failed to start rebuild",
    ],
    [
      "Wipe database",
      "Wipe Database",
      "WIPE",
      "/api/manage/wipe",
      { rebuild: false },
      "Library database wiped",
      "Failed to wipe database",
    ],
  ] as const)(
    "retains typed %s and cancellation",
    async (trigger, confirm, word, path, body, success, error) => {
      mount();
      const user = userEvent.setup();
      await user.click(screen.getByRole("button", { name: "Maintenance" }));
      const open = screen.getByRole("button", { name: trigger });
      await user.click(open);
      let dialog = screen.getByRole("alertdialog");
      expect(
        within(dialog).getByRole("button", { name: confirm }),
      ).toBeDisabled();
      await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
      expect(api).not.toHaveBeenCalled();
      await user.click(open);
      dialog = screen.getByRole("alertdialog");
      await user.type(
        within(dialog).getByLabelText(`Type ${word} to confirm`),
        word,
      );
      await user.click(within(dialog).getByRole("button", { name: confirm }));
      expect(api).toHaveBeenCalledWith(
        ...(body ? [path, "POST", body] : [path, "POST"]),
      );
      expect(toast.success).toHaveBeenCalledWith(success);
      expect(refresh).toHaveBeenCalledWith(true);
      vi.mocked(api).mockRejectedValueOnce(new Error("offline"));
      await user.click(open);
      dialog = screen.getByRole("alertdialog");
      await user.type(
        within(dialog).getByLabelText(`Type ${word} to confirm`),
        word,
      );
      await user.click(within(dialog).getByRole("button", { name: confirm }));
      expect(toast.error).toHaveBeenCalledWith(error);
    },
  );
});
