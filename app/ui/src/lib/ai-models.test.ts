import { describe, expect, it } from "vitest";

import {
  aiSnapshot,
  catalog,
  ENV_GEMINI_PERSISTENT_ID,
  migratedSnapshot,
  PROFILE_ID,
  STUDIO_ID,
  usageFixture,
} from "@/components/ai-models/test-fixtures";
import type {
  Action,
  AssignmentOutcome,
  Config,
  Model,
  ReasoningConfig,
  Snapshot,
} from "@/components/ai-models/types";
import {
  activeFeatureCount,
  aiErrorText,
  assignmentSummary,
  configSummary,
  connectionName,
  dailyTokenBudget,
  dailyUsageSeries,
  eligibleModels,
  errorSummaryEgress,
  FEATURE_AREAS,
  featureAreaLabel,
  featureModelView,
  featureSends,
  findConnection,
  formatCount,
  formatDuration,
  formatTokens,
  imageDetailLabel,
  initialDefaultChoice,
  initialFeatureChoice,
  invocationErrorText,
  invocationStatusView,
  isConflictError,
  numberInputValue,
  isUsableConnection,
  limitedConnections,
  outcomeGroups,
  providerLabel,
  PROVIDER_DEFAULT_REASONING,
  providerStatus,
  reasonText,
  reasoningFromValue,
  reasoningLabel,
  reasoningPresets,
  reasoningValue,
  savedProfileOptions,
  sendsErrorSummaries,
  splitConnections,
  summaryModel,
  usageToday,
} from "./ai-models";

function action(id: string, description = "fallback description"): Action {
  return {
    id,
    label: id,
    group: "shows",
    input: "text",
    permission: "curation.shows.write",
    location: "/upcoming",
    description,
    maxima: {
      timeout_seconds: 45,
      max_output_tokens: 4096,
      max_input_tokens: 131072,
      max_image_pixels: null,
      max_proposals: null,
      max_selected: null,
    },
  };
}

describe("FEATURE_AREAS / featureAreaLabel", () => {
  it("orders the known feature areas", () => {
    expect(FEATURE_AREAS).toEqual([
      "shows",
      "artwork",
      "editorial",
      "genres",
      "discovery",
      "translation",
      "smart_mix",
      "ops",
    ]);
  });

  it("labels each known group", () => {
    expect(featureAreaLabel("shows")).toBe("Shows");
    expect(featureAreaLabel("artwork")).toBe("Artwork");
    expect(featureAreaLabel("editorial")).toBe("Editorial");
    expect(featureAreaLabel("genres")).toBe("Genres");
    expect(featureAreaLabel("discovery")).toBe("Discovery");
    expect(featureAreaLabel("translation")).toBe("Translations");
    expect(featureAreaLabel("smart_mix")).toBe("Smart Mix");
    expect(featureAreaLabel("ops")).toBe("Operations");
  });

  it("falls back to humanizeKey for unknown groups", () => {
    expect(featureAreaLabel("custom_group")).toBe("Custom group");
  });
});

describe("featureSends", () => {
  const cases: [string, string][] = [
    ["shows.extract.vision", "Sends: the poster or screenshot"],
    ["shows.extract.text", "Sends: pasted text or the text of a public page"],
    [
      "shows.extract.ocr_text",
      "Sends: text read by local OCR, never the image",
    ],
    ["artwork.hero.analyze", "Sends: the artist photo"],
    ["artists.bio.research", "Sends: collected sources and evidence"],
    [
      "artists.facets.infer",
      "Sends: the artist's name, type, country, area, active years and MusicBrainz id, their genres and tags, their catalogue facet values, the catalogue's facet vocabulary, and their scenes, labels and albums",
    ],
    [
      "genres.description.generate",
      "Sends: the genre, its context and seed artists",
    ],
    [
      "genres.taxonomy.propose",
      "Sends: genres and their current relationships",
    ],
    [
      "scenes.refine",
      "Sends: the scene's name, aliases, description, raw tags, kind, place, country, genre, years, broader scene and anchor labels; up to 150 members with their album counts, tags, genres and how they joined; up to 200 library artists that share tags or genres with them; and up to 200 scenes and 200 labels it may point to",
    ],
    [
      "labels.refine",
      "Sends: the label's name, aliases, description, country, raw tags and anchored scenes; up to 150 members with their album counts, tags, genres and how they joined; and up to 200 library artists that share tags or genres with them",
    ],
    ["genres.eq.propose", "Sends: the genre and its context"],
    [
      "playlists.description.generate",
      "Sends: playlist rules and up to 60 tracks",
    ],
    [
      "music_paths.refine",
      "Sends: the computed path and the allowed alternatives",
    ],
    [
      "i18n.listen.draft",
      "Sends: interface text with its keys and placeholders",
    ],
    [
      "ops.error.triage",
      "Sends: the scrubbed error summary and up to 10 similar issues",
    ],
    [
      "ops.error.investigate",
      "Sends: the scrubbed error summary, its counts and releases, and similar issues",
    ],
    [
      "smart_mix.transition.refine",
      "Sends: tempo, key, energy and phrase numbers of two tracks, their genres if allowed, and the candidate transitions",
    ],
  ];

  it.each(cases)("maps %s", (id, expected) => {
    expect(featureSends(action(id))).toBe(expected);
  });

  it("falls back to the action description for unknown actions", () => {
    expect(featureSends(action("unknown.action", "Custom description"))).toBe(
      "Custom description",
    );
  });
});

describe("error summary egress", () => {
  it("applies only to error inbox features", () => {
    expect(sendsErrorSummaries("ops.error.triage")).toBe(true);
    expect(sendsErrorSummaries("ops.error.investigate")).toBe(true);
    expect(sendsErrorSummaries("genres.eq.propose")).toBe(false);
  });

  it("names the cloud provider the summaries leave for", () => {
    expect(errorSummaryEgress("gemini")).toBe(
      "Error summaries leave this server for Gemini.",
    );
    expect(errorSummaryEgress("deepseek")).toBe(
      "Error summaries leave this server for DeepSeek.",
    );
  });

  it("stays silent for Ollama and warns when the provider is unknown", () => {
    expect(errorSummaryEgress("ollama")).toBeNull();
    expect(errorSummaryEgress(null)).toBe(
      "Error summaries leave this server for the chosen provider.",
    );
  });
});

describe("providerLabel", () => {
  it("labels known providers", () => {
    expect(providerLabel("gemini")).toBe("Gemini");
    expect(providerLabel("deepseek")).toBe("DeepSeek");
    expect(providerLabel("ollama")).toBe("Ollama");
  });

  it("falls back to humanizeKey for other providers", () => {
    expect(providerLabel("lmstudio")).toBe("Lmstudio");
  });
});

describe("connectionName", () => {
  it("names environment connections after their provider", () => {
    const connection = aiSnapshot().connections.find(
      (c) => c.id === "env:gemini",
    )!;
    expect(connectionName(connection)).toBe("Gemini from server");
  });

  it("uses the stored label otherwise", () => {
    const connection = aiSnapshot().connections.find(
      (c) => c.source === "stored",
    )!;
    expect(connectionName(connection)).toBe("Studio");
  });
});

describe("providerStatus", () => {
  const base = aiSnapshot().connections.find((c) => c.source === "stored")!;

  it("reports turned off first", () => {
    expect(providerStatus({ ...base, enabled: false })).toEqual({
      label: "Turned off",
      tone: "neutral",
    });
  });

  it("reports needs key for non-ollama providers without a key", () => {
    expect(providerStatus({ ...base, has_key: false })).toEqual({
      label: "Needs key",
      tone: "warning",
    });
  });

  it("does not require a key for ollama", () => {
    expect(
      providerStatus({
        ...base,
        provider: "ollama",
        has_key: false,
        catalog_status: "ready",
      }),
    ).toEqual({ label: "Ready", tone: "success" });
  });

  it("requires a key only for predefined OpenAI-compatible origins", () => {
    const compatible = {
      ...base,
      provider: "openai_compatible",
      has_key: false,
      catalog_status: "ready",
    };
    expect(providerStatus({ ...compatible, template: "custom" })).toEqual({
      label: "Ready",
      tone: "success",
    });
    expect(isUsableConnection({ ...compatible, template: "custom" })).toBe(
      true,
    );
    expect(providerStatus({ ...compatible, template: "moonshot" })).toEqual({
      label: "Needs key",
      tone: "warning",
    });
    expect(isUsableConnection({ ...compatible, template: "moonshot" })).toBe(
      false,
    );
  });

  it("reports a catalog error", () => {
    expect(providerStatus({ ...base, catalog_status: "error" })).toEqual({
      label: "Error",
      tone: "danger",
    });
  });

  it("reports models not loaded", () => {
    expect(
      providerStatus({ ...base, catalog_status: "ready", model_count: 0 }),
    ).toEqual({ label: "Models not loaded", tone: "warning" });
  });

  it("reports ready", () => {
    expect(
      providerStatus({ ...base, catalog_status: "ready", model_count: 3 }),
    ).toEqual({ label: "Ready", tone: "success" });
  });
});

describe("isUsableConnection", () => {
  const base = aiSnapshot().connections.find((c) => c.source === "stored")!;

  it("is usable when enabled, persisted, has models and a key", () => {
    expect(isUsableConnection({ ...base, catalog_status: "ready" })).toBe(true);
  });

  it("is unusable without a persistent id", () => {
    expect(isUsableConnection({ ...base, persistent_id: null })).toBe(false);
  });

  it("is unusable without models", () => {
    expect(isUsableConnection({ ...base, model_count: 0 })).toBe(false);
  });

  it("does not require a key for ollama", () => {
    expect(
      isUsableConnection({
        ...base,
        provider: "ollama",
        has_key: false,
        model_count: 1,
      }),
    ).toBe(true);
  });
});

describe("splitConnections", () => {
  it("hides only the unkeyed, unpersisted, non-legacy environment connection", () => {
    const { hidden, shown } = splitConnections(aiSnapshot());
    expect(hidden.map((c) => c.id)).toEqual(["env:deepseek"]);
    expect(shown.map((c) => c.id).sort()).toEqual(
      [
        aiSnapshot().connections.find((c) => c.source === "stored")!.id,
        "env:gemini",
      ].sort(),
    );
  });
});

describe("reasoningPresets", () => {
  it("builds provider default, off, on and a deduplicated budget preset", () => {
    const budgetModel = catalog.models.find((m) => m.model_id === "budget")!;
    expect(reasoningPresets(budgetModel)).toEqual([
      { value: "provider_default", label: "Provider default" },
      { value: "disabled", label: "Off" },
      { value: "enabled", label: "On" },
      { value: "budget:100", label: "Thinking: 100 tokens" },
    ]);
  });

  it("lists one entry per reasoning level and skips budgets without a range", () => {
    const visionModel = catalog.models.find(
      (m) => m.model_id === "gemini-3.8-flash",
    )!;
    expect(reasoningPresets(visionModel)).toEqual([
      { value: "provider_default", label: "Provider default" },
      { value: "level:low", label: "Low" },
      { value: "level:high", label: "High" },
    ]);
  });
});

describe("reasoningLabel", () => {
  it("labels every mode", () => {
    expect(
      reasoningLabel({
        mode: "provider_default",
        level: null,
        budget_tokens: null,
      }),
    ).toBe("Provider default");
    expect(
      reasoningLabel({ mode: "disabled", level: null, budget_tokens: null }),
    ).toBe("Off");
    expect(
      reasoningLabel({ mode: "enabled", level: null, budget_tokens: null }),
    ).toBe("On");
    expect(
      reasoningLabel({ mode: "level", level: "high", budget_tokens: null }),
    ).toBe("High");
    expect(
      reasoningLabel({ mode: "budget", level: null, budget_tokens: 4096 }),
    ).toBe("Thinking: 4,096 tokens");
  });
});

describe("imageDetailLabel", () => {
  it("labels every known detail", () => {
    expect(imageDetailLabel("default")).toBe("Standard");
    expect(imageDetailLabel("high")).toBe("High");
    expect(imageDetailLabel("ultra_high")).toBe("Very high");
  });
});

describe("configSummary", () => {
  it("summarises a normal config", () => {
    const config: Config = {
      reasoning: { mode: "level", level: "high", budget_tokens: null },
      image_detail: "default",
      timeout_seconds: 8,
      max_output_tokens: 4096,
      max_input_tokens: 131072,
    };
    expect(configSummary(config)).toBe(
      "Reasoning: High · Image detail: Standard · Up to 8 s · 4,096 output tokens",
    );
  });

  it("summarises a legacy config", () => {
    expect(
      configSummary({
        kind: "legacy_snapshot",
        action_id: "shows.extract.vision",
        legacy_model: "gemini/old",
        legacy_options: {
          timeout_seconds: 90,
          max_tokens: 16000,
          image_detail: "default",
        },
      }),
    ).toBe("Kept from server settings");
  });
});

describe("reasonText", () => {
  const cases: [string, string][] = [
    ["AI_ACTION_NEEDS_IMAGE", "Needs a model that reads images"],
    ["AI_IMAGE_BOUND_UNKNOWN", "This model's image limits are unknown"],
    ["AI_CONTEXT_TOO_SMALL", "The model's context window is too small"],
    ["AI_MODEL_UNVALIDATED", "Its provider's models need a refresh"],
    ["AI_LEGACY_LIMITS_UNKNOWN", "Its model's limits are unknown"],
    ["AI_CREDENTIAL_REQUIRED", "No API key for its provider"],
    ["AI_PROVIDER_UNSUPPORTED", "Its provider is not supported"],
    ["AI_PROFILE_INCOMPATIBLE", "Not compatible with this model"],
    ["AI_ACTION_DISABLED", "Turned off"],
    [
      "AI_CONNECTION_UNAVAILABLE",
      "Its connection is turned off or was removed",
    ],
    ["AI_MODEL_INCOMPATIBLE", "The model can't run Crate's features"],
    ["AI_CONFIGURATION_INVALID", "Its saved settings can't be read"],
  ];

  it.each(cases)("maps %s", (code, expected) => {
    expect(reasonText(code)).toBe(expected);
  });

  it("falls back for unknown codes", () => {
    expect(reasonText("AI_SOMETHING_ELSE")).toBe("Not available");
    expect(reasonText(null)).toBe("Not available");
  });
});

describe("aiErrorText", () => {
  const cases: [string, string][] = [
    [
      "AI_CONFIGURATION_CONFLICT",
      "AI settings changed while you were editing. Review and try again.",
    ],
    [
      "AI_CONTEXT_STALE",
      "AI settings changed while you were editing. Review and try again.",
    ],
    [
      "AI_SETUP_BLOCKED",
      "Some features can't keep their current model. Choose another model or refresh the server provider's models.",
    ],
    ["AI_MODEL_INCOMPATIBLE", "This model can't run the selected features."],
    ["AI_CREDENTIAL_REQUIRED", "This connection needs an API key."],
    ["AI_CONNECTION_UNAVAILABLE", "This connection is turned off."],
    ["AI_MODEL_UNVALIDATED", "Refresh this connection's models first."],
    ["AI_PROFILE_INCOMPATIBLE", "This model doesn't support these options."],
    [
      "AI_CREDENTIAL_STORAGE",
      "Saving keys needs CRATE_CREDENTIAL_KEY on the server.",
    ],
    [
      "AI_ENVIRONMENT_READ_ONLY",
      "Keys from the server environment can't be changed here.",
    ],
    ["AI_ENDPOINT_INVALID", "This address isn't a valid model server URL."],
    ["AI_PROVIDER_UNSUPPORTED", "This provider isn't supported."],
    ["AI_ACTION_NEEDS_IMAGE", "This feature needs a model that reads images."],
  ];

  it.each(cases)("maps %s", (code, expected) => {
    expect(aiErrorText({ code })).toBe(expected);
  });

  it("uses the caller's text for a rejected request without a code", () => {
    const invalid = { status: 422 };
    expect(aiErrorText(invalid, "That model ID isn't valid.")).toBe(
      "That model ID isn't valid.",
    );
    expect(aiErrorText(invalid)).toBe(
      "AI settings could not be saved. Reload and try again.",
    );
    // A coded error keeps its own text.
    expect(
      aiErrorText(
        { status: 422, code: "AI_MODEL_UNVALIDATED" },
        "That model ID isn't valid.",
      ),
    ).toBe("Refresh this connection's models first.");
    expect(aiErrorText({ status: 409 }, "That model ID isn't valid.")).toBe(
      "AI settings could not be saved. Reload and try again.",
    );
  });

  it("falls back for errors without a known code, by duck typing only", () => {
    expect(aiErrorText(new Error("boom"))).toBe(
      "AI settings could not be saved. Reload and try again.",
    );
    expect(aiErrorText({ code: "AI_UNKNOWN_CODE" })).toBe(
      "AI settings could not be saved. Reload and try again.",
    );
    expect(aiErrorText(undefined)).toBe(
      "AI settings could not be saved. Reload and try again.",
    );
  });
});

describe("numberInputValue", () => {
  it("renders a cleared number input as empty instead of NaN", () => {
    expect(numberInputValue(Number.NaN)).toBe("");
    expect(numberInputValue(Number.POSITIVE_INFINITY)).toBe("");
    expect(numberInputValue(0)).toBe(0);
    expect(numberInputValue(4096)).toBe(4096);
  });
});

describe("isConflictError", () => {
  it("recognises conflicts by status or code", () => {
    expect(isConflictError({ status: 409 })).toBe(true);
    expect(isConflictError({ code: "AI_CONFIGURATION_CONFLICT" })).toBe(true);
    expect(isConflictError({ status: 409, code: "AI_CONTEXT_STALE" })).toBe(
      true,
    );
  });

  it("rejects other failures", () => {
    expect(isConflictError({ status: 422 })).toBe(false);
    expect(isConflictError({ code: "AI_MODEL_UNVALIDATED" })).toBe(false);
    expect(isConflictError(new Error("response lost"))).toBe(false);
    expect(isConflictError(undefined)).toBe(false);
  });
});

describe("invocationErrorText", () => {
  const cases: [string, string][] = [
    ["AI_PROVIDER_TIMEOUT", "The provider didn't answer in time"],
    ["AI_PROVIDER_FAILED", "The provider couldn't complete the request"],
    [
      "AI_RESPONSE_INVALID",
      "The model's answer didn't match the expected format",
    ],
    [
      "AI_OUTPUT_LIMIT",
      "The answer was cut off at the profile's output limit, reasoning included",
    ],
    ["AI_INPUT_TOO_LARGE", "The input was larger than the profile allows"],
    ["AI_PROBE_FAILED", "The test request failed"],
    ["AI_CONTEXT_TOO_SMALL", "The model's context window is too small"],
    [
      "AI_CREDENTIAL_STORAGE",
      "Saving keys needs CRATE_CREDENTIAL_KEY on the server.",
    ],
  ];

  it.each(cases)("explains %s", (code, expected) => {
    expect(invocationErrorText(code)).toBe(expected);
  });

  it("never falls back to save-oriented copy for unknown codes", () => {
    expect(invocationErrorText("AI_SOMETHING_ELSE")).toBe("The call failed");
  });
});

describe("summaryModel", () => {
  it("prefers the default model", () => {
    expect(summaryModel(migratedSnapshot())).toBe("gemini-3.8-flash");
  });

  it("falls back to the most frequent model among enabled bindings", () => {
    const base = migratedSnapshot();
    const [posterProfile] = base.profiles;
    if (!posterProfile) throw new Error("expected a fixture profile");
    const otherConfig = posterProfile.versions[0]?.config;
    if (!otherConfig) throw new Error("expected a fixture profile version");
    const snapshot: Snapshot = {
      ...base,
      default_model: null,
      profiles: [
        ...base.profiles,
        {
          id: "other-profile",
          label: "Other",
          current_version: 1,
          created_at: posterProfile.created_at,
          versions: [
            {
              profile_id: "other-profile",
              version: 1,
              connection_id: STUDIO_ID,
              model_id: "alt-model",
              config: otherConfig,
              fingerprint: "b".repeat(64),
              created_at: posterProfile.created_at,
            },
          ],
        },
      ],
      bindings: [
        {
          action_id: "shows.extract.vision",
          profile_id: PROFILE_ID,
          profile_version: 1,
          revision: 1,
          enabled: true,
        },
        {
          action_id: "genres.eq.propose",
          profile_id: PROFILE_ID,
          profile_version: 1,
          revision: 1,
          enabled: true,
        },
        {
          action_id: "music_paths.refine",
          profile_id: "other-profile",
          profile_version: 1,
          revision: 1,
          enabled: true,
        },
      ],
    };
    expect(summaryModel(snapshot)).toBe("gemini-3.8-flash");
  });

  it("falls back to the legacy model when nothing is bound", () => {
    expect(summaryModel(aiSnapshot())).toBe("gemini-3.8-flash");
  });

  it("falls back to 'No model' when nothing is known", () => {
    const snapshot = aiSnapshot();
    snapshot.legacy_actions = [];
    expect(summaryModel(snapshot)).toBe("No model");
  });
});

describe("activeFeatureCount", () => {
  it("counts enabled bindings when migrated", () => {
    expect(activeFeatureCount(migratedSnapshot())).toBe(3);
  });

  it("counts supported legacy actions when not migrated", () => {
    expect(activeFeatureCount(aiSnapshot())).toBe(4);
  });
});

describe("featureModelView", () => {
  it("shows server settings before setup", () => {
    expect(featureModelView(aiSnapshot(), "shows.extract.vision")).toEqual({
      label: "Server settings",
      tone: "neutral",
      model: "gemini-3.8-flash",
    });
  });

  it("shows not set when no binding exists", () => {
    expect(featureModelView(migratedSnapshot(), "unknown.action")).toEqual({
      label: "Not set",
      tone: "warning",
      model: null,
    });
  });

  it("shows the default status", () => {
    expect(
      featureModelView(migratedSnapshot(), "shows.extract.vision"),
    ).toEqual({ label: "Default", tone: "info", model: "gemini-3.8-flash" });
  });

  it("shows the incompatible status as the current model", () => {
    expect(featureModelView(migratedSnapshot(), "shows.extract.text")).toEqual({
      label: "Current model",
      tone: "neutral",
      model: "gemini-3.8-flash",
    });
  });

  it("shows the override status", () => {
    expect(featureModelView(migratedSnapshot(), "genres.eq.propose")).toEqual({
      label: "Override",
      tone: "neutral",
      model: "gemini-3.8-flash",
    });
  });
});

describe("usageToday", () => {
  it("sums calls, tokens and failed over today's rows only", () => {
    const now = new Date("2026-10-20T12:00:00.000Z");
    expect(usageToday(usageFixture(now), now)).toEqual({
      calls: 4,
      tokens: 1200,
      failed: 1,
    });
  });
});

describe("dailyTokenBudget", () => {
  it("sums daily_tokens over distinct connections of enabled bindings", () => {
    expect(dailyTokenBudget(migratedSnapshot())).toBe(1000000);
  });

  it("is null before migration", () => {
    expect(dailyTokenBudget(aiSnapshot())).toBeNull();
  });
});

describe("dailyUsageSeries", () => {
  it("returns 30 zero-filled days ending today", () => {
    const now = new Date("2026-10-20T12:00:00.000Z");
    const series = dailyUsageSeries(usageFixture(now), 30, now);
    expect(series).toHaveLength(30);
    const lastDay = series[series.length - 1];
    expect(lastDay?.day).toBe("2026-10-20");
    expect(lastDay).toEqual({
      day: "2026-10-20",
      Completed: 3,
      Failed: 1,
      tokens: 1200,
    });
    expect(series[0]).toEqual({
      day: "2026-09-21",
      Completed: 0,
      Failed: 0,
      tokens: 0,
    });
  });
});

describe("invocationStatusView", () => {
  it("views every status", () => {
    expect(invocationStatusView("succeeded")).toEqual({
      label: "Succeeded",
      tone: "success",
    });
    expect(invocationStatusView("failed")).toEqual({
      label: "Failed",
      tone: "danger",
    });
    expect(invocationStatusView("timeout")).toEqual({
      label: "Timed out",
      tone: "danger",
    });
    expect(invocationStatusView("reserved")).toEqual({
      label: "Running",
      tone: "info",
    });
    expect(invocationStatusView("cancelled")).toEqual({
      label: "Cancelled",
      tone: "neutral",
    });
  });
});

describe("formatTokens", () => {
  it("reports unknown when both sides are null", () => {
    expect(formatTokens({ input_tokens: null, output_tokens: null })).toBe(
      "Unknown",
    );
  });

  it("formats both sides", () => {
    expect(formatTokens({ input_tokens: 53, output_tokens: 5 })).toBe(
      "53 in · 5 out",
    );
  });

  it("shows a question mark for a missing side", () => {
    expect(formatTokens({ input_tokens: null, output_tokens: 5 })).toBe(
      "? in · 5 out",
    );
    expect(formatTokens({ input_tokens: 53, output_tokens: null })).toBe(
      "53 in · ? out",
    );
  });
});

describe("formatDuration", () => {
  it("formats milliseconds, seconds and minutes", () => {
    expect(formatDuration(850)).toBe("850 ms");
    expect(formatDuration(3523)).toBe("3.5 s");
    expect(formatDuration(77100)).toBe("1 min 17 s");
  });
});

describe("formatCount", () => {
  it("formats with thousands separators", () => {
    expect(formatCount(1234567)).toBe("1,234,567");
  });
});

describe("outcomeGroups", () => {
  it("groups outcomes into uses, stay off, kept, turned off and blocked", () => {
    const outcomes: AssignmentOutcome[] = [
      { action_id: "a", outcome: "applied", reason: null, adjustments: [] },
      { action_id: "b", outcome: "unchanged", reason: null, adjustments: [] },
      {
        action_id: "g",
        outcome: "applied",
        reason: null,
        adjustments: [],
        enabled: false,
      },
      {
        action_id: "c",
        outcome: "kept_legacy",
        reason: null,
        adjustments: [],
      },
      {
        action_id: "d",
        outcome: "kept_current",
        reason: null,
        adjustments: [],
      },
      {
        action_id: "e",
        outcome: "blocked",
        reason: "AI_ACTION_DISABLED",
        adjustments: [],
      },
      {
        action_id: "f",
        outcome: "turned_off",
        reason: "AI_ACTION_NEEDS_IMAGE",
        adjustments: [],
        enabled: false,
      },
    ];
    expect(outcomeGroups(outcomes)).toEqual({
      uses: 2,
      staysOff: 1,
      kept: 2,
      turnedOff: 1,
      blocked: 1,
    });
  });
});

describe("reasoningValue / reasoningFromValue", () => {
  const cases: [string, ReasoningConfig][] = [
    ["provider_default", PROVIDER_DEFAULT_REASONING],
    ["disabled", { mode: "disabled", level: null, budget_tokens: null }],
    ["enabled", { mode: "enabled", level: null, budget_tokens: null }],
    ["level:high", { mode: "level", level: "high", budget_tokens: null }],
    ["budget:1024", { mode: "budget", level: null, budget_tokens: 1024 }],
  ];

  it.each(cases)("round-trips %s", (value, reasoning) => {
    expect(reasoningFromValue(value)).toEqual(reasoning);
    expect(reasoningValue(reasoning)).toBe(value);
  });

  it("matches the preset values", () => {
    for (const preset of reasoningPresets(catalog.models[1]!)) {
      expect(reasoningValue(reasoningFromValue(preset.value))).toBe(
        preset.value,
      );
    }
  });

  it("falls back to the provider default for unknown values", () => {
    expect(reasoningFromValue("budget:abc")).toEqual(
      PROVIDER_DEFAULT_REASONING,
    );
    expect(reasoningFromValue("budget:0")).toEqual(PROVIDER_DEFAULT_REASONING);
    expect(reasoningFromValue("whatever")).toEqual(PROVIDER_DEFAULT_REASONING);
  });
});

describe("eligibleModels", () => {
  const connection = aiSnapshot().connections[0]!;
  const models: Model[] = [
    ...catalog.models,
    { ...catalog.models[0]!, model_id: "unvalidated", validated: false },
    {
      ...catalog.models[0]!,
      model_id: "free-text",
      structured_output: false,
    },
    { ...catalog.models[0]!, model_id: "other", provider: "deepseek" },
  ];

  it("keeps validated structured models of the connection's provider", () => {
    expect(eligibleModels(models, connection).map((m) => m.model_id)).toEqual([
      "gemini-3.8-flash",
      "budget",
    ]);
  });

  it("requires image input for image features only", () => {
    const vision = { ...action("shows.extract.vision"), input: "image" };
    expect(
      eligibleModels(models, connection, vision).map((m) => m.model_id),
    ).toEqual(["gemini-3.8-flash"]);
    expect(
      eligibleModels(models, connection, action("genres.eq.propose")).map(
        (m) => m.model_id,
      ),
    ).toEqual(["gemini-3.8-flash", "budget"]);
  });
});

describe("findConnection", () => {
  it("finds a connection by public or persistent id", () => {
    const snapshot = aiSnapshot();
    expect(findConnection(snapshot, "env:gemini")?.id).toBe("env:gemini");
    expect(findConnection(snapshot, ENV_GEMINI_PERSISTENT_ID)?.id).toBe(
      "env:gemini",
    );
    expect(findConnection(snapshot, "missing")).toBeUndefined();
  });
});

describe("initialDefaultChoice", () => {
  it("starts from the default model", () => {
    expect(initialDefaultChoice(migratedSnapshot())).toEqual({
      connectionId: STUDIO_ID,
      modelId: "gemini-3.8-flash",
      reasoning: PROVIDER_DEFAULT_REASONING,
    });
  });

  it("drops a default whose connection is not usable", () => {
    const snapshot = migratedSnapshot();
    snapshot.connections = snapshot.connections.map((connection) => ({
      ...connection,
      enabled: false,
    }));
    expect(initialDefaultChoice(snapshot)).toEqual({
      connectionId: "",
      modelId: "",
      reasoning: PROVIDER_DEFAULT_REASONING,
    });
  });

  it("starts from the server's provider and model before setup", () => {
    expect(initialDefaultChoice(aiSnapshot())).toEqual({
      connectionId: "env:gemini",
      modelId: "gemini-3.8-flash",
      reasoning: PROVIDER_DEFAULT_REASONING,
    });
  });

  it("starts empty when the server's connection is not usable", () => {
    const snapshot = aiSnapshot();
    snapshot.connections = snapshot.connections.map((connection) =>
      connection.id === "env:gemini"
        ? { ...connection, has_key: false }
        : connection,
    );
    expect(initialDefaultChoice(snapshot).connectionId).toBe("");
    expect(initialDefaultChoice(snapshot).modelId).toBe("");
  });
});

describe("initialFeatureChoice", () => {
  it("starts from the feature's current connection without a model", () => {
    expect(
      initialFeatureChoice(migratedSnapshot(), "genres.eq.propose"),
    ).toEqual({
      connectionId: STUDIO_ID,
      modelId: "",
      reasoning: PROVIDER_DEFAULT_REASONING,
    });
  });

  it("maps a persistent connection id to its public id", () => {
    const snapshot = migratedSnapshot();
    snapshot.profiles[0]!.versions[0]!.connection_id = ENV_GEMINI_PERSISTENT_ID;
    expect(
      initialFeatureChoice(snapshot, "genres.eq.propose").connectionId,
    ).toBe("env:gemini");
  });

  it("falls back to the default connection, then to none", () => {
    const snapshot = migratedSnapshot();
    snapshot.bindings = [];
    expect(
      initialFeatureChoice(snapshot, "genres.eq.propose").connectionId,
    ).toBe(STUDIO_ID);
    expect(initialFeatureChoice(aiSnapshot(), "genres.eq.propose")).toEqual({
      connectionId: "",
      modelId: "",
      reasoning: PROVIDER_DEFAULT_REASONING,
    });
  });
});

describe("savedProfileOptions", () => {
  it("offers each profile's current version and legacy snapshots of the same feature", () => {
    const snapshot = migratedSnapshot();
    const legacyId = "99999999-9999-4999-8999-999999999999";
    snapshot.profiles[0]!.versions.push({
      ...snapshot.profiles[0]!.versions[0]!,
      version: 2,
      model_id: "budget",
    });
    snapshot.profiles.push({
      id: legacyId,
      label: "Kept",
      current_version: 1,
      created_at: snapshot.profiles[0]!.created_at,
      versions: [
        {
          profile_id: legacyId,
          version: 1,
          connection_id: STUDIO_ID,
          model_id: "old",
          config: {
            kind: "legacy_snapshot",
            action_id: "shows.extract.vision",
            legacy_model: "gemini/old",
            legacy_options: {
              timeout_seconds: 90,
              max_tokens: 16000,
              image_detail: "default",
            },
          },
          fingerprint: "c".repeat(64),
          created_at: snapshot.profiles[0]!.created_at,
        },
      ],
    });

    const forText = savedProfileOptions(snapshot, "genres.eq.propose");
    expect(
      forText.map((option) => [option.profile.id, option.version.version]),
    ).toEqual([[PROFILE_ID, 1]]);
    const forVision = savedProfileOptions(snapshot, "shows.extract.vision");
    expect(forVision.map((option) => option.profile.label)).toEqual([
      "Poster",
      "Kept",
    ]);
  });
});

describe("assignmentSummary", () => {
  const actions = [
    { id: "shows.extract.vision", label: "Extract shows from image" },
    { id: "artwork.hero.analyze", label: "Analyze artist hero" },
    { id: "genres.eq.propose", label: "Propose genre EQ" },
  ];
  const outcome = (
    kind: AssignmentOutcome["outcome"],
    action_id: string = kind,
    enabled: boolean | null = true,
  ): AssignmentOutcome => ({
    action_id,
    outcome: kind,
    reason: null,
    adjustments: [],
    enabled,
  });

  it("counts the features that run the model and those kept", () => {
    expect(
      assignmentSummary(
        "m",
        [
          outcome("applied"),
          outcome("unchanged"),
          outcome("applied"),
          outcome("kept_current"),
        ],
        actions,
      ),
    ).toBe("m now runs 3 features. 1 kept their current model.");
  });

  it("counts the features turned off", () => {
    expect(
      assignmentSummary(
        "m",
        [
          outcome("applied"),
          outcome("turned_off", "a", false),
          outcome("turned_off", "b", false),
        ],
        actions,
      ),
    ).toBe("m now runs 1 feature. 2 turned off.");
  });

  it("counts only features that run and names the ones that stay off", () => {
    expect(
      assignmentSummary(
        "m",
        [
          outcome("applied", "genres.eq.propose"),
          outcome("applied", "shows.extract.vision", false),
          outcome("applied", "artwork.hero.analyze", false),
        ],
        actions,
      ),
    ).toBe(
      "m now runs 1 feature. Extract shows from image and Analyze artist hero stay off. Turn them on in Features.",
    );
    expect(
      assignmentSummary(
        "m",
        [
          outcome("applied", "genres.eq.propose"),
          outcome("unchanged", "shows.extract.vision", false),
          outcome("turned_off", "artwork.hero.analyze", false),
        ],
        actions,
      ),
    ).toBe(
      "m now runs 1 feature. 1 turned off. Extract shows from image stays off. Turn it on in Features.",
    );
  });

  it("counts the features that stay off when there are more than two", () => {
    expect(
      assignmentSummary(
        "m",
        [
          outcome("applied", "genres.eq.propose"),
          outcome("applied", "shows.extract.vision", false),
          outcome("applied", "artwork.hero.analyze", false),
          outcome("applied", "music_paths.refine", false),
        ],
        actions,
      ),
    ).toBe("m now runs 1 feature. 3 stay off. Turn them on in Features.");
  });

  it("omits the kept sentence and uses the singular for one feature", () => {
    expect(assignmentSummary("m", [outcome("applied")], actions)).toBe(
      "m now runs 1 feature.",
    );
  });
});

describe("final review fixes", () => {
  function withProfile(
    snapshot: Snapshot,
    id: string,
    overrides: Partial<Snapshot["profiles"][number]["versions"][number]>,
  ): Snapshot {
    const base = snapshot.profiles[0]!;
    snapshot.profiles.push({
      ...base,
      id,
      label: id,
      versions: [{ ...base.versions[0]!, profile_id: id, ...overrides }],
    });
    return snapshot;
  }

  it("budgets an environment connection bound through its persistent id", () => {
    const snapshot = withProfile(migratedSnapshot(), "env-profile", {
      connection_id: ENV_GEMINI_PERSISTENT_ID,
    });
    snapshot.connections = snapshot.connections.map((connection) =>
      connection.id === "env:gemini"
        ? { ...connection, daily_tokens: 250000 }
        : connection,
    );
    snapshot.bindings = snapshot.bindings.map((binding) =>
      binding.action_id === "genres.eq.propose"
        ? { ...binding, profile_id: "env-profile" }
        : binding,
    );

    expect(dailyTokenBudget(snapshot)).toBe(1250000);
  });

  it("summarises the bound models when the default is unavailable or unreadable", () => {
    for (const overrides of [
      { model_id: "stale-model", available: false },
      { model_id: "unknown", available: false },
    ]) {
      const snapshot = migratedSnapshot();
      snapshot.default_model = { ...snapshot.default_model!, ...overrides };
      expect(summaryModel(snapshot)).toBe("gemini-3.8-flash");
      snapshot.bindings = [];
      snapshot.legacy_actions = [
        { ...snapshot.legacy_actions[0]!, model_id: "server-model" },
      ];
      expect(summaryModel(snapshot)).toBe("server-model");
    }
  });

  it("does not count a feature turned off in server settings before setup", () => {
    const snapshot = aiSnapshot();
    snapshot.legacy_actions = snapshot.legacy_actions.map((action) =>
      action.action_id === "music_paths.refine"
        ? { ...action, legacy_enabled: false }
        : action,
    );

    expect(activeFeatureCount(snapshot)).toBe(3);
  });

  it("offers image features only models with a known image bound", () => {
    const connection = aiSnapshot().connections[0]!;
    const unbounded: Model = {
      ...catalog.models[0]!,
      model_id: "gemini-2.5-flash",
      image_token_bound: null,
    };
    const models = [...catalog.models, unbounded];
    const vision = { ...action("shows.extract.vision"), input: "image" };

    expect(
      eligibleModels(models, connection, vision).map((m) => m.model_id),
    ).toEqual(["gemini-3.8-flash"]);
    expect(
      eligibleModels(models, connection, action("genres.eq.propose")).map(
        (m) => m.model_id,
      ),
    ).toEqual(["gemini-3.8-flash", "budget", "gemini-2.5-flash"]);
  });

  it("offers image features only profiles with a known image bound", () => {
    const snapshot = withProfile(migratedSnapshot(), "Text only", {
      model_id: "gemini-2.5-flash",
      image_token_bound: null,
    });

    expect(
      savedProfileOptions(snapshot, "shows.extract.vision").map(
        (option) => option.profile.label,
      ),
    ).toEqual(["Poster"]);
    expect(
      savedProfileOptions(snapshot, "genres.eq.propose").map(
        (option) => option.profile.label,
      ),
    ).toEqual(["Poster", "Text only"]);
  });

  it("lists every connection that setup puts under limits, once", () => {
    const snapshot = aiSnapshot();
    const studio = snapshot.connections[0]!;
    const outcome = (
      action_id: string,
      kind: AssignmentOutcome["outcome"],
    ): AssignmentOutcome => ({
      action_id,
      outcome: kind,
      reason: null,
      adjustments: [],
    });

    expect(
      limitedConnections(snapshot, studio, [
        outcome("shows.extract.vision", "kept_legacy"),
        outcome("shows.extract.text", "applied"),
        outcome("genres.eq.propose", "applied"),
        outcome("music_paths.refine", "kept_legacy"),
      ]).map((connection) => connection.id),
    ).toEqual([STUDIO_ID, "env:gemini"]);

    const environment = findConnection(snapshot, "env:gemini")!;
    expect(
      limitedConnections(snapshot, environment, [
        outcome("shows.extract.vision", "kept_legacy"),
        outcome("shows.extract.text", "applied"),
      ]).map((connection) => connection.id),
    ).toEqual(["env:gemini"]);
  });
});
