import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { setUiPreferences } from "@crate/ui/lib/interface-preferences";

const { orbProps } = vi.hoisted(() => ({
  orbProps: vi.fn(),
}));

vi.mock("thinking-orbs", () => ({
  ThinkingOrb: (props: Record<string, unknown>) => {
    orbProps(props);
    const { state, size, theme, paused, ...rest } = props;
    void state;
    void size;
    void theme;
    void paused;
    return <canvas role="img" {...rest} />;
  },
}));

import { AI_ACTION_ORB_STATE, AiThinkingOrb } from "./AiThinkingOrb";

afterEach(() => {
  act(() => {
    setUiPreferences({ motion: "system" });
  });
  orbProps.mockClear();
});

describe("AiThinkingOrb", () => {
  it("maps each AI action to the verb its orb shows", () => {
    expect(AI_ACTION_ORB_STATE).toEqual({
      "facet-inference": "searching",
      "album-enrichment": "searching",
      "taxonomy-inference": "connecting",
      "taxonomy-node-enrichment": "connecting",
      "biography-research": "composing",
      "playlist-description": "composing",
      "artwork-analysis": "shaping",
    });
  });

  it("renders the library orb at 20 px with dark ink and an accessible name", () => {
    render(<AiThinkingOrb kind="artwork-analysis" label="Analyzing cover" />);
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({
        state: "shaping",
        size: 20,
        // Admin is dark-only and sets no theme marker; never follow the OS.
        theme: "dark",
        paused: false,
      }),
    );
    const orb = screen.getByRole("img", { name: "Analyzing cover" });
    expect(orb).toHaveAttribute("data-admin-ux", "ai-thinking-orb");
    expect(orb).toHaveAttribute("data-ai-orb-state", "shaping");
    expect(orb).not.toHaveAttribute("aria-hidden");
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
  });

  it("can stay out of the accessibility tree inside a labelled text button", () => {
    render(
      <AiThinkingOrb
        kind="playlist-description"
        label="Generating with AI"
        decorative
        size={64}
      />,
    );
    expect(orbProps).toHaveBeenLastCalledWith(
      expect.objectContaining({ state: "composing", size: 64 }),
    );
    expect(
      document.querySelector('[data-admin-ux="ai-thinking-orb"]'),
    ).toHaveAttribute("aria-hidden", "true");
  });
});
