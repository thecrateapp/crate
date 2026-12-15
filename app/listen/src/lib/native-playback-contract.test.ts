import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import fixtures from "@/lib/native-playback-contract.fixtures.json";
import type {
  IosNativePlaybackMethodName,
  NativePlaybackCapabilities,
  NativePlaybackMethodName,
  NativeQueueTrack,
} from "@/lib/native-playback-plugin";
import type {
  EngineAppendedTrack,
  EngineEqChangedEvent,
  EngineErrorEvent,
  EngineEventMap,
  EngineEventName,
  EngineMixState,
  EnginePositionEvent,
  EngineState,
  EngineTrack,
  EngineTransitionCancelledEvent,
  EngineTransitionEvent,
  EngineTransitionPlan,
} from "@/lib/playback-engine";

const plugin = vi.hoisted(() => ({
  getState: vi.fn(),
  getQueue: vi.fn(),
  drainEvents: vi.fn(),
  getDurableEvents: vi.fn(),
  ackEvents: vi.fn(),
  setContinuation: vi.fn(),
  getAppendedTracks: vi.fn(),
  appendTracks: vi.fn(),
  insertTrack: vi.fn(),
  removeTrack: vi.fn(),
  reorderTrack: vi.fn(),
  seekTo: vi.fn(),
  jumpTo: vi.fn(),
  setRepeat: vi.fn(),
  setVolume: vi.fn(),
  setPlaybackRate: vi.fn(),
  setEq: vi.fn(),
  addListener: vi.fn().mockResolvedValue({ remove: vi.fn() }),
}));
vi.mock("@capacitor/core", () => ({ registerPlugin: () => plugin }));
vi.mock("@/lib/capacitor-runtime", () => ({ isAndroidNative: true }));
vi.mock("@/lib/playback-continuation", () => ({
  getPlaybackContinuationToken: vi.fn(),
  invalidatePlaybackContinuationToken: vi.fn(),
}));

type Kind = "string" | "number" | "boolean" | "object" | "array" | "null";
type Field = {
  kinds: readonly Kind[];
  required?: boolean;
  values?: readonly (string | number)[];
};
// Keyed by every property of the TypeScript type: a field added to the type
// without a spec here, or a spec for a field the type lacks, fails typecheck.
type Spec<T> = { [K in keyof Required<T>]: Field };

const req = (...kinds: Kind[]): Field => ({ kinds, required: true });
const opt = (...kinds: Kind[]): Field => ({ kinds });
const oneOf = (values: readonly string[], required = true): Field => ({
  kinds: ["string"],
  required,
  values,
});

const metadata = {
  nativeSequence: opt("number"),
  nativeTimeMs: opt("number"),
};

const mixStateSpec: Spec<EngineMixState> = {
  revision: req("string"),
  executionId: req("number"),
  mode: oneOf(["gapless", "crossfade", "beatmatch"]),
  phase: oneOf(["idle", "mixing"]),
  bassHandoff: req("boolean"),
  outgoingTrackId: opt("string"),
  incomingTrackId: opt("string"),
  durationMs: opt("number"),
};

const stateSpec: Spec<EngineState> = {
  ...metadata,
  revision: req("string"),
  playbackState: oneOf([
    "idle",
    "buffering",
    "ready",
    "playing",
    "paused",
    "ended",
  ]),
  isPlaying: req("boolean"),
  index: req("number"),
  positionMs: req("number"),
  durationMs: req("number"),
  queueSize: req("number"),
  crossfadeMs: req("number"),
  eqEnabled: req("boolean"),
  mixState: opt("object", "null"),
};

const positionSpec: Spec<EnginePositionEvent> = {
  ...metadata,
  revision: req("string"),
  trackId: opt("string"),
  index: req("number"),
  positionMs: req("number"),
  durationMs: req("number"),
  isPlaying: req("boolean"),
};

const transitionSpec: Spec<EngineTransitionEvent> = {
  ...metadata,
  revision: req("string"),
  type: oneOf(["gapless", "crossfade", "manual-skip", "seek"]),
  executionId: opt("number"),
  outgoingTrackId: opt("string"),
  incomingTrackId: opt("string"),
  outgoingIndex: opt("number"),
  incomingIndex: opt("number"),
  durationMs: opt("number"),
  startedAtNativeMs: opt("number"),
  progress: opt("number"),
  outgoingVolume: opt("number"),
  incomingVolume: opt("number"),
  finalIndex: opt("number"),
};

const transitionCancelledSpec: Spec<EngineTransitionCancelledEvent> = {
  ...metadata,
  revision: req("string"),
  executionId: opt("number"),
  reason: req("string"),
  afterHandoff: req("boolean"),
};

const errorSpec: Spec<EngineErrorEvent> = {
  ...metadata,
  revision: req("string"),
  code: opt("number"),
  message: req("string"),
  trackId: opt("string"),
  index: opt("number"),
  url: opt("string"),
  cause: opt("string"),
  causeMessage: opt("string"),
  httpStatus: opt("number"),
  networkRecoverable: opt("boolean"),
};

const eqChangedSpec: Spec<EngineEqChangedEvent> = {
  ...metadata,
  revision: req("string"),
  enabled: req("boolean"),
  applied: req("boolean"),
  trackId: req("string"),
  source: oneOf(["track", "global"]),
  audioSessionId: opt("number"),
  gains: req("array"),
};

const eventSpecs: { [K in EngineEventName]: Spec<EngineEventMap[K]> } = {
  ready: stateSpec,
  stateChanged: stateSpec,
  mixStateChanged: {
    ...metadata,
    revision: req("string"),
    mixState: req("object", "null"),
  },
  positionChanged: positionSpec,
  playEventCheckpoint: { ...positionSpec, checkpointMs: opt("number") },
  trackChanged: { ...positionSpec, reason: opt("string") },
  transitionStarted: transitionSpec,
  transitionProgress: transitionSpec,
  transitionEnded: transitionSpec,
  transitionCancelled: transitionCancelledSpec,
  bufferingChanged: {
    ...metadata,
    revision: req("string"),
    isBuffering: req("boolean"),
  },
  queueEnded: { ...metadata, revision: req("string") },
  nearQueueEnd: {
    ...metadata,
    revision: req("string"),
    remainingTracks: req("number"),
  },
  resumeAuthorizationRequired: {
    ...metadata,
    revision: req("string"),
    index: req("number"),
    positionMs: req("number"),
    playWhenReady: req("boolean"),
  },
  error: errorSpec,
  continuationAuthorizationRequired: { ...metadata, revision: req("string") },
  crossfadeChanged: {
    ...metadata,
    revision: req("string"),
    crossfadeMs: req("number"),
  },
  eqChanged: eqChangedSpec,
};

const trackSpec: Spec<EngineTrack> = {
  id: req("string"),
  url: req("string"),
  authorization: opt("string"),
  artworkAuthorization: opt("string"),
  title: req("string"),
  artist: req("string"),
  album: opt("string"),
  artwork: opt("string"),
  durationMs: opt("number"),
  storageId: opt("string"),
  entityUid: opt("string"),
  sourcePath: opt("string"),
  offlineUrl: opt("string"),
  eqGains: opt("array"),
};

const transitionPlanSpec: Spec<EngineTransitionPlan> = {
  plannerVersion: req("number"),
  outgoingTrackId: req("string"),
  incomingTrackId: req("string"),
  mode: oneOf(["gapless", "adaptive", "beatmatch"]),
  durationMs: req("number"),
  outgoingCueMs: opt("number"),
  incomingCueMs: opt("number"),
  incomingTempoRatio: opt("number"),
  beatPhaseOffsetMs: opt("number"),
  handoffProgress: req("number"),
  outgoingGainDb: req("number"),
  incomingGainDb: req("number"),
  curve: oneOf(["equal-power", "dj-blend"]),
  bassHandoff: oneOf(["none", "balanced"]),
  confidence: req("number"),
  fallbackReason: opt("string"),
};

const queueTrackSpec: Spec<NativeQueueTrack> = {
  id: req("string"),
  entityUid: opt("string"),
  title: opt("string"),
  artist: opt("string"),
  album: opt("string"),
  artwork: opt("string"),
  durationMs: opt("number"),
};

const appendedTrackSpec: Spec<EngineAppendedTrack> = {
  sequence: req("number"),
  id: req("string"),
  entityUid: req("string"),
  durationMs: req("number"),
  source: req("object"),
};

const capabilitiesSpec: Spec<NativePlaybackCapabilities> = {
  platform: oneOf(["android", "ios"]),
  contractVersion: req("number"),
  crossfade: req("boolean"),
  eq: req("boolean"),
  beatmatch: req("boolean"),
  bassHandoff: req("boolean"),
  streamCache: req("boolean"),
  nativePlayReporting: req("boolean"),
};

const METHODS = {
  checkPermissions: true,
  requestPermissions: true,
  getCapabilities: true,
  getState: true,
  getQueue: true,
  drainEvents: true,
  getDurableEvents: true,
  ackEvents: true,
  setQueue: true,
  setTransitionPlans: true,
  setContinuation: true,
  getAppendedTracks: true,
  appendTracks: true,
  insertTrack: true,
  removeTrack: true,
  reorderTrack: true,
  play: true,
  pause: true,
  stop: true,
  seekTo: true,
  jumpTo: true,
  next: true,
  previous: true,
  setRepeat: true,
  setCrossfadeMs: true,
  setVolume: true,
  setPlaybackRate: true,
  setEq: true,
} satisfies Record<NativePlaybackMethodName, true>;

const STATE_METHODS: readonly NativePlaybackMethodName[] = [
  "getState",
  "setQueue",
  "appendTracks",
  "insertTrack",
  "removeTrack",
  "reorderTrack",
  "play",
  "pause",
  "stop",
  "seekTo",
  "jumpTo",
  "next",
  "previous",
  "setRepeat",
  "setCrossfadeMs",
  "setVolume",
  "setPlaybackRate",
  "setEq",
];

type MethodFixture = { requests: unknown[]; response: unknown };
const methods = fixtures.methods as Record<string, MethodFixture>;
const events = fixtures.events as Record<string, unknown>;

function kindOf(value: unknown): Kind {
  if (value === null) return "null";
  if (Array.isArray(value)) return "array";
  return typeof value as Kind;
}

function shapeErrors(value: unknown, spec: Record<string, Field>): string[] {
  if (kindOf(value) !== "object")
    return [`expected object, got ${kindOf(value)}`];
  const record = value as Record<string, unknown>;
  const errors: string[] = [];
  for (const [key, field] of Object.entries(spec)) {
    if (!(key in record)) {
      if (field.required) errors.push(`missing ${key}`);
      continue;
    }
    const fieldValue = record[key];
    if (!field.kinds.includes(kindOf(fieldValue))) {
      errors.push(`${key} is ${kindOf(fieldValue)}`);
    } else if (
      field.values &&
      !field.values.includes(fieldValue as string | number)
    ) {
      errors.push(`${key} has unknown value ${String(fieldValue)}`);
    }
  }
  for (const key of Object.keys(record)) {
    if (!(key in spec)) errors.push(`unknown field ${key}`);
  }
  return errors;
}

function request(method: NativePlaybackMethodName, index = 0) {
  return methods[method]!.requests[index] as Record<string, unknown>;
}

function response(method: NativePlaybackMethodName) {
  return methods[method]!.response;
}

describe("native playback contract fixtures", () => {
  it("cover every plugin method", () => {
    expect(Object.keys(methods).sort()).toEqual(Object.keys(METHODS).sort());
    for (const [name, fixture] of Object.entries(methods)) {
      expect(fixture.requests.length, name).toBeGreaterThan(0);
    }
  });

  it("cover the methods only the iOS plugin implements", () => {
    const iosMethods = fixtures.iosMethods as Record<
      IosNativePlaybackMethodName,
      MethodFixture
    >;
    expect(Object.keys(iosMethods).sort()).toEqual([
      "getCurrentRoute",
      "showOutputPicker",
    ]);
    const picker = iosMethods.showOutputPicker;
    expect(
      shapeErrors(picker.requests[0], {
        accessibilityLabel: { kinds: ["string"] },
      }),
    ).toEqual([]);
    expect(
      shapeErrors(picker.response, {
        shown: { kinds: ["boolean"], required: true },
      }),
    ).toEqual([]);
    const route = (iosMethods.getCurrentRoute.response as { route: unknown })
      .route;
    expect(
      shapeErrors(route, {
        id: { kinds: ["string"], required: true },
        name: { kinds: ["string"], required: true },
        type: { kinds: ["string"], required: true },
        platform: { kinds: ["string"], required: true },
      }),
    ).toEqual([]);
  });

  it("cover every engine event with a payload of its type", () => {
    expect(Object.keys(events).sort()).toEqual(Object.keys(eventSpecs).sort());
    for (const [name, spec] of Object.entries(eventSpecs)) {
      expect(shapeErrors(events[name], spec), name).toEqual([]);
    }
    const mixChanged = events.mixStateChanged as { mixState: unknown };
    expect(shapeErrors(mixChanged.mixState, mixStateSpec)).toEqual([]);
  });

  it("report capabilities of the contract version", () => {
    expect(shapeErrors(response("getCapabilities"), capabilitiesSpec)).toEqual(
      [],
    );
    expect(
      (response("getCapabilities") as NativePlaybackCapabilities)
        .contractVersion,
    ).toBe(fixtures.contractVersion);
  });

  it("describe engine states in every state response", () => {
    for (const method of STATE_METHODS) {
      expect(shapeErrors(response(method), stateSpec), method).toEqual([]);
    }
    const setEq = response("setEq") as { mixState: unknown };
    expect(shapeErrors(setEq.mixState, mixStateSpec)).toEqual([]);
  });

  it("send queues, tracks and plans of the engine types", () => {
    const queue = request("setQueue");
    const { tracks, transitionPlans, ...rest } = queue as {
      tracks: unknown[];
      transitionPlans: unknown[];
    };
    expect(Object.keys(rest).sort()).toEqual(
      [
        "autoplay",
        "crossfadeMs",
        "currentIndex",
        "positionMs",
        "repeat",
        "revision",
        "volume",
      ].sort(),
    );
    const allTracks = [
      ...tracks,
      ...(request("appendTracks").tracks as unknown[]),
      request("insertTrack").track,
    ];
    for (const track of allTracks) {
      expect(shapeErrors(track, trackSpec)).toEqual([]);
    }
    const plans = [
      ...transitionPlans,
      ...(request("setTransitionPlans").transitionPlans as unknown[]),
    ];
    for (const plan of plans) {
      expect(shapeErrors(plan, transitionPlanSpec)).toEqual([]);
    }
  });

  it("list native-owned and appended tracks of their types", () => {
    const queue = response("getQueue") as Record<string, unknown> & {
      tracks: unknown[];
    };
    const { tracks, appendedSequence, ...state } = queue;
    expect(shapeErrors(state, stateSpec)).toEqual([]);
    expect(typeof appendedSequence).toBe("number");
    for (const track of tracks) {
      expect(shapeErrors(track, queueTrackSpec)).toEqual([]);
    }
    const appended = response("getAppendedTracks") as { tracks: unknown[] };
    for (const track of appended.tracks) {
      expect(shapeErrors(track, appendedTrackSpec)).toEqual([]);
    }
  });

  it("wrap drained and durable events in typed envelopes", () => {
    for (const method of ["drainEvents", "getDurableEvents"] as const) {
      const { events: envelopes } = response(method) as {
        events: Array<{ event: EngineEventName; payload: unknown }>;
      };
      for (const envelope of envelopes) {
        expect(Object.keys(envelope).sort()).toEqual(["event", "payload"]);
        expect(
          shapeErrors(envelope.payload, eventSpecs[envelope.event]),
          envelope.event,
        ).toEqual([]);
      }
    }
  });
});

describe("native playback client against the fixtures", () => {
  beforeEach(() => {
    vi.resetModules();
    plugin.getState.mockResolvedValue(response("getState"));
    for (const method of STATE_METHODS) {
      const mock = (plugin as Record<string, ReturnType<typeof vi.fn>>)[method];
      if (method !== "getState") mock?.mockResolvedValue(response(method));
    }
    plugin.setContinuation.mockResolvedValue(undefined);
    plugin.ackEvents.mockResolvedValue(undefined);
  });

  afterEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
  });

  async function engine() {
    const module = await import("@/lib/native-playback-engine");
    const instance = module.nativePlaybackEngine;
    instance.adoptPersistedQueueRevision("queue-rev-1");
    return instance;
  }

  it("sends transport and settings requests as the fixtures describe", async () => {
    const native = await engine();
    await native.seekTo(60000);
    await native.jumpTo(2, true);
    await native.setRepeat("all");
    await native.setVolume(0.5);
    await native.setPlaybackRate(1.25);

    expect(plugin.seekTo).toHaveBeenCalledWith(request("seekTo"));
    expect(plugin.jumpTo).toHaveBeenCalledWith(request("jumpTo"));
    expect(plugin.setRepeat).toHaveBeenCalledWith(request("setRepeat"));
    expect(plugin.setVolume).toHaveBeenCalledWith(request("setVolume"));
    expect(plugin.setPlaybackRate).toHaveBeenCalledWith(
      request("setPlaybackRate"),
    );
  });

  it("sends EQ requests as the fixtures describe", async () => {
    const native = await engine();
    const enabled = request("setEq") as {
      enabled: boolean;
      gains: number[];
      rampMs: number;
    };
    await native.setEq(enabled.enabled, enabled.gains, enabled.rampMs);
    localStorage.setItem("crate-native-player-eq-enabled", "false");
    await native.setEq(true, enabled.gains, enabled.rampMs);

    expect(plugin.setEq).toHaveBeenNthCalledWith(1, request("setEq", 0));
    expect(plugin.setEq).toHaveBeenNthCalledWith(2, request("setEq", 1));
  });

  it("sends queue edits as the fixtures describe", async () => {
    const native = await engine();
    const append = request("appendTracks") as { tracks: EngineTrack[] };
    const insert = request("insertTrack") as {
      index: number;
      track: EngineTrack;
    };
    await native.appendTracks(append.tracks);
    await native.insertTrack(insert.index, insert.track);
    await native.removeTrack(1);
    await native.reorderTrack(2, 1);
    await native.acknowledgeEvents(44);

    expect(plugin.appendTracks).toHaveBeenCalledWith(append);
    expect(plugin.insertTrack).toHaveBeenCalledWith(insert);
    expect(plugin.removeTrack).toHaveBeenCalledWith(request("removeTrack"));
    expect(plugin.reorderTrack).toHaveBeenCalledWith(request("reorderTrack"));
    expect(plugin.ackEvents).toHaveBeenCalledWith(request("ackEvents"));
  });

  it("reads event, queue and appended-track responses", async () => {
    const native = await engine();
    plugin.drainEvents.mockResolvedValue(response("drainEvents"));
    plugin.getDurableEvents.mockResolvedValue(response("getDurableEvents"));
    plugin.getQueue.mockResolvedValue(response("getQueue"));
    plugin.getAppendedTracks.mockResolvedValue(response("getAppendedTracks"));

    expect(await native.drainEvents()).toEqual(
      (response("drainEvents") as { events: unknown[] }).events,
    );
    expect(await native.getDurableEvents()).toEqual(
      (response("getDurableEvents") as { events: unknown[] }).events,
    );
    const owned = await native.getNativeOwnedQueueSnapshot();
    expect(owned?.tracks).toEqual(
      (response("getQueue") as { tracks: unknown[] }).tracks,
    );
    expect(owned?.appendedSequence).toBe(3);
    expect(await native.takeAppendedTracks()).toEqual(
      (response("getAppendedTracks") as { tracks: unknown[] }).tracks,
    );
    expect(plugin.getAppendedTracks).toHaveBeenCalledWith({
      revision: "queue-rev-1",
      afterSequence: 0,
    });
  });
});
