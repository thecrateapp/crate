import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { syncDesktopMediaSession } from "@/lib/desktop-tray";
import {
  clearMediaAccessTickets,
  setMediaAccessTickets,
} from "@/lib/media-access";
import { getCurrentServerId } from "@/lib/server-store";

import type { Track } from "./player-types";
import { useMediaSession } from "./use-media-session";

const runtime = vi.hoisted(() => ({
  isNative: false,
  isIosBrowser: false,
  isTauriRuntime: false,
}));

vi.mock("@/lib/capacitor-runtime", () => ({
  get isNative() {
    return runtime.isNative;
  },
  get isIosBrowser() {
    return runtime.isIosBrowser;
  },
}));

vi.mock("@/lib/api", () => ({
  resolveMaybeApiAssetUrl: (value: string | undefined) => value ?? "",
}));

vi.mock("@/lib/desktop-tray", () => ({
  syncDesktopMediaSession: vi.fn(),
}));

vi.mock("@/lib/platform", () => ({
  get isTauriRuntime() {
    return runtime.isTauriRuntime;
  },
}));

vi.mock("@/lib/server-store", () => ({
  getCurrentServerId: vi.fn(),
}));

const TRACK_A: Track = {
  id: "track-a",
  title: "Track A",
  artist: "Artist",
  album: "Album",
};

const TRACK_B: Track = {
  ...TRACK_A,
  id: "track-b",
  title: "Track B",
};

const controls = {
  pause: vi.fn(),
  resume: vi.fn(),
  next: vi.fn(),
  prev: vi.fn(),
  seek: vi.fn(),
};

type MutableMediaSession = {
  metadata: MediaMetadata | null;
  playbackState: MediaSessionPlaybackState;
  setActionHandler: ReturnType<typeof vi.fn>;
  setPositionState: ReturnType<typeof vi.fn>;
};

let mediaSession: MutableMediaSession;
let originalMediaSession: PropertyDescriptor | undefined;
let originalMediaMetadata: PropertyDescriptor | undefined;

function renderSession(
  currentTrack: Track | undefined = TRACK_A,
  currentTime = 0,
  isPlaying = true,
) {
  return renderHook(
    ({
      track,
      time,
      playing,
    }: {
      track: Track | undefined;
      time: number;
      playing: boolean;
    }) =>
      useMediaSession({
        currentTrack: track,
        isPlaying: playing,
        currentTime: time,
        duration: 180,
        ...controls,
      }),
    {
      initialProps: {
        track: currentTrack,
        time: currentTime,
        playing: isPlaying,
      },
    },
  );
}

function getMediaSessionActionHandler(
  action: MediaSessionAction,
): MediaSessionActionHandler {
  const registration = mediaSession.setActionHandler.mock.calls.find(
    ([registeredAction]) => registeredAction === action,
  );
  expect(registration).toBeDefined();
  return registration?.[1] as MediaSessionActionHandler;
}

beforeEach(() => {
  runtime.isNative = false;
  runtime.isIosBrowser = false;
  runtime.isTauriRuntime = false;
  vi.clearAllMocks();
  mediaSession = {
    metadata: null,
    playbackState: "none",
    setActionHandler: vi.fn(),
    setPositionState: vi.fn(),
  };
  originalMediaSession = Object.getOwnPropertyDescriptor(
    navigator,
    "mediaSession",
  );
  originalMediaMetadata = Object.getOwnPropertyDescriptor(
    globalThis,
    "MediaMetadata",
  );
  Object.defineProperty(navigator, "mediaSession", {
    configurable: true,
    value: mediaSession,
  });
  Object.defineProperty(globalThis, "MediaMetadata", {
    configurable: true,
    value: class {
      constructor(public init: MediaMetadataInit) {}
    },
  });
});

afterEach(() => {
  if (originalMediaSession) {
    Object.defineProperty(navigator, "mediaSession", originalMediaSession);
  } else {
    Reflect.deleteProperty(navigator, "mediaSession");
  }
  if (originalMediaMetadata) {
    Object.defineProperty(globalThis, "MediaMetadata", originalMediaMetadata);
  } else {
    Reflect.deleteProperty(globalThis, "MediaMetadata");
  }
});

describe("useMediaSession", () => {
  it("keeps the desktop track identity through ticket and artwork updates", () => {
    runtime.isTauriRuntime = true;
    vi.mocked(getCurrentServerId).mockReturnValue("server-a");
    const { rerender, unmount } = renderSession();
    const latest = () => vi.mocked(syncDesktopMediaSession).mock.lastCall![0];
    const firstId = latest().mediaId;
    expect(firstId).toBeTruthy();

    act(() => {
      setMediaAccessTickets(
        [
          {
            audience: "artwork",
            path: "/api/artwork/other",
            ticket: "new-ticket",
            expires_at: "2099-01-01T00:00:00Z",
          },
        ],
        "server-a",
      );
    });
    expect(latest().mediaId).toBe(firstId);

    rerender({
      track: { ...TRACK_A, albumCover: "/new-cover" },
      time: 1,
      playing: true,
    });
    expect(latest()).toMatchObject({ mediaId: firstId, artwork: "/new-cover" });

    vi.mocked(getCurrentServerId).mockReturnValue("server-b");
    act(() => clearMediaAccessTickets());
    const secondServerId = latest().mediaId;
    expect(secondServerId).not.toBe(firstId);
    rerender({ track: { ...TRACK_A, id: TRACK_B.id }, time: 0, playing: true });
    expect(latest().mediaId).not.toBe(secondServerId);
    unmount();
  });

  it("offers seek and track skipping on non-iOS browsers", () => {
    renderSession();

    const actions = mediaSession.setActionHandler.mock.calls.map(
      ([action]) => action,
    );
    expect(actions).toEqual(
      expect.arrayContaining([
        "previoustrack",
        "nexttrack",
        "seekbackward",
        "seekforward",
      ]),
    );
  });

  it("clears seek actions on iOS so the lock screen shows track skipping", () => {
    runtime.isIosBrowser = true;
    renderSession();

    const calls = mediaSession.setActionHandler.mock.calls;
    expect(calls.map(([action]) => action)).toEqual(
      expect.arrayContaining(["previoustrack", "nexttrack"]),
    );
    const seekCalls = calls.filter(([action]) =>
      ["seekbackward", "seekforward"].includes(action as string),
    );
    expect(seekCalls.length).toBeGreaterThan(0);
    expect(seekCalls.every(([, handler]) => handler === null)).toBe(true);
  });

  it("registers the actions again once playback starts and on a new track", () => {
    const { rerender } = renderSession(TRACK_A, 0, false);
    const countNextTrack = () =>
      mediaSession.setActionHandler.mock.calls.filter(
        ([action, handler]) => action === "nexttrack" && handler !== null,
      ).length;
    const initial = countNextTrack();

    rerender({ track: TRACK_A, time: 0, playing: true });
    expect(countNextTrack()).toBe(initial + 1);

    rerender({ track: TRACK_B, time: 0, playing: true });
    expect(countNextTrack()).toBe(initial + 2);
  });

  it("registers the actions again when the page becomes visible", () => {
    renderSession();
    const before = mediaSession.setActionHandler.mock.calls.length;

    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("pageshow"));

    expect(mediaSession.setActionHandler.mock.calls.length).toBeGreaterThan(
      before,
    );
  });

  it("requests an immediate pause from the Web MediaSession handler", () => {
    renderSession();

    getMediaSessionActionHandler("pause")({ action: "pause" });

    expect(controls.pause).toHaveBeenCalledWith({ immediate: true });
  });

  it("synchronizes the Web MediaSession state inside the pause callback", () => {
    renderSession();
    expect(mediaSession.playbackState).toBe("playing");

    getMediaSessionActionHandler("pause")({ action: "pause" });

    expect(mediaSession.playbackState).toBe("paused");
  });

  it("reasserts playing when the active track changes", () => {
    const { rerender } = renderSession();
    expect(mediaSession.playbackState).toBe("playing");

    mediaSession.playbackState = "none";
    rerender({ track: TRACK_B, time: 0, playing: true });

    expect(mediaSession.playbackState).toBe("playing");
  });

  it("repairs browser playback state during position updates", () => {
    const { rerender } = renderSession();
    mediaSession.playbackState = "none";

    rerender({ track: TRACK_A, time: 1, playing: true });

    expect(mediaSession.playbackState).toBe("playing");
  });

  it("repairs playback state when position reporting is unsupported", () => {
    const { rerender } = renderSession();
    mediaSession.playbackState = "none";
    mediaSession.setPositionState.mockImplementation(() => {
      throw new Error("unsupported");
    });

    rerender({ track: TRACK_A, time: 2, playing: true });

    expect(mediaSession.playbackState).toBe("playing");
  });

  it("does not create a competing WebView media session in native shells", () => {
    runtime.isNative = true;

    renderSession();

    expect(mediaSession.metadata).toBeNull();
    expect(mediaSession.playbackState).toBe("none");
    expect(mediaSession.setActionHandler).not.toHaveBeenCalled();
    expect(mediaSession.setPositionState).not.toHaveBeenCalled();
  });

  it("restores metadata when Android Chrome acquires audio focus on play", () => {
    const { rerender } = renderSession(TRACK_A, 0, false);
    mediaSession.metadata = null;

    rerender({ track: TRACK_A, time: 0, playing: true });

    expect(mediaSession.metadata).not.toBeNull();
    expect(mediaSession.playbackState).toBe("playing");
  });
});
