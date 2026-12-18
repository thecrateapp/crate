import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { I18nProvider } from "@/i18n";
import { ServerSetup } from "@/pages/ServerSetup";

vi.mock("react-router", async () => {
  const actual =
    await vi.importActual<typeof import("react-router")>("react-router");
  return {
    ...actual,
    useNavigate: () => vi.fn(),
  };
});

describe("ServerSetup", () => {
  it("renders the first-run server setup in the active locale", () => {
    render(
      <I18nProvider initialLocale="es">
        <ServerSetup />
      </I18nProvider>,
    );

    expect(
      screen.getByRole("heading", { name: "Conectar a un servidor Crate" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Introduce la URL de API de tu instancia de Crate. Puedes añadir más servidores después desde Ajustes.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("URL del servidor")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Continuar/i })).toBeVisible();
    expect(screen.getByLabelText("URL del servidor")).not.toHaveClass(
      "h-14",
      "md:text-base",
    );
    expect(
      screen
        .getByLabelText("URL del servidor")
        .closest("[data-slot=auth-frame]"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Desarrollo local" }),
    ).toBeVisible();
    expect(
      screen.getByRole("link", { name: "Configura uno en unos 5 minutos" }),
    ).toBeVisible();
  });

  describe("probe failures", () => {
    afterEach(() => {
      vi.restoreAllMocks();
    });

    it.each([
      [
        "a network failure",
        new TypeError("Load failed"),
        "No se pudo conectar. Revisa la URL e inténtalo de nuevo.",
      ],
      [
        "any other failure",
        new TypeError("The string did not match the expected pattern."),
        "No se pudo acceder a ese host",
      ],
    ])("shows translated copy for %s", async (_label, error, text) => {
      vi.spyOn(globalThis, "fetch").mockRejectedValue(error);
      render(
        <I18nProvider initialLocale="es">
          <ServerSetup />
        </I18nProvider>,
      );
      const user = userEvent.setup();
      await user.type(
        screen.getByLabelText("URL del servidor"),
        "https://crate.example.test",
      );
      await user.click(screen.getByRole("button", { name: /Continuar/i }));

      expect(await screen.findByText(text)).toBeInTheDocument();
      expect(screen.queryByText(error.message)).not.toBeInTheDocument();
    });
  });
});
