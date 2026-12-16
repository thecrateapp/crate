import { readdirSync, readFileSync } from "node:fs";
import { relative, resolve } from "node:path";

import { describe, expect, it } from "vitest";

const SOURCE_ROOT = resolve(process.cwd(), "src");

function productionSourceFiles(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = resolve(directory, entry.name);
    if (entry.isDirectory()) return productionSourceFiles(path);
    if (
      !entry.isFile() ||
      entry.name.includes(".test.") ||
      !/\.(?:ts|tsx)$/.test(entry.name)
    ) {
      return [];
    }
    return [path];
  });
}

const NOTIFY_CALL = /notify\.(?:error|info|warning)\(/g;

/** Every notify.error/info/warning(...) call, balanced on parentheses. */
function notifyCalls(source: string): string[] {
  const calls: string[] = [];
  for (const match of source.matchAll(NOTIFY_CALL)) {
    const index = match.index ?? 0;
    const open = index + match[0].length - 1;
    let depth = 0;
    let end = open;
    for (; end < source.length; end += 1) {
      if (source[end] === "(") depth += 1;
      if (source[end] === ")") {
        depth -= 1;
        if (depth === 0) break;
      }
    }
    calls.push(source.slice(index, end + 1));
  }
  return calls;
}

describe("error message policy", () => {
  it("never shows a raw error message in a toast", () => {
    const offenders = productionSourceFiles(SOURCE_ROOT).flatMap((path) =>
      notifyCalls(readFileSync(path, "utf8"))
        .filter((call) =>
          /\.message\b|\.error\b/.test(call.slice(call.indexOf("("))),
        )
        .map((call) => `${relative(SOURCE_ROOT, path)}: ${call}`),
    );

    expect(offenders).toEqual([]);
  });
});
