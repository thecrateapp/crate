import {
  nativePlaybackEngine,
  shouldUseNativePlayer,
} from "@/lib/native-playback-engine";
import { GaplessWebEngine } from "@/lib/gapless-web-engine";
import type { PlaybackEngine } from "@/lib/playback-engine";

export function createPlaybackEngine(): PlaybackEngine {
  return shouldUseNativePlayer()
    ? nativePlaybackEngine
    : new GaplessWebEngine();
}
