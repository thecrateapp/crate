export interface Mapping {
  name: string;
  author: string;
  type: "MIDI" | "HID" | "USB bulk";
  file: string;
}

const plain = (text: string) => text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();

/** The mappings of a type whose name or file holds every word of the query. */
export function searchMappings(mappings: Mapping[], query: string, type: Mapping["type"] | "all"): Mapping[] {
  const words = plain(query).split(/\s+/).filter(Boolean);
  return mappings.filter((mapping) => {
    if (type !== "all" && mapping.type !== type) return false;
    const text = plain(`${mapping.name} ${mapping.file}`);
    return words.every((word) => text.includes(word));
  });
}
