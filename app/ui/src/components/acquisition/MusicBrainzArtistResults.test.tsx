import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { beforeEach, expect, it, vi } from "vitest";

const { mockApi } = vi.hoisted(() => ({ mockApi: vi.fn() }));
vi.mock("@/lib/api", () => ({ api: mockApi }));

import { MusicBrainzArtistResults } from "./MusicBrainzArtistResults";

const ITEMS = [
  {
    mbid: "11111111-1111-4111-8111-111111111111",
    name: "Nirvana",
    disambiguation: "90s US grunge band",
    country: "US",
    begin: "1987",
    end: "1994",
    score: 100,
  },
  {
    mbid: "22222222-2222-4222-8222-222222222222",
    name: "Nirvana",
    disambiguation: "60s UK band",
    country: "GB",
    begin: "1965",
    end: "",
    score: 90,
  },
];

const SECOND_MBID = "22222222-2222-4222-8222-222222222222";

function Where() {
  const location = useLocation();
  return <div data-testid="where">{location.pathname + location.search}</div>;
}

function renderResults(query = "Nirvana") {
  return render(
    <MemoryRouter>
      <Routes>
        <Route path="/" element={<MusicBrainzArtistResults query={query} />} />
        <Route path="*" element={<Where />} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  mockApi.mockReset();
});

it("lists MusicBrainz candidates with disambiguation and years", async () => {
  mockApi.mockResolvedValue({ items: ITEMS });
  renderResults();
  expect(await screen.findByText(/90s US grunge band/)).toBeVisible();
  expect(screen.getByText(/1987\u20131994/)).toBeVisible();
  expect(screen.getByText(/60s UK band/)).toBeVisible();
  expect(mockApi).toHaveBeenCalledWith(
    "/api/acquisition/musicbrainz/artists?q=Nirvana",
    "GET",
    undefined,
    expect.objectContaining({ signal: expect.any(AbortSignal) }),
  );
  expect(
    screen.getAllByRole("button", {
      name: /Download full artist \(Soulseek\)/,
    }),
  ).toHaveLength(2);
});

it("opens the discography of the chosen artist", async () => {
  mockApi.mockResolvedValue({ items: ITEMS });
  const user = userEvent.setup();
  renderResults();
  await screen.findByText(/60s UK band/);
  await user.click(
    screen.getAllByRole("button", {
      name: /Download full artist \(Soulseek\)/,
    })[1]!,
  );
  expect(screen.getByTestId("where")).toHaveTextContent(
    `/download/discography/new?mbid=${SECOND_MBID}&artist=Nirvana`,
  );
});

it("names the batch after the chosen candidate, not the typed query", async () => {
  mockApi.mockResolvedValue({
    items: [
      {
        mbid: "33333333-3333-4333-8333-333333333333",
        name: "David Bowie",
        disambiguation: "",
        country: "GB",
        begin: "1947",
        end: "2016",
        score: 100,
      },
    ],
  });
  const user = userEvent.setup();
  renderResults("bowie");
  await screen.findByText("David Bowie");
  await user.click(
    screen.getByRole("button", { name: /Download full artist \(Soulseek\)/ }),
  );
  expect(screen.getByTestId("where")).toHaveTextContent(
    "/download/discography/new?mbid=33333333-3333-4333-8333-333333333333&artist=David%20Bowie",
  );
});

it("shows the outage message when MusicBrainz is unavailable", async () => {
  mockApi.mockRejectedValueOnce(
    Object.assign(new Error('{"detail":"down"}'), { status: 503 }),
  );
  mockApi.mockResolvedValueOnce({ items: ITEMS });
  const user = userEvent.setup();
  renderResults();
  expect(
    await screen.findByText(
      "MusicBrainz is not responding. Try again in a minute.",
    ),
  ).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText(/90s US grunge band/)).toBeVisible();
});
