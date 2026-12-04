import { toast } from "sonner";
import { api } from "@/lib/api";
import type { GenreRawTag } from "./GenreTagsPane";

/** Row-level raw tag reclassifications that need no review dialog. */
export function useRawTagClassification(onSaved: () => void) {
  async function restoreTagAsGenre(tag: GenreRawTag) {
    try {
      await api(
        `/api/genres/taxonomy/raw-tags/${encodeURIComponent(tag.slug)}/classification`,
        "PUT",
        { classification: "genre", facets: [] },
      );
      toast.success(`${tag.name} restored as a genre tag`);
      onSaved();
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "Could not update tag",
      );
    }
  }

  async function ignoreTag(tag: GenreRawTag) {
    try {
      await api(
        `/api/genres/taxonomy/raw-tags/${encodeURIComponent(tag.slug)}/classification`,
        "PUT",
        { classification: "ignore", facets: [] },
      );
      toast.success(`${tag.name} ignored for taxonomy mapping`);
      onSaved();
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "Could not ignore tag",
      );
    }
  }

  return { restoreTagAsGenre, ignoreTag };
}
