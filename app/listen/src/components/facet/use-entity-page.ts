import { useApi } from "@/hooks/use-api";
import type { EntityKind, LabelDetail, SceneDetail } from "./facet-types";

/** Fetches one scene or label page; the slug may be an alias the API resolves. */
export function useEntityPage(kind: EntityKind, slug: string) {
  const { data, loading, error, status, refetch } = useApi<
    SceneDetail | LabelDetail
  >(`/api/${kind}s/${encodeURIComponent(slug)}?limit=50`);
  return { data, loading, error, status, refetch };
}
