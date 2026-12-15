import { describe, expect, it, vi } from "vitest";

import {
  loadSecureSessionErrorCopy,
  renderSecureSessionError,
  type SecureSessionErrorCopy,
} from "./secure-session-error";

const copy: SecureSessionErrorCopy = {
  title: "Title",
  message: "Generic message",
  retry: "Retry",
  corruptMessage: "Session for {server} is damaged",
  clear: "Sign out of {server}",
  clearFailed: "Could not clear",
};

async function flush() {
  await Promise.resolve();
  await Promise.resolve();
}

describe("renderSecureSessionError", () => {
  it("renders the recovery view using the themed surface classes", () => {
    const root = document.createElement("div");

    renderSecureSessionError(root, { copy });

    expect(root.firstElementChild).toHaveClass("listen-secure-session-error");
    expect(root.querySelector("section")).toHaveClass(
      "listen-secure-session-error__content",
    );
    expect(root.querySelector("p")).toHaveClass(
      "listen-secure-session-error__message",
    );
    expect(root.querySelector("button")).toHaveClass(
      "listen-secure-session-error__retry",
    );
    expect(root.innerHTML).not.toMatch(/#[0-9a-f]{3,8}|rgba?\(/i);
    expect(
      root.querySelector(".listen-secure-session-error__clear"),
    ).toBeNull();
  });

  it("uses the Spanish catalog when the device locale is Spanish", async () => {
    const root = document.createElement("div");

    renderSecureSessionError(root, {
      copy: await loadSecureSessionErrorCopy("es"),
    });

    expect(root.querySelector("h1")).toHaveTextContent(
      "No se puede desbloquear esta sesión",
    );
    expect(root.querySelector("button")).toHaveTextContent("Reintentar");
  });

  it("offers to clear only the damaged server session, then reloads", async () => {
    const root = document.createElement("div");
    const clear = vi.fn(async () => {});
    const reload = vi.fn();

    renderSecureSessionError(root, {
      copy,
      corruptServer: { label: "home.example", clear },
      reload,
    });

    expect(root.querySelector("p")).toHaveTextContent(
      "Session for home.example is damaged",
    );
    const button = root.querySelector<HTMLButtonElement>(
      ".listen-secure-session-error__clear",
    )!;
    expect(button).toHaveTextContent("Sign out of home.example");

    button.click();
    await flush();

    expect(clear).toHaveBeenCalledTimes(1);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("keeps the screen usable when clearing fails", async () => {
    const root = document.createElement("div");
    const reload = vi.fn();

    renderSecureSessionError(root, {
      copy,
      corruptServer: {
        label: "home.example",
        clear: vi.fn(async () => {
          throw new Error("keychain locked");
        }),
      },
      reload,
    });
    const button = root.querySelector<HTMLButtonElement>(
      ".listen-secure-session-error__clear",
    )!;
    button.click();
    await flush();

    expect(reload).not.toHaveBeenCalled();
    expect(root.querySelector("p")).toHaveTextContent("Could not clear");
    expect(button.disabled).toBe(false);
  });

  it("renders server labels as text, never as markup", () => {
    const root = document.createElement("div");

    renderSecureSessionError(root, {
      copy,
      corruptServer: { label: "<img src=x onerror=alert(1)>", clear: vi.fn() },
    });

    expect(root.querySelector("img")).toBeNull();
  });
});
