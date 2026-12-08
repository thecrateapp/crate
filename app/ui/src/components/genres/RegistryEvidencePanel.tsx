import { Link } from "react-router";
import { HairlineList, HairlineRow } from "@crate/ui/primitives/HairlineList";
import { InfoBadge } from "@crate/ui/primitives/InfoBadge";
import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { OpsStatTile } from "@/components/admin/ops-surfaces";
import {
  REGISTRY_SLUG,
  type RegistryEntryDetail,
} from "@/lib/catalog-registry";
import { formatNumber } from "@/lib/utils";
import { SuppressValueButton } from "./SuppressValueButton";

const ACCURACY_NOTE =
  "194 of 199 relations correct (97.5 %), judged by a model against MusicBrainz and Discogs, not by a person.";

function count(value: number | null | undefined): string {
  return value == null ? "unknown" : formatNumber(value);
}

function Tiles({ tiles }: { tiles: [string, string][] }) {
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
      {tiles.map(([label, value]) => (
        <OpsStatTile key={label} label={label} value={value} />
      ))}
    </div>
  );
}

function Block({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section aria-label={title} className="mb-5 grid gap-2">
      <MonoLabel as="h3" size="label">
        {title}
      </MonoLabel>
      {children}
    </section>
  );
}

/**
 * What the catalog counts for one label or scene, and how Crate uses it.
 * Everything here is read-only: a value is changed in the catalog's registry,
 * not here.
 */
export function RegistryEvidencePanel({
  detail,
  catalogVersion,
  onChanged,
}: {
  detail: RegistryEntryDetail;
  catalogVersion: string | null;
  /** Called after a suppression changed what Crate uses of this entry. */
  onChanged?: () => void;
}) {
  const evidence = detail.evidence;
  const usage = detail.crate_usage;
  const curated = Object.entries(usage?.curated ?? {});
  const curatedTotal = curated.reduce((sum, [, value]) => sum + value, 0);
  const empty = Object.keys(evidence).length === 0;

  return (
    <div>
      {detail.state === "candidate" && empty ? (
        <p role="status" className="m-0 py-3 text-sm text-text-muted">
          No data in catalog {catalogVersion ?? "yet"}: this candidate has no
          evidence to show.
        </p>
      ) : null}

      {detail.kind === "label" && !empty ? (
        <>
          <Block title="Albums by role">
            <Tiles
              tiles={[
                ["Original", count(evidence.albums?.original)],
                ["Reissue", count(evidence.albums?.reissue)],
                ["Undated", count(evidence.albums?.undated)],
              ]}
            />
          </Block>
          <Block title="Original-disc relations by confidence">
            <Tiles
              tiles={[
                ["High", count(evidence.relations?.high)],
                ["Medium", count(evidence.relations?.medium)],
                ["Low", count(evidence.relations?.low)],
              ]}
            />
            <p className="m-0 text-sm text-text-muted">{ACCURACY_NOTE}</p>
          </Block>
        </>
      ) : null}

      {detail.kind === "scene" && !empty ? (
        <Block title="Scene">
          <Tiles
            tiles={[
              ["Artists", count(evidence.artists)],
              [
                "Years",
                evidence.first_year == null
                  ? "none"
                  : `${evidence.first_year} to ${evidence.last_year ?? "now"}`,
              ],
            ]}
          />
          {detail.mark === "fixed" ? (
            <p className="m-0 text-sm text-text-muted">
              One of the nine scene names the catalog publishes from tags
              without review.
            </p>
          ) : null}
        </Block>
      ) : null}

      {evidence.top_artists?.length ? (
        <Block
          title={
            detail.kind === "scene"
              ? "Artists in the scene"
              : "Artists with most albums"
          }
        >
          <HairlineList as="ul" label="Top artists">
            {evidence.top_artists.map((artist, index) => (
              <HairlineRow
                key={artist.id ?? `${artist.name}-${index}`}
                trailing={
                  <span className="flex gap-1">
                    {/* A scene does not count albums; the catalog sends 0. */}
                    {detail.kind === "label" && artist.albums != null ? (
                      <InfoBadge>
                        {artist.albums}{" "}
                        {artist.albums === 1 ? "album" : "albums"}
                      </InfoBadge>
                    ) : null}
                    {artist.confidence ? (
                      <InfoBadge>{artist.confidence}</InfoBadge>
                    ) : null}
                  </span>
                }
              >
                <span className="text-sm text-text-primary">
                  {artist.name ?? "Unnamed"}
                </span>
              </HairlineRow>
            ))}
          </HairlineList>
        </Block>
      ) : null}

      <Block title="In Crate">
        {usage ? (
          <>
            <Tiles
              tiles={[
                ["Catalog, active", count(usage.catalog_active)],
                ["Catalog, below threshold", count(usage.catalog_inactive)],
                ["Curated", curatedTotal ? count(curatedTotal) : count(0)],
                ["Hybrid tags", count(usage.hybrid_tag)],
              ]}
            />
            {curated.length > 0 ? (
              <div className="flex flex-wrap gap-2">
                {curated.map(([provenance, value]) => (
                  <InfoBadge key={provenance}>
                    {provenance.replace("_", " ")}: {value}
                  </InfoBadge>
                ))}
              </div>
            ) : null}
          </>
        ) : (
          <p className="m-0 text-sm text-text-muted">
            This entry has no slug, so Crate cannot use it yet.
          </p>
        )}
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <SuppressValueButton
            detail={detail}
            onChanged={() => onChanged?.()}
          />
          {detail.facets_href &&
          detail.slug &&
          REGISTRY_SLUG.test(detail.slug) ? (
            <Link
              to={detail.facets_href}
              className="text-accent-action-hi underline"
            >
              {detail.kind === "scene" ? "Open scene" : "Open label"}
            </Link>
          ) : null}
          {detail.hybrid_tags
            .filter((tag) => REGISTRY_SLUG.test(tag.slug))
            .map((tag) => (
              <Link
                key={tag.slug}
                to={`/genres?view=tags&tagStatus=hybrid&tagQuery=${encodeURIComponent(tag.slug)}`}
                className="text-accent-action-hi underline"
              >
                Hybrid tag: {tag.name}
              </Link>
            ))}
        </div>
      </Block>
    </div>
  );
}
