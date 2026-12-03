import { useEffect, useState } from "react";
import { toast } from "sonner";
import { AdminSelect } from "@crate/ui/composites/AdminSelect";
import { FacetPill } from "@crate/ui/domain/genres/FacetPill";
import { GenrePill } from "@crate/ui/domain/genres/GenrePill";
import {
  AppModal,
  ModalBody,
  ModalFooter,
} from "@crate/ui/primitives/AppModal";
import { FormField } from "@crate/ui/primitives/FormField";
import { HairlineList, HairlineRow } from "@crate/ui/primitives/HairlineList";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { SearchInput } from "@crate/ui/primitives/SearchInput";
import { Button } from "@crate/ui/shadcn/button";
import { Input } from "@crate/ui/shadcn/input";
import { OpsRefreshNotice } from "@/components/admin/ops-surfaces";
import { useApi } from "@/hooks/use-api";
import { ApiError, api } from "@/lib/api";
import {
  facetKey,
  sourceKey,
  FACET_SOURCES,
  type Facet,
  type FacetSource,
  type SourcePage,
} from "./facet-types";

const fieldWidth = "w-full min-w-0 max-w-none";

function facetSlug(name: string) {
  const asciiName = [...name.normalize("NFKD").toLowerCase()]
    .filter((character) => (character.codePointAt(0) ?? 0) < 0x80)
    .join("");
  return asciiName.replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
}

interface EditorProps {
  target: FacetSource | "add";
  selected?: Facet;
  dimensions: string[];
  onClose: () => void;
  onSaved: (facet: string | null) => void;
}

export function FacetAssignmentsEditor(props: EditorProps) {
  const { target, onClose } = props;
  const [picked, setPicked] = useState<FacetSource | null>(null);
  const [query, setQuery] = useState("");
  const ref = target === "add" ? picked : target;
  const detail = useApi<SourcePage>(
    ref
      ? `${FACET_SOURCES}?kind=${ref.kind}&slug=${encodeURIComponent(ref.slug)}&limit=1`
      : null,
  );
  const search = useApi<SourcePage>(
    target === "add"
      ? `${FACET_SOURCES}?kind=hybrid&limit=30&q=${encodeURIComponent(query)}`
      : null,
  );
  const source = detail.data?.items.find(
    (item) => ref && sourceKey(item) === sourceKey(ref),
  );
  const options = search.data?.items ?? [];
  const [saving, setSaving] = useState(false);
  const [submitReady, setSubmitReady] = useState(false);

  return (
    <AppModal
      open
      onClose={onClose}
      size="md"
      title={
        target === "add" ? "Assign hybrid tag" : `Edit facets · ${target.name}`
      }
      description={
        target !== "add" && target.kind === "hybrid" && target.canonical_name
          ? `When an artist has this original tag, the profile receives ${target.canonical_name} and the assigned facet values.`
          : undefined
      }
      closeDisabled={saving}
      closeOnEscape={!saving}
      closeOnOverlay={!saving}
    >
      <ModalBody>
        <div className="grid gap-6 p-5">
          {target === "add" && (
            <FormField label="Source" kind="group">
              {(control) => (
                <div className="grid gap-2" role="group" {...control}>
                  <SearchInput
                    label="Search sources"
                    placeholder="Search hybrid tags…"
                    maxLength={128}
                    onDebouncedChange={setQuery}
                    disabled={saving}
                  />
                  <AdminSelect
                    ariaLabel="Assignment source"
                    value={picked ? sourceKey(picked) : ""}
                    onChange={(value) => {
                      if (picked && sourceKey(picked) === value) return;
                      setSubmitReady(false);
                      setPicked(
                        options.find((item) => sourceKey(item) === value) ??
                          null,
                      );
                    }}
                    options={(picked &&
                    !options.some(
                      (item) => sourceKey(item) === sourceKey(picked),
                    )
                      ? [picked, ...options]
                      : options
                    ).map((item) => ({
                      value: sourceKey(item),
                      label: `${item.name} · Hybrid tag`,
                    }))}
                    placeholder={
                      search.loading
                        ? "Loading sources…"
                        : "Choose a hybrid tag"
                    }
                    allowClear={false}
                    triggerClassName={fieldWidth}
                    disabled={saving || !options.length}
                  />
                  {search.error ? (
                    <OpsRefreshNotice
                      message="Could not load sources."
                      onRetry={search.refetch}
                    />
                  ) : null}
                  {!search.loading && !search.error && !options.length ? (
                    <p role="status">No sources match this search.</p>
                  ) : null}
                </div>
              )}
            </FormField>
          )}
          {ref && !source ? (
            detail.error ? (
              <OpsRefreshNotice
                message="Could not load assignments."
                onRetry={detail.refetch}
              />
            ) : (
              <p role="status">
                {detail.loading || !detail.data || detail.data.items.length
                  ? "Loading assignments…"
                  : "This source is no longer available."}
              </p>
            )
          ) : null}
          {source && (
            <>
              {source.kind === "hybrid" && source.canonical_name && (
                <section
                  aria-label="Canonical genre produced by this hybrid tag"
                  className="grid gap-2 border-t border-border-quiet pt-4"
                >
                  <MonoLabel as="h3" size="label">
                    Canonical genre
                  </MonoLabel>
                  <div>
                    <GenrePill
                      item={{
                        name: source.canonical_name,
                        slug: source.canonical_slug ?? source.canonical_name,
                      }}
                    />
                  </div>
                  <p className="m-0 text-sm text-text-muted">
                    This genre and the assigned facets apply to an artist only
                    while the original hybrid tag is present.
                  </p>
                </section>
              )}
              <FacetDraft
                key={sourceKey(source)}
                {...props}
                source={source}
                saving={saving}
                setSaving={setSaving}
                setSubmitReady={setSubmitReady}
              />
            </>
          )}
        </div>
      </ModalBody>
      <ModalFooter>
        <Button variant="ghost" disabled={saving} onClick={onClose}>
          Cancel
        </Button>
        <Button
          type="submit"
          form="genre-facet-editor"
          loading={saving}
          disabled={!source || !submitReady}
        >
          Save decomposition
        </Button>
      </ModalFooter>
    </AppModal>
  );
}

function FacetDraft({
  target,
  source,
  selected,
  dimensions,
  onSaved,
  saving,
  setSaving,
  setSubmitReady,
}: EditorProps & {
  source: FacetSource;
  saving: boolean;
  setSaving: (value: boolean) => void;
  setSubmitReady: (value: boolean) => void;
}) {
  const add = target === "add";
  const [draft, setDraft] = useState<Facet[]>(source.facets);
  const [dimension, setDimension] = useState(
    add ? (selected?.dimension ?? "") : "",
  );
  const [name, setName] = useState(add ? (selected?.name ?? "") : "");
  const [error, setError] = useState("");
  const value = { dimension, name: name.trim(), slug: facetSlug(name) };
  const duplicate = draft.some((item) => facetKey(item) === facetKey(value));
  const canAdd = Boolean(
    dimension && value.slug && !duplicate && draft.length < 32,
  );
  const changed =
    draft.map(facetKey).sort().join() !==
    source.facets.map(facetKey).sort().join();
  const canSave = add ? canAdd : changed;
  useEffect(() => setSubmitReady(canSave), [canSave, setSubmitReady]);

  async function save() {
    if (!canSave || saving) {
      if (!saving)
        setError(
          add
            ? "Choose a facet that is not already assigned."
            : "Make a change before saving.",
        );
      return;
    }
    setSaving(true);
    setError("");
    const facets = (add ? [...draft, value] : draft).map(
      ({ dimension, name }) => ({ dimension, name }),
    );
    const slug = encodeURIComponent(source.slug);
    try {
      await api(`/api/genres/taxonomy/raw-tags/${slug}/classification`, "PUT", {
        classification: "hybrid",
        facets,
        expected_revision: source.revision,
      });
      toast.success("Facet assignments saved");
      onSaved(add ? facetKey(value) : selected ? facetKey(selected) : null);
    } catch (failure) {
      setError(
        failure instanceof ApiError && failure.status === 409
          ? "Assignments changed since you opened this editor. Reopen it to get the latest values."
          : "Could not save facet assignments. Try again.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <form
      id="genre-facet-editor"
      className="grid gap-6"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      {!add && (
        <section aria-label="Assigned facets" className="grid gap-2">
          <MonoLabel as="h3" size="label">
            Assigned facets
          </MonoLabel>
          {draft.length ? (
            <HairlineList as="ul">
              {draft.map((item) => (
                <HairlineRow
                  key={facetKey(item)}
                  className="items-center"
                  trailing={
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      aria-label={`Remove ${item.dimension}: ${item.name.toLowerCase()}`}
                      disabled={
                        saving ||
                        (source.kind === "hybrid" && draft.length === 1)
                      }
                      onClick={() =>
                        setDraft((current) =>
                          current.filter(
                            (value) => facetKey(value) !== facetKey(item),
                          ),
                        )
                      }
                    >
                      Remove
                    </Button>
                  }
                >
                  <FacetPill item={item} />
                </HairlineRow>
              ))}
            </HairlineList>
          ) : (
            <p className="m-0 text-sm text-text-muted">No facets assigned.</p>
          )}
          {source.kind === "hybrid" && (
            <p className="m-0 text-sm text-text-muted">
              A hybrid tag must retain at least one facet.
            </p>
          )}
        </section>
      )}
      <div className="grid gap-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <FormField label="Dimension" className="min-w-0">
            {(control) => (
              <AdminSelect
                {...control}
                value={dimension}
                onChange={setDimension}
                options={dimensions.map((item) => ({
                  value: item,
                  label: item.charAt(0).toUpperCase() + item.slice(1),
                }))}
                placeholder="Choose a dimension"
                allowClear={false}
                triggerClassName={fieldWidth}
                disabled={saving}
              />
            )}
          </FormField>
          <FormField
            label="Facet value"
            className="min-w-0"
            error={
              duplicate && value.slug
                ? "Already assigned to this source."
                : undefined
            }
          >
            <Input
              placeholder="e.g. 1980s"
              maxLength={64}
              value={name}
              disabled={saving}
              onChange={(event) => setName(event.target.value)}
            />
          </FormField>
        </div>
        {!add && (
          <Button
            type="button"
            className="justify-self-start"
            variant="outline"
            disabled={!canAdd || saving}
            onClick={() => {
              setDraft((current) => [...current, value]);
              setName("");
            }}
          >
            Add value
          </Button>
        )}
      </div>
      {error && (
        <p role="alert" className="m-0 text-sm text-state-warning-text">
          {error}
        </p>
      )}
    </form>
  );
}
