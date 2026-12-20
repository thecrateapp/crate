import { beforeEach, describe, expect, it, vi } from "vitest";
import { createRef } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Button } from "@crate/ui/shadcn/button";
import { AIButton } from "./AIButton";

const { useActionLLMStatusMock } = vi.hoisted(() => ({
  useActionLLMStatusMock: vi.fn(),
}));

vi.mock("@/hooks/use-llm", () => ({
  useActionLLMStatus: useActionLLMStatusMock,
}));

beforeEach(() => {
  useActionLLMStatusMock.mockReturnValue({
    available: true,
    model: "test-model",
    provider: "test",
  });
});

describe("AIButton", () => {
  it("renders children", () => {
    render(<AIButton actionId="genres.eq.propose">Generate</AIButton>);
    expect(useActionLLMStatusMock).toHaveBeenCalledWith("genres.eq.propose");
    expect(
      screen.getByRole("button", { name: /Generate/i }),
    ).toBeInTheDocument();
    // At rest the button wears the idle orb, not the robot glyph.
    const orb = screen
      .getByRole("button")
      .querySelector('[data-admin-ux="ai-thinking-orb"]');
    expect(orb).toHaveAttribute("data-ai-orb-phase", "idle");
    expect(orb).toHaveAttribute("data-ai-orb-state", "idle");
    expect(orb).toHaveAttribute("data-ai-orb-variant", "blink");
    expect(orb?.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    expect(orb?.querySelector("svg")).toHaveAttribute("width", "20");
    expect(
      screen.getByRole("button").querySelector('[data-admin-ux="ai-bot"]'),
    ).toBeNull();
  });

  it.each([
    { available: false, error: "LLM provider is not configured" },
    null,
    undefined,
  ])("does not render without an available action model (%j)", (status) => {
    useActionLLMStatusMock.mockReturnValue(status);

    const { container } = render(
      <AIButton actionId="genres.eq.propose">Generate</AIButton>,
    );

    expect(container).toBeEmptyDOMElement();
  });

  it("uses the shared primary recipe and 44px size without a decorative wrapper", () => {
    const { container } = render(
      <>
        <AIButton actionId="genres.eq.propose">Research with AI</AIButton>
        <Button size="lg">Canonical action</Button>
      </>,
    );

    const button = screen.getByRole("button", { name: "Research with AI" });
    const canonical = screen.getByRole("button", { name: "Canonical action" });
    expect(button.className).toBe(canonical.className);
    expect(button).toHaveAttribute("data-variant", "default");
    expect(button).toHaveAttribute("data-size", "lg");
    expect(button).toHaveClass("h-11");
    expect(button.parentElement).toBe(container);
    expect(container.children).toHaveLength(2);
  });

  it("replaces the robot with the action's own orb while loading, at full opacity", () => {
    render(
      <AIButton actionId="playlists.description.generate" loading>
        Generate description with AI
      </AIButton>,
    );
    const button = screen.getByRole("button", {
      name: "Generate description with AI",
    });
    expect(button).toHaveAttribute("aria-busy", "true");
    expect(button).toBeDisabled();
    expect(button.style.opacity).toBe("1");
    const orb = button.querySelector('[data-admin-ux="ai-thinking-orb"]');
    expect(orb?.tagName).toBe("SPAN");
    // The kind comes from the action id alone.
    expect(orb).toHaveAttribute("data-ai-orb-kind", "playlist-description");
    expect(orb).toHaveAttribute("data-ai-orb-state", "working");
    expect(orb).toHaveAttribute("data-ai-orb-variant", "default");
    // The button text names the work; the orb stays out of the accessible name.
    expect(orb?.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    expect(button.querySelector('[data-admin-ux="ai-bot"]')).toBeNull();
    expect(button.querySelector('[data-slot="button-spinner"]')).toBeNull();
  });

  it("lets a site override the kind derived from the action id", () => {
    render(
      <AIButton
        actionId="genres.description.generate"
        kind="taxonomy-inference"
        loading
      >
        Infer taxonomy
      </AIButton>,
    );
    const orb = screen
      .getByRole("button", { name: "Infer taxonomy" })
      .querySelector('[data-admin-ux="ai-thinking-orb"]');
    expect(orb).toHaveAttribute("data-ai-orb-kind", "taxonomy-inference");
    expect(orb).toHaveAttribute("data-ai-orb-state", "reasoning");
    expect(orb).toHaveAttribute("data-ai-orb-variant", "twins");
  });

  it("is disabled when loading", () => {
    render(
      <AIButton actionId="genres.eq.propose" loading>
        Generate
      </AIButton>,
    );
    expect(screen.getByRole("button")).toBeDisabled();
  });

  it("is disabled when disabled prop is true", () => {
    render(
      <AIButton actionId="genres.eq.propose" disabled>
        Generate
      </AIButton>,
    );
    expect(screen.getByRole("button")).toBeDisabled();
  });

  it("calls onClick when clicked", async () => {
    const handleClick = vi.fn();
    render(
      <AIButton actionId="genres.eq.propose" onClick={handleClick}>
        Generate
      </AIButton>,
    );
    await userEvent.click(screen.getByRole("button"));
    expect(handleClick).toHaveBeenCalledTimes(1);
  });

  it("keeps the button stable while pending and blocks duplicate activation", async () => {
    const user = userEvent.setup();
    const onClick = vi.fn();
    const { rerender } = render(
      <AIButton actionId="playlists.description.generate" onClick={onClick}>
        Generate description with AI
      </AIButton>,
    );
    const button = screen.getByRole("button", {
      name: "Generate description with AI",
    });
    button.focus();
    await user.keyboard("{Enter}");
    expect(onClick).toHaveBeenCalledTimes(1);

    rerender(
      <AIButton
        actionId="playlists.description.generate"
        onClick={onClick}
        loading
      >
        Generate description with AI
      </AIButton>,
    );
    expect(screen.getByRole("button")).toBe(button);
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-busy", "true");
    await user.click(button);
    expect(onClick).toHaveBeenCalledTimes(1);

    rerender(
      <AIButton actionId="playlists.description.generate" onClick={onClick}>
        Generate description with AI
      </AIButton>,
    );
    expect(screen.getByRole("button")).toBe(button);
    expect(button).toBeEnabled();
    expect(button).not.toHaveAttribute("aria-busy");
    expect(button.querySelector('[data-ai-orb-phase="idle"]')).not.toBeNull();
    expect(button.querySelector('[data-slot="button-spinner"]')).toBeNull();
  });

  it("forwards consumer button attributes and refs", () => {
    const ref = createRef<HTMLButtonElement>();
    render(
      <AIButton
        actionId="playlists.description.generate"
        type="submit"
        className="w-full"
        aria-describedby="generation-help"
        ref={ref}
      >
        Generate
      </AIButton>,
    );
    const button = screen.getByRole("button", { name: "Generate" });
    expect(ref.current).toBe(button);
    expect(button).toHaveAttribute("type", "submit");
    expect(button).toHaveAttribute("aria-describedby", "generation-help");
    expect(button).toHaveClass("w-full");
  });
});
