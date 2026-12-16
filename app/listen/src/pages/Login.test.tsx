import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Login } from "@/pages/Login";
import { ApiError, api } from "@/lib/api";
import { renderWithListenProviders } from "@/test/render-with-listen-providers";

vi.mock("@/lib/api", async () => {
  const { ApiError } = await vi.importActual<
    typeof import("../../../shared/web/api")
  >("../../../shared/web/api");
  return {
    ApiError,
    api: vi.fn(() => new Promise(() => {})),
    setAuthTokens: vi.fn(),
  };
});

vi.mock("@/components/auth/OAuthButtons", () => ({
  OAuthButtons: () => null,
}));

describe("Login", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("renders the auth form in the active locale", async () => {
    renderWithListenProviders(<Login />, {
      auth: { user: null, loading: false },
      locale: "es",
      route: "/login",
    });

    expect(
      await screen.findByText("Tu música, a tu manera"),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Correo electrónico")).toBeInTheDocument();
    expect(screen.getByLabelText("Contraseña")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Iniciar sesión" }),
    ).toBeInTheDocument();
    expect(screen.getByText("¿No tienes cuenta?")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Crea una" })).toBeInTheDocument();
  });
  it("uses canonical access fields with browser credential semantics", () => {
    renderWithListenProviders(<Login />, {
      auth: { user: null, loading: false },
      locale: "en",
    });
    expect(screen.getByLabelText("Email")).toHaveAttribute(
      "autocomplete",
      "email",
    );
    expect(screen.getByLabelText("Password")).toHaveAttribute(
      "autocomplete",
      "current-password",
    );
    expect(
      screen.getByLabelText("Password").closest("[data-slot=auth-frame]"),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).not.toHaveClass(
      "h-10",
      "md:text-base",
    );
  });

  it.each([
    [401, "Credenciales incorrectas"],
    [
      503,
      "El servidor no responde ahora mismo. Vuelve a intentarlo en un momento.",
    ],
  ])(
    "translates a %s instead of showing the API body",
    async (status, text) => {
      vi.mocked(api).mockImplementation((requestPath: string) =>
        requestPath === "/api/auth/login"
          ? Promise.reject(
              new ApiError(status, '{"detail":"Invalid email or password"}'),
            )
          : new Promise(() => {}),
      );
      renderWithListenProviders(<Login />, {
        auth: { user: null, loading: false },
        locale: "es",
        route: "/login",
      });
      const user = userEvent.setup();
      await user.type(
        await screen.findByLabelText("Correo electrónico"),
        "a@b.c",
      );
      await user.type(screen.getByLabelText("Contraseña"), "secret123");
      await user.click(screen.getByRole("button", { name: "Iniciar sesión" }));

      expect(await screen.findByText(text)).toBeInTheDocument();
      expect(screen.queryByText(/Invalid email/)).not.toBeInTheDocument();
    },
  );
});
