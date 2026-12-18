import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Register } from "@/pages/Register";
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

describe("Register", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("renders the registration form in the active locale", async () => {
    renderWithListenProviders(<Register />, {
      auth: { user: null, loading: false },
      locale: "es",
      route: "/register",
    });

    expect(
      await screen.findByRole("heading", { name: "Crear cuenta" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Tu música, a tu manera")).toBeInTheDocument();
    expect(screen.getByLabelText("Nombre")).toBeInTheDocument();
    expect(screen.getByLabelText("Correo electrónico")).toBeInTheDocument();
    expect(screen.getByLabelText("Contraseña")).toBeInTheDocument();
    expect(screen.getByPlaceholderText("Tu nombre")).toBeInTheDocument();
    expect(
      screen.getByPlaceholderText("Mínimo 8 caracteres"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Crear cuenta" }),
    ).toBeInTheDocument();
    expect(screen.getByText("¿Ya tienes cuenta?")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Iniciar sesión" }),
    ).toBeInTheDocument();
  });
  it("uses canonical access fields with browser credential semantics", () => {
    renderWithListenProviders(<Register />, {
      auth: { user: null, loading: false },
      locale: "en",
    });
    expect(screen.getByLabelText("Email")).toHaveAttribute(
      "autocomplete",
      "email",
    );
    expect(screen.getByLabelText("Password")).toHaveAttribute(
      "autocomplete",
      "new-password",
    );
    expect(
      screen.getByLabelText("Password").closest("[data-slot=auth-frame]"),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).not.toHaveClass(
      "h-10",
      "md:text-base",
    );
  });

  it("translates a taken email instead of showing the API body", async () => {
    vi.mocked(api).mockImplementation((requestPath: string) =>
      requestPath === "/api/auth/register"
        ? Promise.reject(
            new ApiError(409, '{"detail":"Email already registered"}'),
          )
        : new Promise(() => {}),
    );
    renderWithListenProviders(<Register />, {
      auth: { user: null, loading: false },
      locale: "es",
      route: "/register",
    });
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Nombre"), "Ana");
    await user.type(screen.getByLabelText("Correo electrónico"), "a@b.c");
    await user.type(screen.getByLabelText("Contraseña"), "secret123");
    await user.click(screen.getByRole("button", { name: "Crear cuenta" }));

    expect(
      await screen.findByText(
        "Ya existe una cuenta con este correo electrónico.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/already registered/)).not.toBeInTheDocument();
  });
});
