export const ARTIST_FACET_RULE_FIELDS = [
  { value: "facet_origin", label: "Origin", type: "text" },
  { value: "facet_scene", label: "Scene", type: "text" },
  { value: "facet_label", label: "Label", type: "text" },
  { value: "facet_era", label: "Era", type: "text" },
] as const;

export type ArtistFacetDimension = "origin" | "scene" | "label" | "era";

export interface ArtistFacetValue {
  dimension: ArtistFacetDimension;
  slug: string;
  name: string;
  artist_count?: number;
}

export interface RuleSelectOption {
  value: string;
  label: string;
}

export const FACET_RULE_DIMENSIONS: Record<string, ArtistFacetDimension> = {
  facet_origin: "origin",
  facet_scene: "scene",
  facet_label: "label",
  facet_era: "era",
};

export function artistFacetRuleOptions(
  field: string,
  values: ArtistFacetValue[] | null | undefined,
): RuleSelectOption[] {
  const dimension = FACET_RULE_DIMENSIONS[field];
  if (!dimension || !values) return [];
  return values
    .filter((facet) => facet.dimension === dimension)
    .map((facet) => ({ value: facet.slug, label: facet.name }));
}

export function artistFacetRuleValue(
  value: unknown,
  options: RuleSelectOption[],
): string {
  const text = String(value ?? "");
  const match = options.find(
    (option) =>
      option.value.toLocaleLowerCase() === text.toLocaleLowerCase() ||
      option.label.toLocaleLowerCase() === text.toLocaleLowerCase(),
  );
  return match?.value ?? text;
}
