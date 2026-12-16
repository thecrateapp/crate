import { beforeEach, describe, expect, it, vi } from "vitest";

const { clearCorrupt } = vi.hoisted(() => ({ clearCorrupt: vi.fn() }));

vi.mock("@/lib/server-store", async () => {
  const secrets = await vi.importActual<
    typeof import("@/lib/server-store-secrets")
  >("@/lib/server-store-secrets");
  return {
    clearCorruptSecureSession: clearCorrupt,
    findSecureSessionCorruptError: secrets.findSecureSessionCorruptError,
    getServerById: (id: string) =>
      id === "server-1" ? { id, label: "home.example" } : null,
  };
});

import { renderSecureSessionRecovery } from "@/lib/secure-session-recovery";
import { SecureSessionCorruptError } from "@/lib/server-store-secrets";

describe("renderSecureSessionRecovery", () => {
  beforeEach(() => {
    localStorage.clear();
    clearCorrupt.mockReset().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "languages", {
      value: ["es-ES"],
      configurable: true,
    });
  });

  it("shows the generic message in the boot locale for other failures", async () => {
    const root = document.createElement("div");

    await renderSecureSessionRecovery(root, new Error("keychain locked"));

    expect(root.querySelector("h1")).toHaveTextContent(
      "No se puede desbloquear esta sesión",
    );
    expect(
      root.querySelector(".listen-secure-session-error__clear"),
    ).toBeNull();
  });

  it("offers to sign out of the server whose record is damaged", async () => {
    const root = document.createElement("div");
    const wrapped = new Error("Native session migration failed");
    (wrapped as Error & { cause?: unknown }).cause =
      new SecureSessionCorruptError("server-1", new Error("corrupt"));

    await renderSecureSessionRecovery(root, wrapped);

    const clear = root.querySelector<HTMLButtonElement>(
      ".listen-secure-session-error__clear",
    );
    expect(clear).toHaveTextContent("Cerrar sesión en home.example");
    expect(root.querySelector("p")).toHaveTextContent("home.example");
  });
});
