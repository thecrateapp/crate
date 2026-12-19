import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { setUiPreferences } from "@crate/ui/lib/interface-preferences";

const { orbProps } = vi.hoisted(() => ({
  orbProps: vi.fn(),
}));

// The library draws into an svg with requestAnimationFrame; the wrapper's
// contract is the props it passes, so assert on those.
vi.mock("@yogesharc/thinking-orbs", () => ({
  Orb: (props: Record<string, unknown>) => {
    orbProps(props);
    const { label } = props;
    return label ? (
      <svg role="img" aria-label={String(label)} />
    ) : (
      <svg aria-hidden="true" />
    );
  },
}));

import { AiThinkingOrb } from "./AiThinkingOrb";

function stubOsReducedMotion(matches: boolean) {
  const listeners = new Set<() => void>();
  const media = {
    get matches() {
      return matches;
    },
    media: "(prefers-reduced-motion: reduce)",
    addEventListener: (_: string, fn: () => void) => listeners.add(fn),
    removeEventListener: (_: string, fn: () => void) => listeners.delete(fn),
  };
  vi.spyOn(window, "matchMedia").mockReturnValue(
    media as unknown as MediaQueryList,
  );
  return {
    set(value: boolean) {
      matches = value;
      listeners.forEach((fn) => fn());
    },
  };
}

afterEach(() => {
  act(() => {
    setUiPreferences({ motion: "system" });
  });
  vi.restoreAllMocks();
  orbProps.mockClear();
});

describe("AiThinkingOrb", () => {
  it("renders the library orb at 20 px with the kind's state, variant and an accessible name", () => {
    render(<AiThinkingOrb kind="artwork-analysis" label="Analyzing cover" />);
    expect(orbProps).toHaveBeenLastCalledWith({
      state: "using",
      variant: "zoom",
      size: 20,
      paused: false,
      label: "Analyzing cover",
      className: "size-(--ai-orb-size) shrink-0",
    });
    const orb = screen.getByRole("img", { name: "Analyzing cover" });
    const host = orb.parentElement;
    expect(host).toHaveAttribute("data-admin-ux", "ai-thinking-orb");
    expect(host).toHaveAttribute("data-ai-orb-kind", "artwork-analysis");
    expect(host).toHaveAttribute("data-ai-orb-state", "using");
    expect(host).toHaveAttribute("data-ai-orb-variant", "zoom");
    expect(host).toHaveAttribute("data-ai-orb-motion", "live");
    // No Crate tint: the library draws in currentColor, white on dark Admin.
    expect(host).toHaveClass("text-white", "shrink-0");
    // Button sizes bare descendant svgs to 18 px; the orb keeps its own size.
    expect(host?.style.getPropertyValue("--ai-orb-size")).toBe("20px");
  });

  it("freezes on one frame when Crate's reduced-motion preference is on", () => {
    render(<AiThinkingOrb kind="facet-inference" label="Inferring facets" />);
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ paused: false }),
    );
    act(() => {
      setUiPreferences({ motion: "reduced" });
    });
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ paused: true }),
    );
    expect(
      document.querySelector('[data-admin-ux="ai-thinking-orb"]'),
    ).toHaveAttribute("data-ai-orb-motion", "static");
  });

  it("follows the OS reduced-motion query live, which the library reads only once", () => {
    const os = stubOsReducedMotion(false);
    render(<AiThinkingOrb kind="facet-inference" label="Inferring facets" />);
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ paused: false }),
    );
    act(() => os.set(true));
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ paused: true }),
    );
  });

  it("starts frozen when the OS already prefers reduced motion", () => {
    stubOsReducedMotion(true);
    render(<AiThinkingOrb kind="album-enrichment" label="Enriching album" />);
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ paused: true }),
    );
  });

  it("honours an explicit paused override", () => {
    render(<AiThinkingOrb kind="error-triage" label="Triaging" paused />);
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ paused: true }),
    );
  });

  it("wears the shared idle orb at rest, decorative, at the control's size and white", () => {
    render(
      <AiThinkingOrb
        actionId="artists.facets.infer"
        running={false}
        label="Inferring facets"
      />,
    );
    expect(orbProps).toHaveBeenLastCalledWith({
      state: "idle",
      variant: "blink",
      size: 20,
      paused: false,
      label: undefined,
      className: "size-(--ai-orb-size) shrink-0",
    });
    // Idle is the same for every kind and never names itself to assistive tech.
    expect(screen.queryByRole("img")).toBeNull();
    const host = document.querySelector('[data-admin-ux="ai-thinking-orb"]');
    expect(host).toHaveAttribute("data-ai-orb-phase", "idle");
    expect(host).toHaveAttribute("data-ai-orb-state", "idle");
    expect(host).toHaveAttribute("data-ai-orb-variant", "blink");
    expect(host).not.toHaveAttribute("data-ai-orb-kind");
    expect(host).toHaveClass("text-white", "shrink-0");
  });

  it("renders the idle orb without an action or kind", () => {
    render(<AiThinkingOrb running={false} label="Anything" />);
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ state: "idle", variant: "blink" }),
    );
  });

  it("freezes the idle orb under reduced motion like the running ones", () => {
    const os = stubOsReducedMotion(false);
    render(<AiThinkingOrb running={false} label="Anything" />);
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ paused: false }),
    );
    act(() => {
      setUiPreferences({ motion: "reduced" });
    });
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ paused: true }),
    );
    act(() => {
      setUiPreferences({ motion: "system" });
    });
    act(() => os.set(true));
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ paused: true }),
    );
  });

  it("stays out of the accessibility tree and renders at 64 px for long waits", () => {
    render(
      <AiThinkingOrb
        kind="playlist-description"
        label="Generating with AI"
        decorative
        size={64}
      />,
    );
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({
        state: "working",
        variant: "default",
        size: 64,
        label: undefined,
      }),
    );
    expect(
      document
        .querySelector<HTMLElement>('[data-admin-ux="ai-thinking-orb"]')
        ?.style.getPropertyValue("--ai-orb-size"),
    ).toBe("64px");
    expect(screen.queryByRole("img")).toBeNull();
    expect(
      document.querySelector('[data-admin-ux="ai-thinking-orb"] svg'),
    ).toHaveAttribute("aria-hidden", "true");
  });
});
