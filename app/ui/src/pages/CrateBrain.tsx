import { Navigate } from "react-router";

import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@crate/ui/shadcn/tabs";

import { OpsPageHero } from "@/components/admin/ops-surfaces";
import { ReadState } from "@/components/crate-brain/artist-facets/shared";
import { BrainOverview } from "@/components/crate-brain/BrainOverview";
import { BRAIN_SECTIONS, sectionHref } from "@/components/crate-brain/sections";
import { useApi } from "@/hooks/use-api";
import { useTabParam } from "@/hooks/use-tab-param";
import { crateBrainUrls, type BrainStatus } from "@/lib/crate-brain";

const OVERVIEW = "overview";
const VIEWS: readonly string[] = [
  OVERVIEW,
  ...BRAIN_SECTIONS.map((section) => section.view),
];

/**
 * The Crate Brain integration: the crate-brain music catalog. Overview holds
 * the connection, coverage and capabilities; each integrated capability has
 * its own tab, from the section registry.
 */
export function CrateBrain() {
  const [view, setView] = useTabParam(VIEWS, OVERVIEW, { param: "view" });
  const status = useApi<BrainStatus>(crateBrainUrls.status);

  return (
    <div className="min-w-0 space-y-6">
      <OpsPageHero
        title="Crate Brain"
        description="The music catalog service: connection, coverage, and what Crate uses of it."
      />
      <Tabs value={view} onValueChange={setView}>
        <div className="max-w-full overflow-x-auto">
          <TabsList aria-label="Crate Brain views">
            <TabsTrigger value={OVERVIEW}>Overview</TabsTrigger>
            {BRAIN_SECTIONS.map((section) => (
              <TabsTrigger key={section.view} value={section.view}>
                {section.label}
              </TabsTrigger>
            ))}
          </TabsList>
        </div>
        <TabsContent value={OVERVIEW}>
          <ReadState state={status} label="Crate Brain status">
            {(data) => (
              <BrainOverview status={data} onChanged={status.refetch} />
            )}
          </ReadState>
        </TabsContent>
        {BRAIN_SECTIONS.map(({ view: sectionView, Component }) => (
          <TabsContent key={sectionView} value={sectionView}>
            {view === sectionView ? <Component /> : null}
          </TabsContent>
        ))}
      </Tabs>
    </div>
  );
}

/** The page was "Catalog facets" (`/catalog-facets`): old links open its
 * Artist facets section. */
export function CatalogFacetsRedirect() {
  const artistFacets = BRAIN_SECTIONS.find(
    (section) => section.capability === "artist_facets",
  );
  return (
    <Navigate
      to={artistFacets ? sectionHref(artistFacets) : "/brain"}
      replace
    />
  );
}
