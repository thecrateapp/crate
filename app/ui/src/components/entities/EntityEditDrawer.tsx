import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import { AdminSelect } from "@crate/ui/composites/AdminSelect";
import { ConfirmDialog } from "@crate/ui/composites/ConfirmDialog";
import { FormField } from "@crate/ui/primitives/FormField";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { Button } from "@crate/ui/shadcn/button";
import { Input } from "@crate/ui/shadcn/input";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@crate/ui/shadcn/sheet";
import { useApi } from "@/hooks/use-api";
import { SEARCH_DELAY_MS, useDebouncedValue } from "@/hooks/use-debounced-value";
import { artistPagePath } from "@/lib/library-routes";
import {
  SCENE_KIND_OPTIONS, addAlias, createEntity, deleteEntity, entityAdminPath, entityListUrl,
  removeAlias, saveEntity, setAnchors, setRawTagLinks,
  type EntityKind, type EntityPage, type EntityRef, type EntityRefinementApprovalResult, type MusicEntity, type SceneKind,
} from "@/lib/entities-api";
import { EntityCoverField } from "./EntityCoverField";
import { EntityDescriptionEditor } from "./EntityDescriptionEditor";
import { EntityRefinementAction } from "./EntityRefinementAction";

type Props = {
  kind: EntityKind;
  entity?: MusicEntity;
  readOnly?: boolean;
  onClose: () => void;
  onSaved: (entity: MusicEntity) => void;
  onDeleted?: () => void;
  onMerge?: () => void;
};

export function EntityEditDrawer({ kind, entity, readOnly = false, onClose, onSaved, onDeleted, onMerge }: Props) {
  const [name, setName] = useState(entity?.name ?? "");
  const [sceneKind, setSceneKind] = useState<SceneKind>(entity?.kind ?? "collective");
  const [place, setPlace] = useState(entity?.place ?? "");
  const [country, setCountry] = useState(entity?.country ?? "");
  const [genre, setGenre] = useState(entity?.genre_slug ?? "");
  const [broader, setBroader] = useState(entity?.broader?.slug ?? "");
  const [firstYear, setFirstYear] = useState(String(entity?.first_year ?? ""));
  const [lastYear, setLastYear] = useState(String(entity?.last_year ?? ""));
  const [active, setActive] = useState(entity?.last_year == null);
  const [mbid, setMbid] = useState(entity?.musicbrainz_mbid ?? "");
  const [discogs, setDiscogs] = useState(entity?.discogs_ids?.join(", ") ?? "");
  const [reviewed, setReviewed] = useState(entity?.reviewed ?? false);
  const [alias, setAlias] = useState("");
  const [anchor, setAnchor] = useState("");
  const [tagSearch, setTagSearch] = useState("");
  const [rawTag, setRawTag] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const opposite = useApi<EntityPage>(
    kind === "scene" && entity && !readOnly ? entityListUrl("label", { limit: 200 }) : null,
  );
  const parents = useApi<EntityPage>(
    kind === "scene" && !readOnly ? entityListUrl("scene", { limit: 200 }) : null,
  );
  const tagTerm = useDebouncedValue(tagSearch, SEARCH_DELAY_MS);
  const tags = useApi<{ items: EntityRef[] }>(entity && !readOnly
    ? `/api/genres/taxonomy/raw-tags?${new URLSearchParams({ status: "hybrid", q: tagTerm, limit: "50" })}`
    : null);
  const rawTags = entity?.raw_tags ?? [];
  const anchors = entity?.anchors ?? [];
  const parentOptions = (parents.data?.items ?? [])
    .filter((item) => item.slug !== entity?.slug)
    .map((item) => ({ value: item.slug, label: item.name }));
  if (entity?.broader && !parentOptions.some((item) => item.value === entity.broader?.slug)) {
    parentOptions.push({ value: entity.broader.slug, label: entity.broader.name });
  }

  // The form keeps its own copy of each attribute: reload only the fields a
  // refinement applied, so Save cannot write the old values back and other
  // unsaved edits survive.
  function refined(next: MusicEntity, applied: EntityRefinementApprovalResult) {
    for (const field of applied.metadata_applied) {
      if (field === "country") setCountry(next.country ?? "");
      else if (field === "kind") setSceneKind(next.kind ?? "collective");
      else if (field === "place") setPlace(next.place ?? "");
      else if (field === "genre_slug") setGenre(next.genre_slug ?? "");
      else if (field === "broader") setBroader(next.broader?.slug ?? "");
      else if (field === "first_year") setFirstYear(String(next.first_year ?? ""));
      else if (field === "last_year") {
        setLastYear(String(next.last_year ?? ""));
        setActive(next.last_year == null);
      }
    }
    onSaved(next);
  }

  async function mutate(operation: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await operation();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not save this change.");
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const attributes = {
      name: name.trim(), country: country.trim() || null, reviewed,
      ...(kind === "scene" ? {
        kind: sceneKind, place: place.trim() || null, genre_slug: genre.trim() || null,
        broader: broader || null, first_year: firstYear ? Number(firstYear) : null,
        last_year: active || !lastYear ? null : Number(lastYear),
      } : {
        musicbrainz_mbid: mbid.trim() || null,
        discogs_ids: discogs.split(",").map((value) => value.trim()).filter(Boolean),
      }),
    };
    void mutate(async () => {
      onSaved(entity ? await saveEntity(kind, entity.slug, attributes) : await createEntity(kind, attributes));
    });
  }

  return (
    <Sheet open onOpenChange={(open) => { if (!open) onClose(); }}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
        <SheetHeader>
          <SheetTitle>{entity?.name ?? `New ${kind}`}</SheetTitle>
          <SheetDescription>
            {entity ? `${entity.artist_count} artists` : `Add a ${kind} to the local catalogue.`}
          </SheetDescription>
        </SheetHeader>
        <div className="space-y-6 px-4 pb-6">
          {error && <p role="alert" className="text-sm text-state-warning-text">{error}</p>}
          <form onSubmit={submit} className="space-y-4">
            <fieldset disabled={readOnly || busy} className="space-y-4">
              <FormField label="Name" required><Input value={name} onChange={(e) => setName(e.currentTarget.value)} required /></FormField>
              <FormField label="Country"><Input value={country} onChange={(e) => setCountry(e.currentTarget.value)} /></FormField>
              {kind === "scene" ? <>
                <FormField label="Kind">
                  {(control) => <AdminSelect {...control} value={sceneKind} placeholder="Scene kind" allowClear={false}
                    options={SCENE_KIND_OPTIONS} onChange={(value) => setSceneKind(value as SceneKind)} />}
                </FormField>
                <FormField label="Place"><Input value={place} onChange={(e) => setPlace(e.currentTarget.value)} /></FormField>
                <FormField label="Genre slug"><Input value={genre} onChange={(e) => setGenre(e.currentTarget.value)} /></FormField>
                <FormField label="Broader scene">
                  {(control) => <AdminSelect {...control} value={broader} placeholder="No broader scene" searchable
                    disabled={readOnly || busy} options={parentOptions} onChange={setBroader} />}
                </FormField>
                <div className="grid gap-3 sm:grid-cols-2">
                  <FormField label="First year"><Input type="number" min={1} max={9999} value={firstYear} onChange={(e) => setFirstYear(e.currentTarget.value)} /></FormField>
                  <FormField label="Last year"><Input type="number" min={1} max={9999} value={lastYear}
                    disabled={active} onChange={(e) => setLastYear(e.currentTarget.value)} /></FormField>
                </div>
                <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={active} onChange={(e) => setActive(e.currentTarget.checked)} />Still active</label>
              </> : <>
                <FormField label="MusicBrainz MBID"><Input value={mbid} onChange={(e) => setMbid(e.currentTarget.value)} /></FormField>
                <FormField label="Discogs IDs" hint="Separate multiple IDs with commas.">
                  <Input value={discogs} onChange={(e) => setDiscogs(e.currentTarget.value)} />
                </FormField>
              </>}
              <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={reviewed} onChange={(e) => setReviewed(e.currentTarget.checked)} />Reviewed</label>
            </fieldset>
            {!readOnly && <Button type="submit" disabled={busy || !name.trim()}>{busy ? "Saving…" : `Save ${kind}`}</Button>}
          </form>

          {entity && <>
            <EntityCoverField kind={kind} entity={entity} readOnly={readOnly} onChanged={onSaved} />
            <section className="space-y-3 border-t border-border pt-4">
              <h3 className="font-display font-semibold">Aliases</h3>
              <div className="flex flex-wrap gap-2">
                {(entity.aliases ?? []).map((value) => <InfoBadge key={value}>{value}
                  {!readOnly && <Button type="button" size="sm" variant="ghost" disabled={busy} aria-label={`Remove alias ${value}`}
                    onClick={() => void mutate(async () => onSaved(await removeAlias(kind, entity.slug, value)))}>Remove</Button>}
                </InfoBadge>)}
                {!entity.aliases?.length && <p className="text-sm text-text-secondary">No aliases</p>}
              </div>
              {!readOnly && <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
                event.preventDefault();
                if (alias.trim()) void mutate(async () => {
                  onSaved(await addAlias(kind, entity.slug, alias.trim()));
                  setAlias("");
                });
              }}>
                <FormField className="min-w-40 flex-1" label="New alias"><Input value={alias} onChange={(e) => setAlias(e.currentTarget.value)} /></FormField>
                <Button type="submit" variant="outline" disabled={!alias.trim() || busy}>Add alias</Button>
              </form>}
            </section>

            {(kind === "scene" || Boolean(entity.anchored_scenes?.length)) && <section className="space-y-3 border-t border-border pt-4">
              <h3 className="font-display font-semibold">{kind === "scene" ? "Anchor labels" : "Anchored scenes"}</h3>
              <div className="flex flex-wrap gap-2">
                {(kind === "scene" ? anchors : entity.anchored_scenes ?? []).map((item) => <InfoBadge key={item.slug}>
                  <Link to={entityAdminPath(kind === "scene" ? "label" : "scene", item.slug)}>{item.name}</Link>
                  {kind === "scene" && !readOnly && <Button type="button" size="sm" variant="ghost" disabled={busy} aria-label={`Remove anchor ${item.name}`}
                    onClick={() => void mutate(async () => onSaved(await setAnchors(entity.slug, anchors.filter((row) => row.slug !== item.slug).map((row) => row.slug))))}>Remove</Button>}
                </InfoBadge>)}
              </div>
              {kind === "scene" && !readOnly && <div className="flex flex-wrap gap-2">
                <AdminSelect value={anchor} placeholder="Choose a label" ariaLabel="Anchor label" searchable
                  options={(opposite.data?.items ?? []).filter((item) => !anchors.some((row) => row.slug === item.slug)).map((item) => ({ value: item.slug, label: item.name }))}
                  onChange={setAnchor} />
                <Button type="button" variant="outline" disabled={!anchor || busy} onClick={() => void mutate(async () => {
                  onSaved(await setAnchors(entity.slug, [...anchors.map((item) => item.slug), anchor]));
                  setAnchor("");
                })}>Add anchor</Button>
              </div>}
            </section>}

            <section className="space-y-3 border-t border-border pt-4">
              <h3 className="font-display font-semibold">Raw tags</h3>
              <div className="flex flex-wrap gap-2">
                {rawTags.map((tag) => (
                  <InfoBadge key={tag.slug}>
                    {tag.name}
                    {!readOnly && <Button type="button" size="sm" variant="ghost" disabled={busy}
                      aria-label={`Remove raw tag ${tag.name}`} onClick={() => void mutate(async () => {
                        onSaved(await setRawTagLinks(kind, entity.slug,
                          rawTags.filter((item) => item.slug !== tag.slug).map((item) => item.slug)));
                      })}>Remove</Button>}
                  </InfoBadge>
                ))}
              </div>
              {!readOnly && <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
                event.preventDefault();
                if (rawTag) void mutate(async () => {
                  onSaved(await setRawTagLinks(kind, entity.slug, [...rawTags.map((item) => item.slug), rawTag]));
                  setRawTag("");
                });
              }}>
                <FormField label="Find hybrid tags" className="min-w-40 flex-1">
                  <Input value={tagSearch} maxLength={128}
                    onChange={(event) => { setRawTag(""); setTagSearch(event.currentTarget.value); }} />
                </FormField>
                <AdminSelect ariaLabel="Hybrid raw tag" value={rawTag} placeholder="Choose a tag"
                  options={(tags.data?.items ?? []).filter((tag) => !rawTags.some((item) => item.slug === tag.slug))
                    .map((tag) => ({ value: tag.slug, label: tag.name }))} onChange={setRawTag} />
                <Button type="submit" variant="outline" disabled={!rawTag || busy}>Link tag</Button>
              </form>}
            </section>

            <section className="border-t border-border pt-4">
              {readOnly ? <p className="whitespace-pre-wrap text-sm">{entity.description || "No description"}</p> :
                <EntityDescriptionEditor kind={kind} entity={entity} onSaved={onSaved} />}
            </section>

            {/* Not behind readOnly: members need library.metadata.write only. */}
            <EntityRefinementAction kind={kind} entity={entity} onApplied={refined} />

            {Boolean(entity.members?.length) && <section className="space-y-3 border-t border-border pt-4">
              <h3 className="font-display font-semibold">Artists</h3>
              <ul className="space-y-2 text-sm">
                {entity.members?.map((member) => <li key={member.artist_id}>
                  <Link className="hover:underline" to={artistPagePath({ artistId: member.artist_id, artistSlug: member.slug, artistName: member.name })}>{member.name}</Link>
                  {member.top_albums.length > 0 && <span className="ml-2 text-text-secondary">{member.top_albums.map((album) => album.name).join(" · ")}</span>}
                </li>)}
              </ul>
            </section>}

            {!readOnly && <div className="flex flex-wrap gap-2 border-t border-border pt-4">
              <Button type="button" variant="outline" disabled={busy} onClick={onMerge}>Merge…</Button>
              <Button type="button" variant="outline" disabled={busy || entity.artist_count > 0}
                onClick={() => setConfirmDelete(true)}>Delete</Button>
            </div>}
            {entity && !readOnly && <ConfirmDialog
              open={confirmDelete} onOpenChange={setConfirmDelete} tone="danger"
              title={`Delete ${entity.name}?`} description="This removes the entity and its aliases."
              confirmLabel="Delete" onConfirm={async () => {
                await deleteEntity(kind, entity.slug);
                onDeleted?.();
              }} onError={(failure) => {
                setError(failure instanceof Error ? failure.message : "Could not delete the entity.");
              }}
            />}
          </>}
        </div>
      </SheetContent>
    </Sheet>
  );
}
