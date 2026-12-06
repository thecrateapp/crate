import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { CRASH_REPORTS_STORAGE_KEY } from "../../../../shared/web/sentry";

import { PrivacySection } from "./PrivacySection";

describe("PrivacySection", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("starts with crash reports on and stores the opt-out", () => {
    render(<PrivacySection />);
    const toggle = screen.getByRole("switch");
    expect(toggle).toBeChecked();

    fireEvent.click(toggle);

    expect(toggle).not.toBeChecked();
    expect(localStorage.getItem(CRASH_REPORTS_STORAGE_KEY)).toBe("off");
  });

  it("reflects an earlier opt-out and can turn reports back on", () => {
    localStorage.setItem(CRASH_REPORTS_STORAGE_KEY, "off");
    render(<PrivacySection />);
    const toggle = screen.getByRole("switch");
    expect(toggle).not.toBeChecked();

    fireEvent.click(toggle);

    expect(localStorage.getItem(CRASH_REPORTS_STORAGE_KEY)).toBeNull();
  });
});
