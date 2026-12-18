import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";

import { GenreTileView } from "@/components/explore/GenreTileView";
import { facetPagePath } from "@/lib/facet-routes";

import { FacetBackdrop } from "./FacetBackdrop";
import type { FacetTileData } from "./facet-types";

/**
 * A genre, scene or label as a tile: its kicker, name and artist count, with
 * its cover or artist mosaic dimmed behind. Shared by the facet pages' related
 * tiles and the Explore and Home rails.
 */
export function FacetTile({
  tile,
  variant = "related",
  kicker,
}: {
  tile: FacetTileData;
  variant?: "room" | "related";
  kicker: string;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  // TEST_GAP: a cover that fails on a tile with no artist ids leaves
  // GenreTileView's overlay over an empty card (a faint gradient). The tile
  // only knows a backdrop was requested, not that it rendered nothing; fixing
  // it needs a load-state callback out of FacetBackdropView.
  const hasBackdrop = Boolean(tile.cover_url) || tile.top_artist_ids.length > 0;

  return (
    <GenreTileView
      variant={variant}
      name={tile.name}
      kicker={kicker}
      detail={
        tile.artist_count > 0
          ? t("common.artistCountLabel", { count: tile.artist_count })
          : null
      }
      renderImage={
        hasBackdrop
          ? (className) => (
              <FacetBackdrop
                coverUrl={tile.cover_url}
                artistIds={tile.top_artist_ids}
                alt=""
                className={className}
                variant="tile"
              />
            )
          : undefined
      }
      onOpen={() => void navigate(facetPagePath(tile.kind, tile.slug))}
    />
  );
}
