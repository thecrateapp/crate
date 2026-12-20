import { useRef, useState } from "react";
import { Button } from "@crate/ui/shadcn/button";
import { toast } from "sonner";
import { AIButton } from "@/components/ui/AIButton";
import { useAuth } from "@/contexts/AuthContext";
import { useActionLLMStatus } from "@/hooks/use-llm";
import { useTaskPoll } from "@/hooks/use-task-poll";
import {
  approveEntityRefinement,
  entityRefinementErrorText,
  getEntity,
  normalizeEntityRefinement,
  refinementApprovalErrorText,
  requestEntityRefinement,
  type EntityKind,
  type EntityRefinementApprovalResult,
  type EntityRefinementResult,
  type MusicEntity,
} from "@/lib/entities-api";
import {
  EntityRefinementDialog,
  type EntityRefinementSelection,
} from "./EntityRefinementDialog";

/** The task may run 180 s once a worker picks it up; allow for the queue too. */
const REFINE_TIMEOUT_MS = 240_000;

/**
 * "Refine with AI" for a stored scene or label: queues the refinement, waits
 * for its proposal and applies only what the curator selects in the review
 * dialog. Members need `library.metadata.write`; metadata and aliases need
 * `curation.genres.write`, so this shows even in a read-only drawer.
 */
export function EntityRefinementAction({
  kind,
  entity,
  onApplied,
}: {
  kind: EntityKind;
  entity: MusicEntity;
  /**
   * Receives the refetched entity, so the list and the detail refresh, and
   * the approval, so a form can reload the fields it applied.
   */
  onApplied: (
    entity: MusicEntity,
    applied: EntityRefinementApprovalResult,
  ) => void;
}) {
  const actionId = `${kind}s.refine`;
  const model = useActionLLMStatus(actionId);
  const { hasCapability } = useAuth();
  const canAssign = hasCapability("library.metadata.write");
  const canCurate = hasCapability("curation.genres.write");
  const { pollTask } = useTaskPoll();
  const [open, setOpenState] = useState(false);
  const openRef = useRef(false);
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [proposal, setProposal] = useState<EntityRefinementResult | null>(null);
  const [applying, setApplying] = useState(false);
  const [approveError, setApproveError] = useState<string | null>(null);
  const [applied, setApplied] = useState<EntityRefinementApprovalResult | null>(
    null,
  );

  function setOpen(next: boolean) {
    openRef.current = next;
    setOpenState(next);
    // An applied proposal is spent: the next refinement starts from scratch.
    if (!next && applied) {
      setApplied(null);
      setProposal(null);
      setTaskId(null);
    }
  }

  function fail(message: string) {
    setWaiting(false);
    setError(message);
    toast.error(message);
  }

  async function refine() {
    if (waiting) return;
    setWaiting(true);
    setError(null);
    setApproveError(null);
    setApplied(null);
    setProposal(null);
    setTaskId(null);
    setOpen(true);
    try {
      const { task_id } = await requestEntityRefinement(kind, entity.slug);
      pollTask(
        task_id,
        (result) => {
          const next = normalizeEntityRefinement(result);
          if (!next) {
            fail("The refinement did not return a proposal.");
            return;
          }
          setWaiting(false);
          setTaskId(task_id);
          setProposal(next);
          if (!openRef.current)
            toast.success(`Refinement ready for ${entity.name}`, {
              action: { label: "Review", onClick: () => setOpen(true) },
            });
        },
        (message) => fail(message || `Could not refine this ${kind}.`),
        undefined,
        REFINE_TIMEOUT_MS,
      );
    } catch (failure) {
      fail(entityRefinementErrorText(kind, failure));
    }
  }

  async function apply(selection: EntityRefinementSelection) {
    if (!taskId || applying) return;
    setApplying(true);
    setApproveError(null);
    try {
      const result = await approveEntityRefinement(kind, entity.slug, {
        task_id: taskId,
        ...selection,
      });
      setApplied(result);
      toast.success(
        result.skipped.length
          ? `Refinement applied; ${result.skipped.length} skipped`
          : "Refinement applied",
      );
      try {
        onApplied(await getEntity(kind, result.slug), result);
      } catch {
        // The change is saved; the drawer refreshes the next time it opens.
      }
    } catch (failure) {
      const message = refinementApprovalErrorText(failure);
      setApproveError(message);
      toast.error(message);
    } finally {
      setApplying(false);
    }
  }

  if (!canAssign || !model?.available) return null;

  return (
    <section className="space-y-3 border-t border-border pt-4">
      <h3 className="font-display font-semibold">AI refinement</h3>
      <p className="text-sm text-text-secondary">
        {`Ask the model which members do not belong, which library artists are missing and what to fix in this ${kind}'s details. Nothing changes until you apply a reviewed selection.`}
      </p>
      <div className="flex flex-wrap gap-2">
        <AIButton
          type="button"
          actionId={actionId}
          loading={waiting}
          disabled={applying}
          onClick={() => void refine()}
        >
          {waiting ? "Refining…" : "Refine with AI"}
        </AIButton>
        {(proposal || waiting) && !open ? (
          <Button type="button" variant="outline" onClick={() => setOpen(true)}>
            {waiting ? "Show progress" : "Review proposal"}
          </Button>
        ) : null}
      </div>
      <EntityRefinementDialog
        open={open}
        onOpenChange={setOpen}
        kind={kind}
        entityName={entity.name}
        proposal={proposal}
        waiting={waiting}
        error={error}
        approveError={approveError}
        applying={applying}
        applied={applied}
        canAssign={canAssign}
        canCurate={canCurate}
        onApply={(selection) => void apply(selection)}
      />
    </section>
  );
}
