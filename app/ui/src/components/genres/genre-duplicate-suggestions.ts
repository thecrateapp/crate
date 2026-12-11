import type { TaxonomyNode } from "./GenreTaxonomyTree";

export interface GenreDuplicateSuggestion {
  source: TaxonomyNode;
  target: TaxonomyNode;
  score: number;
  reason: string;
}

function normalize(value: string) {
  return value
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

function similarity(first: string, second: string) {
  const left = normalize(first);
  const right = normalize(second);
  if (!left || !right) return 0;
  const previous = Array.from(
    { length: right.length + 1 },
    (_, index) => index,
  );
  for (let row = 1; row <= left.length; row += 1) {
    let diagonal = previous[0] ?? 0;
    previous[0] = row;
    for (let column = 1; column <= right.length; column += 1) {
      const above = previous[column] ?? column;
      previous[column] = Math.min(
        (previous[column] ?? column) + 1,
        (previous[column - 1] ?? column - 1) + 1,
        diagonal + (left[row - 1] === right[column - 1] ? 0 : 1),
      );
      diagonal = above;
    }
  }
  const lengthRatio =
    Math.min(left.length, right.length) / Math.max(left.length, right.length);
  if (lengthRatio < 0.75) return 0;
  return (
    1 - (previous[right.length] ?? right.length) / Math.max(left.length, right.length)
  );
}

export function findGenreDuplicateSuggestions(nodes: TaxonomyNode[]) {
  const suggestions: GenreDuplicateSuggestion[] = [];
  const ordered = [...nodes].sort(
    (first, second) =>
      Number(second.origin === "core") - Number(first.origin === "core") ||
      first.slug.localeCompare(second.slug),
  );
  for (let firstIndex = 0; firstIndex < ordered.length; firstIndex += 1) {
    for (
      let secondIndex = firstIndex + 1;
      secondIndex < ordered.length;
      secondIndex += 1
    ) {
      const first = ordered[firstIndex];
      const second = ordered[secondIndex];
      if (!first || !second) continue;
      if (first.origin === "core" && second.origin === "core") continue;
      const firstTerms = [first.name, first.slug, ...first.alias_names].map(
        normalize,
      );
      const secondTerms = [second.name, second.slug, ...second.alias_names].map(
        normalize,
      );
      const sharedTerm = firstTerms.find(
        (term) => term && secondTerms.includes(term),
      );
      const score = sharedTerm
        ? 1
        : Math.max(
            ...[first.name, first.slug].flatMap((firstTerm) =>
              [second.name, second.slug].map((secondTerm) =>
                similarity(firstTerm, secondTerm),
              ),
            ),
          );
      if (score < 0.9) continue;
      suggestions.push({
        source: second.origin === "core" ? first : second,
        target: second.origin === "core" ? second : first,
        score,
        reason: sharedTerm
          ? "Matching name or alias"
          : "Very similar name or alias",
      });
    }
  }
  return suggestions
    .sort(
      (first, second) =>
        second.score - first.score ||
        first.source.name.localeCompare(second.source.name),
    )
    .slice(0, 12);
}
