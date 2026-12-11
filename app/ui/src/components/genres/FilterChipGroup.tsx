import { FilterChip } from "@crate/ui/primitives/FilterChip";

export type ChipOption<T extends string> = { value: T; label: string };

/**
 * A short categorical filter as shared filter chips, one pressed at a time.
 * The admin policy keeps selects for long or dynamic lists and for form fields.
 */
export function FilterChipGroup<T extends string>({
  label,
  value,
  options,
  onChange,
  className,
}: {
  label: string;
  value: T;
  options: readonly ChipOption<T>[];
  onChange: (value: T) => void;
  className?: string;
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className={`flex flex-wrap gap-2 ${className ?? ""}`.trim()}
    >
      {options.map((option) => (
        <FilterChip
          key={option.value}
          active={option.value === value}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </FilterChip>
      ))}
    </div>
  );
}
