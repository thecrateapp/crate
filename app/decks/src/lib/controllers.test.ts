import { describe, expect, it } from "vitest";
import data from "../data/controllers.json";
import { FEATURES } from "../data/features";
import { searchMappings, type Mapping } from "./controllers";

const mappings: Mapping[] = [
  { name: "Akai MPD24", author: "a", type: "MIDI", file: "Akai MPD24.midi.xml" },
  { name: "Pioneer DDJ-400", author: "b", type: "MIDI", file: "Pioneer-DDJ-400.midi.xml" },
  { name: "Kontrol Z2", author: "c", type: "HID", file: "Traktor Kontrol Z2.hid.xml" },
  { name: "Évolution", author: "d", type: "MIDI", file: "Evolution.midi.xml" },
];
const names = (query: string, type: Mapping["type"] | "all" = "all") =>
  searchMappings(mappings, query, type).map((m) => m.name);

describe("searchMappings", () => {
  it("matches whatever the case or the accents", () => {
    expect(names("AKAI")).toEqual(["Akai MPD24"]);
    expect(names("evolution")).toEqual(["Évolution"]);
  });

  it("asks for every word, in the name or the file", () => {
    expect(names("pioneer 400")).toEqual(["Pioneer DDJ-400"]);
    expect(names("traktor z2")).toEqual(["Kontrol Z2"]);
    expect(names("pioneer z2")).toEqual([]);
  });

  it("filters by type, and lists everything for an empty query", () => {
    expect(names("", "HID")).toEqual(["Kontrol Z2"]);
    expect(names("  ")).toHaveLength(4);
  });
});

describe("controllers.json", () => {
  it("holds the released mappings, as many as the features page says", () => {
    expect(data.tag).toBe("decks-v1.0.0-beta");
    expect(data.mappings).toHaveLength(164);
    expect(data.mappings.every((m) => m.name && m.file)).toBe(true);
    const claim = FEATURES.find((f) => f.slug === "everything-else")!.blocks[0]!.text;
    expect(claim).toContain(`${data.mappings.length} controller mappings`);
  });
});
