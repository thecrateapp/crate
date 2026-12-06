import { useId, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { MonoLabel } from "@crate/ui/primitives/MonoLabel";
import { Switch } from "@crate/ui/primitives/Switch";

import { OpsPanel } from "@/components/admin/ops-surfaces";
import { AdminSelect } from "@/components/ui/AdminSelect";
import { useApi } from "@/hooks/use-api";
import { apiErrorText } from "@/lib/agent-plan-presentation";
import {
  CATALOG_FACET_TRIGGERS,
  FACET_CONFIDENCES,
  FACET_DIMENSIONS,
  catalogFacetsUrls,
  updateCatalogFacetPolicy,
  type CatalogFacetPolicy,
  type CatalogFacetPolicyMode,
  type CatalogFacetPolicyUpdate,
  type CatalogFacetTrigger,
  type FacetConfidence,
  type FacetDimension,
} from "@/lib/catalog-facets";

import { DIMENSION_LABEL, ReadState } from "./shared";

const TRIGGER_LABEL: Record<CatalogFacetTrigger, string> = {
  sweep: "Library sweep",
  refresh: "Daily refresh",
  enrichment: "Artist enrichment",
};
// The policy keeps a `sweep` mode, but nothing reads it: the sweep button
// always previews. Only the triggers whose mode is used are offered.
const MODE_TRIGGERS = CATALOG_FACET_TRIGGERS.filter(
  (trigger) => trigger !== "sweep",
);
const CONFIDENCE_OPTIONS = FACET_CONFIDENCES.map((value) => ({
  value,
  label: value,
}));

function PolicyGroup({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="min-w-0 space-y-1">
      <MonoLabel as="h3" id={headingId}>
        {title}
      </MonoLabel>
      <ul className="m-0 list-none divide-y divide-border-quiet p-0">
        {children}
      </ul>
    </section>
  );
}

export function CatalogPolicyPanel({ onSaved }: { onSaved: () => void }) {
  const state = useApi<CatalogFacetPolicy>(catalogFacetsUrls.policy);
  const [saved, setSaved] = useState<CatalogFacetPolicy | null>(null);
  const [saving, setSaving] = useState(false);
  const policy = saved ?? state.data;

  async function save(update: CatalogFacetPolicyUpdate) {
    setSaving(true);
    try {
      const result = await updateCatalogFacetPolicy(update);
      setSaved({ min_confidence: result.min_confidence, modes: result.modes });
      toast.success(
        result.change
          ? `Policy saved: ${result.change.turned_active} facets shown, ${result.change.turned_inactive} hidden`
          : "Policy saved",
      );
      onSaved();
    } catch (error) {
      toast.error(apiErrorText(error, "The policy could not be saved"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <OpsPanel
      title="Policy"
      description="Catalog values below the minimum confidence are kept but not shown. A trigger that applies automatically changes facets at once; otherwise it leaves a batch to apply here."
    >
      {policy ? (
        <div className="grid gap-x-10 gap-y-6 md:grid-cols-2">
          <PolicyGroup title="Minimum confidence">
            {FACET_DIMENSIONS.map((dimension) => (
              <li
                key={dimension}
                className="flex items-center justify-between gap-3 py-2"
              >
                <span className="text-sm text-text-primary">
                  {DIMENSION_LABEL[dimension]}
                </span>
                <AdminSelect
                  value={policy.min_confidence[dimension] ?? "medium"}
                  onChange={(value) => {
                    const confidence = FACET_CONFIDENCES.find(
                      (item) => item === value,
                    );
                    if (confidence)
                      void save({
                        min_confidence: { [dimension]: confidence } as Partial<
                          Record<FacetDimension, FacetConfidence>
                        >,
                      });
                  }}
                  options={CONFIDENCE_OPTIONS}
                  placeholder="Confidence"
                  ariaLabel={`Minimum confidence for ${dimension}`}
                  allowClear={false}
                  disabled={saving}
                />
              </li>
            ))}
          </PolicyGroup>
          <PolicyGroup title="Apply automatically">
            {MODE_TRIGGERS.map((trigger) => {
              const auto = (policy.modes[trigger] ?? "review") === "auto";
              return (
                <li
                  key={trigger}
                  className="flex items-center justify-between gap-3 py-3"
                >
                  <div className="min-w-0 space-y-0.5">
                    <p className="m-0 text-sm text-text-primary">
                      {TRIGGER_LABEL[trigger]}
                    </p>
                    <p className="m-0 text-xs text-text-muted">
                      {auto
                        ? "Applies its changes at once."
                        : "Leaves a batch to review here."}
                    </p>
                  </div>
                  <Switch
                    aria-label={`Apply ${TRIGGER_LABEL[trigger]} automatically`}
                    checked={auto}
                    disabled={saving}
                    onCheckedChange={(checked) =>
                      void save({
                        modes: {
                          [trigger]: checked ? "auto" : "review",
                        } as Partial<
                          Record<CatalogFacetTrigger, CatalogFacetPolicyMode>
                        >,
                      })
                    }
                    className="shrink-0"
                  />
                </li>
              );
            })}
          </PolicyGroup>
        </div>
      ) : (
        <ReadState state={state} label="policy">
          {() => null}
        </ReadState>
      )}
    </OpsPanel>
  );
}
