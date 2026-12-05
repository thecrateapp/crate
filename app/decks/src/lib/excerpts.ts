// Code excerpts are cut from the pinned commit by anchors, never retyped, so that
// moving the pin either keeps them true or fails.

export interface Excerpt {
  path: string;
  start: number;
  end: number;
  text: string;
}

function lineOf(lines: string[], anchor: string, from = 0): number {
  const found = lines.flatMap((line, index) => (index >= from && line.includes(anchor) ? [index] : []));
  if (found.length === 0) throw new Error(`anchor not found: ${anchor}`);
  if (found.length > 1) throw new Error(`anchor found ${found.length} times: ${anchor}`);
  return found[0]!;
}

/** The lines from the one holding `from` up to, not including, the one holding `until`. */
export function cutExcerpt(source: string, from: string, until: string): Omit<Excerpt, "path"> {
  const lines = source.split("\n");
  const first = lineOf(lines, from);
  let last = lineOf(lines, until, first + 1) - 1;
  while (last > first && lines[last]!.trim() === "") last -= 1;
  const cut = lines.slice(first, last + 1);
  const indent = Math.min(...cut.filter((line) => line.trim()).map((line) => line.length - line.trimStart().length));
  return { start: first + 1, end: last + 1, text: cut.map((line) => line.slice(indent)).join("\n") };
}
