import { useState } from "react";
import { toast } from "sonner";
import { FacetPill } from "@crate/ui/domain/genres/FacetPill";
import {
  AppModal,
  ModalBody,
  ModalFooter,
} from "@crate/ui/primitives/AppModal";
import { FilterChip } from "@crate/ui/primitives/FilterChip";
import { HairlineList, HairlineRow } from "@crate/ui/primitives/HairlineList";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Button } from "@crate/ui/shadcn/button";
import { OpsRefreshNotice } from "@/components/admin/ops-surfaces";
import { useApi } from "@/hooks/use-api";
import { ApiError, api } from "@/lib/api";
import {
  FACET_DUPLICATES,
  type DuplicatePage,
  type DuplicatePair,
} from "./facet-types";

export function FacetDuplicateReviewDialog({
  onClose,
  onMerged,
}: {
  onClose: () => void;
  onMerged: (dimension: string, slug: string) => void;
}) {
  const [selected, setSelected] = useState<DuplicatePair | null>(null);
  const [keepSlug, setKeepSlug] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const suggestions = useApi<DuplicatePage>(FACET_DUPLICATES);
  const items = suggestions.data?.items ?? [];
  const keepValue = selected
    ? keepSlug === selected.left.slug
      ? selected.left
      : selected.right
    : null;
  const mergeValue = selected
    ? keepSlug === selected.left.slug
      ? selected.right
      : selected.left
    : null;

  function choose(pair: DuplicatePair) {
    setSelected(pair);
    setKeepSlug(pair.right.slug);
    setError("");
  }

  async function merge() {
    if (!selected || !keepValue || !mergeValue || saving) return;
    setSaving(true);
    setError("");
    try {
      await api("/api/genres/taxonomy/facets/merge", "POST", {
        dimension: selected.dimension,
        source_slug: mergeValue.slug,
        target_slug: keepValue.slug,
      });
      toast.success(`${mergeValue.name} now points to ${keepValue.name}`);
      onMerged(selected.dimension, keepValue.slug);
    } catch (failure) {
      setError(
        failure instanceof ApiError && failure.status === 409
          ? failure.message || "These values can no longer be merged."
          : "Could not normalize these facet values. Try again.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <AppModal
      open
      onClose={onClose}
      size="lg"
      title="Review similar facet values"
      description="Suggestions are based on spelling similarity. Choose the canonical value for each merge."
      closeDisabled={saving}
      closeOnEscape={!saving}
      closeOnOverlay={!saving}
    >
      <ModalBody>
        <div className="grid gap-5 p-5">
          {suggestions.error ? (
            <OpsRefreshNotice
              message="Could not load suggestions."
              onRetry={suggestions.refetch}
            />
          ) : suggestions.loading ? (
            <p role="status" className="m-0 py-5 text-sm text-text-muted">
              Finding similar values…
            </p>
          ) : items.length ? (
            <HairlineList as="ul" label="Similar facet values">
              {items.map((pair) => {
                const key = `${pair.dimension}:${pair.left.slug}:${pair.right.slug}`;
                const active = selected === pair;
                return (
                  <HairlineRow
                    key={key}
                    asChild
                    active={active}
                    trailing={
                      <InfoBadge>
                        {Math.round(pair.similarity * 100)}% match
                      </InfoBadge>
                    }
                  >
                    <button
                      type="button"
                      aria-pressed={active}
                      aria-label={`Review ${pair.left.name} and ${pair.right.name}`}
                      onClick={() => choose(pair)}
                    >
                      <span className="flex min-w-0 flex-wrap items-center gap-2">
                        <FacetPill item={pair.left} />
                        <span className="text-text-muted">and</span>
                        <FacetPill item={pair.right} />
                      </span>
                    </button>
                  </HairlineRow>
                );
              })}
            </HairlineList>
          ) : (
            <p role="status" className="m-0 py-5 text-sm text-text-muted">
              No similar facet values need review.
            </p>
          )}

          {selected && keepValue && mergeValue && (
            <section className="grid gap-3 border-t border-border-quiet pt-4">
              <MonoLabel as="h3" tone="accent" size="eyebrow">
                Merge decision
              </MonoLabel>
              <div className="flex flex-wrap items-center gap-2">
                <FacetPill item={mergeValue} />
                <span className="text-sm text-text-muted">
                  will become an alias of
                </span>
                <FacetPill item={keepValue} />
              </div>
              <div
                role="group"
                aria-label="Canonical facet value to keep"
                className="flex flex-wrap gap-2"
              >
                {[selected.left, selected.right].map((facet) => (
                  <FilterChip
                    key={facet.slug}
                    active={keepSlug === facet.slug}
                    disabled={saving}
                    onClick={() => setKeepSlug(facet.slug)}
                  >
                    {facet.name}
                  </FilterChip>
                ))}
              </div>
              <p className="m-0 text-sm text-text-muted">
                Artist assignments and hybrid tag mappings move to the kept
                value. Existing playlist rules using the old spelling will keep
                working.
              </p>
              {error ? (
                <p role="alert" className="m-0 text-sm text-state-warning-text">
                  {error}
                </p>
              ) : null}
            </section>
          )}
        </div>
      </ModalBody>
      <ModalFooter>
        <Button variant="ghost" disabled={saving} onClick={onClose}>
          Close
        </Button>
        {selected && keepValue && mergeValue ? (
          <Button loading={saving} onClick={() => void merge()}>
            Merge into {keepValue.name}
          </Button>
        ) : null}
      </ModalFooter>
    </AppModal>
  );
}
