import { api } from "@/lib/api";
import { waitForTask } from "@/lib/tasks";

export interface TaxonomyProposal {
  ok: boolean;
  slug: string;
  name?: string | null;
  source_kind: "raw_genre" | "taxonomy_node";
  recommended_action:
    | "create_node"
    | "alias_existing"
    | "delete_marginal"
    | "classify_facet"
    | "classify_hybrid"
    | "needs_review";
  recommended_target_slug?: string | null;
  description: string;
  aliases: string[];
  relations: {
    relation_type: string;
    target_slugs: string[];
    confidence: number;
    reasoning: string;
  }[];
  facets: { dimension: string; slug: string; name: string }[];
  reasoning: string;
}

export async function requestRawTagProposal(
  slug: string,
  {
    signal,
    forFacet = false,
  }: { signal?: AbortSignal; forFacet?: boolean } = {},
): Promise<TaxonomyProposal> {
  const { task_id } = await api<{ task_id: string }>(
    `/api/genres/taxonomy/${encodeURIComponent(slug)}/proposal${forFacet ? "?facet_intent=true" : ""}`,
    "POST",
    undefined,
    { signal },
  );
  const task = await waitForTask(task_id, 180_000, signal);
  if (
    task.status !== "completed" ||
    !task.result?.ok ||
    task.result.source_kind !== "raw_genre"
  ) {
    throw new Error(task.error || "Could not generate a raw tag proposal");
  }
  return task.result as unknown as TaxonomyProposal;
}
