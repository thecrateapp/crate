import { screen } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import { renderWithListenProviders } from "@/test/render-with-listen-providers";
import { LanguageSettingsView } from "./LanguageSettingsView";
import { DevicesView } from "./DevicesView";
describe("settings read-only value case", () => {
  it.each([
    "Current language: English",
    "Last seen Oct 20, 2026, 14:29",
    "Desktop app · Linux",
  ])("preserves prose/value case for %s", (text) => {
    renderWithListenProviders(
      <>
        <LanguageSettingsView
          selection="auto"
          activeLanguage="English"
          options={[]}
          onChange={vi.fn()}
        />
        <DevicesView
          devices={[
            {
              id: "desktop",
              name: "My desktop",
              meta: "Desktop app · Linux",
              lastSeen: "Oct 20, 2026, 14:29",
              current: false,
              connect: { active: true },
              native: false,
            },
          ]}
          loading={false}
          error={false}
          connect={{ enabled: true, updating: false, onToggle: vi.fn() }}
          revokingId={null}
          onRetry={vi.fn()}
          onRevoke={vi.fn()}
        />
      </>,
    );
    expect(screen.getByText(text).closest(".uppercase")).toBeNull();
  });
});
