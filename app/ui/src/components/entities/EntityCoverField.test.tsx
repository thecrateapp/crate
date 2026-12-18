import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { EntityCoverField } from "./EntityCoverField";
import { api } from "@/lib/api";

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  api: vi.fn(),
}));
vi.mock("@/components/ImageCropUpload", () => ({
  ImageCropUpload: ({
    endpoint,
    aspect,
    label,
    onUploaded,
    onRemove,
    removeLabel,
  }: {
    endpoint: string;
    aspect: number;
    label?: string;
    onUploaded?: () => void;
    onRemove?: () => Promise<void>;
    removeLabel?: string;
  }) => (
    <>
      <button
        type="button"
        data-endpoint={endpoint}
        data-aspect={aspect}
        onClick={() => onUploaded?.()}
      >
        {label}
      </button>
      {onRemove ? (
        <button
          type="button"
          onClick={() => void onRemove().catch(() => undefined)}
        >
          {removeLabel}
        </button>
      ) : null}
    </>
  ),
}));

const bare = { slug: "canterbury-scene", name: "Canterbury Scene" };
const covered = {
  ...bare,
  cover_url: "/api/scenes/canterbury-scene/cover?size=640&format=webp",
};

beforeEach(() => vi.clearAllMocks());

describe("EntityCoverField", () => {
  it("shows a placeholder when there is no cover", () => {
    render(<EntityCoverField kind="scene" entity={bare} onChanged={vi.fn()} />);
    expect(screen.getByText("No cover image")).toBeInTheDocument();
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove cover" })).toBeNull();
  });

  it("renders the cover and a remove action", () => {
    render(
      <EntityCoverField kind="scene" entity={covered} onChanged={vi.fn()} />,
    );
    const image = screen.getByRole("img", { name: "Canterbury Scene cover" });
    expect(image.getAttribute("src")).toContain(covered.cover_url);
    expect(
      screen.getByRole("button", { name: "Remove cover" }),
    ).toBeInTheDocument();
  });

  it("uploads to the entity cover route with a 2:1 crop", () => {
    render(
      <EntityCoverField
        kind="label"
        entity={{ slug: "kent-records", name: "Kent Records" }}
        onChanged={vi.fn()}
      />,
    );
    const upload = screen.getByRole("button", { name: "Upload cover" });
    expect(upload).toHaveAttribute(
      "data-endpoint",
      "/api/labels/kent-records/cover",
    );
    expect(upload).toHaveAttribute("data-aspect", "2");
  });

  it("offers to replace an existing cover instead of uploading", () => {
    render(
      <EntityCoverField kind="scene" entity={covered} onChanged={vi.fn()} />,
    );
    expect(
      screen.getByRole("button", { name: "Replace cover" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upload cover" })).toBeNull();
  });

  it("reloads the entity after an upload", async () => {
    const refreshed = { ...covered, source: "manual" };
    vi.mocked(api).mockResolvedValue(refreshed);
    const onChanged = vi.fn();
    render(
      <EntityCoverField kind="scene" entity={bare} onChanged={onChanged} />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Upload cover" }));

    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(refreshed));
    expect(api).toHaveBeenCalledWith("/api/scenes/canterbury-scene");
  });

  it("shows the failure when reloading after an upload fails", async () => {
    vi.mocked(api).mockRejectedValue(new Error("Could not reload"));
    render(<EntityCoverField kind="scene" entity={bare} onChanged={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Upload cover" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Could not reload",
    );
  });

  it("removes the cover through the API and reports the result", async () => {
    const cleared = { ...bare, cover_url: null };
    vi.mocked(api).mockResolvedValue(cleared);
    const onChanged = vi.fn();
    render(
      <EntityCoverField kind="scene" entity={covered} onChanged={onChanged} />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Remove cover" }));

    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(cleared));
    expect(api).toHaveBeenCalledWith(
      "/api/scenes/canterbury-scene/cover",
      "DELETE",
    );
  });

  it("falls back to the placeholder when the image fails to load", () => {
    render(
      <EntityCoverField kind="scene" entity={covered} onChanged={vi.fn()} />,
    );
    fireEvent.error(
      screen.getByRole("img", { name: "Canterbury Scene cover" }),
    );
    expect(screen.getByText("No cover image")).toBeInTheDocument();
  });

  it("is view-only for read-only users", () => {
    render(
      <EntityCoverField
        kind="scene"
        entity={covered}
        readOnly
        onChanged={vi.fn()}
      />,
    );
    expect(
      screen.getByRole("img", { name: "Canterbury Scene cover" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Replace cover" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove cover" })).toBeNull();
  });
});
