import { describe, expect, it } from "vitest";

import type { NativePlaybackCapabilities } from "@/lib/native-playback-plugin";
import {
  selectNativeSmartMixCapabilities,
  type SmartMixServerCapabilities,
} from "@/lib/native-smart-mix-capabilities";

const everything = {
  contractVersion: 1,
  crossfade: true,
  eq: true,
  beatmatch: true,
  bassHandoff: true,
  streamCache: true,
  nativePlayReporting: true,
};
const ANDROID: NativePlaybackCapabilities = {
  platform: "android",
  ...everything,
};
const IOS_FULL: NativePlaybackCapabilities = { platform: "ios", ...everything };
const IOS_NOTHING: NativePlaybackCapabilities = {
  platform: "ios",
  contractVersion: 1,
  crossfade: false,
  eq: false,
  beatmatch: false,
  bassHandoff: false,
  streamCache: false,
  nativePlayReporting: false,
};

const server: SmartMixServerCapabilities = {
  available: true,
  planner_version: "smart-mix-v3",
  planner_versions: ["smart-mix-v3"],
  listen_planner_version: "smart-mix-v3",
  android_native_crossfade: true,
  android_beatmatch: true,
  android_bass_handoff: true,
  android_long_beatmatch: true,
  native_beatmatch: true,
  native_bass_handoff: true,
  ios_beatmatch: false,
};

describe("selectNativeSmartMixCapabilities", () => {
  it("prefers the platform-neutral flags on Android", () => {
    const selected = selectNativeSmartMixCapabilities(
      { ...server, native_beatmatch: false, native_bass_handoff: false },
      ANDROID,
    );

    expect(selected).toMatchObject({
      available: true,
      plannerVersion: "smart-mix-v3",
      plannerVersions: ["smart-mix-v3"],
      listenPlannerVersion: "smart-mix-v3",
      nativeCrossfade: true,
      nativeBeatmatch: false,
      nativeBassHandoff: false,
      nativeLongBeatmatch: true,
    });
  });

  it("falls back to the android_* flags from older servers", () => {
    const older: SmartMixServerCapabilities = {
      available: true,
      planner_version: "smart-mix-v3",
      android_native_crossfade: true,
      android_beatmatch: true,
      android_bass_handoff: true,
    };

    expect(selectNativeSmartMixCapabilities(older, ANDROID)).toMatchObject({
      nativeBeatmatch: true,
      nativeBassHandoff: true,
    });
  });

  it("ignores ios_beatmatch on Android", () => {
    expect(
      selectNativeSmartMixCapabilities(
        { ...server, ios_beatmatch: true, native_beatmatch: false },
        ANDROID,
      ).nativeBeatmatch,
    ).toBe(false);
  });

  it("needs ios_beatmatch for beatmatch, bass handoff and long mixes on iOS", () => {
    expect(selectNativeSmartMixCapabilities(server, IOS_FULL)).toMatchObject({
      nativeCrossfade: true,
      nativeBeatmatch: false,
      nativeBassHandoff: false,
      nativeLongBeatmatch: false,
    });
    expect(
      selectNativeSmartMixCapabilities(
        { ...server, ios_beatmatch: true },
        IOS_FULL,
      ),
    ).toMatchObject({
      nativeBeatmatch: true,
      nativeBassHandoff: true,
      nativeLongBeatmatch: true,
    });
  });

  it("turns on only crossfade with an iOS engine that mixes without tempo", () => {
    const crossfadeOnly = { ...IOS_NOTHING, crossfade: true };

    expect(
      selectNativeSmartMixCapabilities(
        { ...server, ios_beatmatch: true },
        crossfadeOnly,
      ),
    ).toMatchObject({
      available: true,
      nativeCrossfade: true,
      nativeBeatmatch: false,
      nativeBassHandoff: false,
      nativeLongBeatmatch: false,
    });
    expect(
      selectNativeSmartMixCapabilities(
        { ...server, android_native_crossfade: false },
        crossfadeOnly,
      ).nativeCrossfade,
    ).toBe(false);
  });

  it("keeps every mode off while the iOS engine supports none", () => {
    expect(
      selectNativeSmartMixCapabilities(
        { ...server, ios_beatmatch: true },
        IOS_NOTHING,
      ),
    ).toMatchObject({
      available: true,
      nativeCrossfade: false,
      nativeBeatmatch: false,
      nativeBassHandoff: false,
      nativeLongBeatmatch: false,
    });
  });
});
