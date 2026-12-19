import { useState } from "react";
import { FormField } from "@crate/ui/primitives/FormField";
import { Button } from "@crate/ui/shadcn/button";
import { Textarea } from "@crate/ui/shadcn/textarea";
import { AIButton } from "@/components/ui/AIButton";
import { useTaskPoll } from "@/hooks/use-task-poll";
import { generateDescription, saveDescription, type EntityKind, type MusicEntity } from "@/lib/entities-api";

export function EntityDescriptionEditor({ kind, entity, onSaved }: {
  kind: EntityKind; entity: MusicEntity; onSaved: (entity: MusicEntity) => void;
}) {
  const [description, setDescription] = useState(entity.description ?? "");
  const [draftId, setDraftId] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const { pollTask } = useTaskPoll();

  async function generate() {
    setBusy(true);
    setError("");
    try {
      const { task_id } = await generateDescription(kind, entity.slug);
      pollTask(task_id, (result) => {
        setBusy(false);
        if (typeof result?.description !== "string") {
          setError("The task did not return a description.");
          return;
        }
        setDescription(result.description);
        setDraftId(task_id);
      }, (message) => {
        setBusy(false);
        setError(message || "Could not generate the description.");
      });
    } catch (failure) {
      setBusy(false);
      setError(failure instanceof Error ? failure.message : "Could not generate the description.");
    }
  }

  async function save() {
    setSaving(true);
    setError("");
    try {
      onSaved(await saveDescription(kind, entity.slug, description, draftId));
      setDraftId(undefined);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not save the description.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="space-y-3">
      <FormField label="Description" id="entity-description">
        <Textarea id="entity-description" rows={6} value={description} disabled={busy}
          onChange={(event) => {
            setDescription(event.currentTarget.value);
            setDraftId(undefined);
          }} />
      </FormField>
      {draftId && <p className="text-sm text-text-secondary">AI draft · review before saving</p>}
      {error && <p role="alert" className="text-sm text-state-warning-text">{error}</p>}
      <div className="flex flex-wrap gap-2">
        {/* Gated on the model: scenes.description.generate / labels.description.generate. */}
        <AIButton type="button" actionId={`${kind}s.description.generate`} loading={busy} disabled={saving} onClick={() => void generate()}>
          {busy ? "Generating…" : "Generate"}
        </AIButton>
        <Button type="button" disabled={saving || busy} onClick={() => void save()}>
          {saving ? "Saving…" : "Save description"}
        </Button>
      </div>
    </section>
  );
}
