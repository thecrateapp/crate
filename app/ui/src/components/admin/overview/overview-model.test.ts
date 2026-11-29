import { describe, expect, it } from "vitest";
import {
  getOverviewModel,
  type OpsOverview,
  type OpsOverviewProblem,
} from "./overview-model";

const now = Date.parse("2026-11-29T12:00:00Z");

function problem(
  key: string,
  severity: "warning" | "critical" = "warning",
  silenced: OpsOverviewProblem["silenced"] = null,
): OpsOverviewProblem {
  return {
    key,
    subsystem: "library",
    severity,
    title: `Problem ${key}`,
    detail: "",
    href: "/system",
    since: null,
    silenced,
    escalated: false,
  };
}

function overview(overrides: Partial<OpsOverview> = {}): OpsOverview {
  return {
    evaluated_at: "2026-11-29T11:58:00Z",
    verdict: "ok",
    scope: { checked: 9, no_signal: 0 },
    subsystems: [
      {
        id: "library",
        label: "Library",
        state: "ok",
        silenced: false,
        figure: null,
        href: "/library",
        reason: null,
      },
    ],
    problems: [],
    pulse: null,
    ...overrides,
  };
}

describe("getOverviewModel", () => {
  it("says Working when nothing is unsilenced", () => {
    const model = getOverviewModel(overview(), "current", now);
    expect(model.sentence).toBe("Working");
    expect(model.tone).toBe("ok");
    expect(model.problems).toEqual([]);
    expect(model.moreCount).toBe(0);
  });

  it("says No subsystem reporting when nothing was checked", () => {
    const model = getOverviewModel(
      overview({ scope: { checked: 0, no_signal: 9 } }),
      "current",
      now,
    );
    expect(model.sentence).toBe("No subsystem reporting");
    expect(model.tone).toBe("muted");
  });

  it("still counts unsilenced problems when nothing was checked", () => {
    const model = getOverviewModel(
      overview({
        scope: { checked: 0, no_signal: 9 },
        problems: [problem("a", "critical")],
      }),
      "current",
      now,
    );
    expect(model.sentence).toBe("1 problem · 1 critical");
    expect(model.tone).toBe("critical");
  });

  it("counts one problem in the singular", () => {
    const model = getOverviewModel(
      overview({ problems: [problem("a")] }),
      "current",
      now,
    );
    expect(model.sentence).toBe("1 problem");
    expect(model.tone).toBe("warning");
  });

  it("counts problems and adds the critical count", () => {
    const model = getOverviewModel(
      overview({
        problems: [problem("a"), problem("b", "critical"), problem("c")],
      }),
      "current",
      now,
    );
    expect(model.sentence).toBe("3 problems · 1 critical");
    expect(model.tone).toBe("critical");
  });

  it("omits the critical suffix when there are none", () => {
    const model = getOverviewModel(
      overview({ problems: [problem("a"), problem("b")] }),
      "current",
      now,
    );
    expect(model.sentence).toBe("2 problems");
  });

  it("overrides everything with No recent data when not current", () => {
    for (const freshness of ["stale", "unknown"] as const) {
      const model = getOverviewModel(overview(), freshness, now);
      expect(model.sentence).toBe("No recent data");
      expect(model.tone).toBe("muted");
    }
  });

  it("renders the not-reported sentence and an empty subsystem list without throwing for undefined overview", () => {
    for (const missing of [undefined, null]) {
      const model = getOverviewModel(missing, "current", now);
      expect(model.sentence).toBe("Health evaluation has not reported yet");
      expect(model.tone).toBe("muted");
      expect(model.subsystems).toEqual([]);
      expect(model.problems).toEqual([]);
      expect(model.allProblems).toEqual([]);
      expect(model.silenced).toEqual([]);
      expect(model.scope).toBe("");
      expect(model.pulse).toBeNull();
    }
  });

  it("describes the scope with and without subsystems lacking signal", () => {
    expect(getOverviewModel(overview(), "current", now).scope).toBe(
      "9 subsystems checked · 2 minutes ago",
    );
    expect(
      getOverviewModel(
        overview({ scope: { checked: 9, no_signal: 2 } }),
        "current",
        now,
      ).scope,
    ).toBe("9 subsystems checked · 2 without signal · 2 minutes ago");
  });

  it("shows the first 5 unsilenced problems and counts the rest", () => {
    const problems = Array.from({ length: 7 }, (_, i) => problem(`p${i}`));
    const model = getOverviewModel(overview({ problems }), "current", now);
    expect(model.problems.map((p) => p.key)).toEqual([
      "p0",
      "p1",
      "p2",
      "p3",
      "p4",
    ]);
    expect(model.moreCount).toBe(2);
    expect(model.allProblems.map((p) => p.key)).toHaveLength(7);
    expect(model.sentence).toBe("7 problems");
  });

  it("splits silenced problems out of the count", () => {
    const model = getOverviewModel(
      overview({
        problems: [
          problem("a", "critical", { until: null, by: 1 }),
          problem("b"),
        ],
      }),
      "current",
      now,
    );
    expect(model.sentence).toBe("1 problem");
    expect(model.tone).toBe("warning");
    expect(model.problems.map((p) => p.key)).toEqual(["b"]);
    expect(model.silenced.map((p) => p.key)).toEqual(["a"]);
  });

  it("says Working when every problem is silenced", () => {
    const model = getOverviewModel(
      overview({
        problems: [problem("a", "critical", { until: null, by: null })],
      }),
      "current",
      now,
    );
    expect(model.sentence).toBe("Working");
    expect(model.tone).toBe("ok");
  });

  it("formats the pulse with and without a typical value", () => {
    const pulse = {
      listeners_now: 4,
      streams_now: 3,
      plays_24h: 120,
      plays_typical: 100,
      imports_24h: 7,
      evaluated_at: "2026-11-29T11:59:00Z",
    };
    expect(getOverviewModel(overview({ pulse }), "current", now).pulse).toBe(
      "4 listening · 3 streams · 120 plays in 24 h (typical 100) · 7 imported in 24 h",
    );
    expect(
      getOverviewModel(
        overview({ pulse: { ...pulse, plays_typical: null } }),
        "current",
        now,
      ).pulse,
    ).toBe("4 listening · 3 streams · 120 plays in 24 h · 7 imported in 24 h");
  });

  it("keeps subsystems unchanged", () => {
    const o = overview();
    expect(getOverviewModel(o, "current", now).subsystems).toBe(o.subsystems);
  });
});
