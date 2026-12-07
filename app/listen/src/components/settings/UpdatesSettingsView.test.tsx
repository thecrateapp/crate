import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { renderWithListenProviders } from "@/test/render-with-listen-providers";

import { UpdatesSettingsView } from "./UpdatesSettingsView";

function renderView(
  props: Partial<React.ComponentProps<typeof UpdatesSettingsView>> = {},
) {
  const handlers = {
    onCheck: vi.fn(),
    onInstall: vi.fn(),
    onOpenReleases: vi.fn(),
  };
  renderWithListenProviders(
    <UpdatesSettingsView
      installedVersion="3.8.2"
      status="idle"
      version={null}
      progress={null}
      inPlace
      {...handlers}
      {...props}
    />,
  );
  return handlers;
}

describe("UpdatesSettingsView", () => {
  it("shows the installed version", () => {
    renderView();

    expect(screen.getByText("Installed version: 3.8.2")).toBeInTheDocument();
  });

  it("hides the installed version when it is unknown", () => {
    renderView({ installedVersion: null });

    expect(screen.queryByText(/Installed version/)).not.toBeInTheDocument();
  });

  it("offers a manual check while idle and checks on click", () => {
    const { onCheck } = renderView();

    fireEvent.click(screen.getByRole("button", { name: "Check for updates" }));

    expect(onCheck).toHaveBeenCalledOnce();
  });

  it("says the app is up to date", () => {
    renderView({ status: "upToDate" });

    expect(screen.getByRole("status")).toHaveTextContent(
      "Crate is up to date.",
    );
  });

  it("disables the check while one is running", () => {
    renderView({ status: "checking" });

    expect(
      screen.getByRole("button", { name: "Check for updates" }),
    ).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent(
      "Checking for updates...",
    );
  });

  it("offers to install and restart when an update can install in place", () => {
    const { onInstall } = renderView({ status: "available", version: "3.9.0" });

    expect(screen.getByRole("status")).toHaveTextContent(
      "Version 3.9.0 is available.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Install update" }));
    expect(onInstall).toHaveBeenCalledOnce();
  });

  it("sends a packaged install to the releases page instead of installing", () => {
    const { onInstall, onOpenReleases } = renderView({
      status: "available",
      version: "3.9.0",
      inPlace: false,
    });

    expect(
      screen.queryByRole("button", { name: "Install update" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("package manager");
    fireEvent.click(screen.getByRole("button", { name: "Open releases page" }));
    expect(onOpenReleases).toHaveBeenCalledOnce();
    expect(onInstall).not.toHaveBeenCalled();
  });

  it("explains the permission the system asks for and keeps the install on offer", () => {
    const { onInstall } = renderView({
      status: "permission",
      version: "3.9.0",
    });

    expect(screen.getByRole("status")).toHaveTextContent(
      "Allow Crate to install updates in the system settings, then try again.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Install update" }));
    expect(onInstall).toHaveBeenCalledOnce();
  });

  it("shows the download percentage", () => {
    renderView({ status: "downloading", version: "3.9.0", progress: 0.426 });

    expect(screen.getByRole("status")).toHaveTextContent(
      "Downloading version 3.9.0... 43%",
    );
    expect(
      screen.getByRole("button", { name: "Check for updates" }),
    ).toBeDisabled();
  });

  it("shows the download without a percentage while the size is unknown", () => {
    renderView({ status: "downloading", version: "3.9.0", progress: null });

    expect(screen.getByRole("status")).toHaveTextContent(
      "Downloading version 3.9.0...",
    );
    expect(screen.getByRole("status")).not.toHaveTextContent("%");
  });

  it("shows a friendly error and lets the user retry", () => {
    const { onCheck } = renderView({ status: "error" });

    expect(screen.getByRole("status")).toHaveTextContent(
      "Could not check for updates. Try again later.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    expect(onCheck).toHaveBeenCalledOnce();
  });
});
