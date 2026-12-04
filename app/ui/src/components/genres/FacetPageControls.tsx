import { Button } from "@crate/ui/shadcn/button";

export const FACET_PAGE_SIZE = 30;

export function FacetPageControls({
  offset,
  next,
  onChange,
}: {
  offset: number;
  next: number | null;
  onChange: (offset: number) => void;
}) {
  if (!offset && next == null) return null;
  return (
    <div className="mt-3 flex flex-wrap gap-2">
      <Button
        variant="outline"
        size="sm"
        disabled={!offset}
        onClick={() => onChange(Math.max(0, offset - FACET_PAGE_SIZE))}
      >
        Previous
      </Button>
      <Button
        variant="outline"
        size="sm"
        disabled={next == null}
        onClick={() => next != null && onChange(next)}
      >
        Next
      </Button>
    </div>
  );
}
