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

/** The argument list of every notify.error(...) call, balanced on parentheses. */
function notifyErrorArguments(source: string): string[] {
  const calls: string[] = [];
  let index = source.indexOf("notify.error(");
  while (index !== -1) {
    let depth = 0;
    let end = index + "notify.error".length;
    for (; end < source.length; end += 1) {
      if (source[end] === "(") depth += 1;
      if (source[end] === ")") {
        depth -= 1;
        if (depth === 0) break;
      }
    }
    calls.push(source.slice(index, end + 1));
    index = source.indexOf("notify.error(", end);
  }
  return calls;
}

describe("error message policy", () => {
  it("never shows a raw error message in an error toast", () => {
    const offenders = productionSourceFiles(SOURCE_ROOT).flatMap((path) =>
      notifyErrorArguments(readFileSync(path, "utf8"))
        .filter((call) =>
          /\.message\b|\.error\b/.test(call.slice("notify.error".length)),
        )
        .map((call) => `${relative(SOURCE_ROOT, path)}: ${call}`),
    );

    expect(offenders).toEqual([]);
  });
});
