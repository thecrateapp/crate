import {
  nativePlaybackEngine,
  isNativePlayerAvailable,
} from "@/lib/native-playback-engine";
import { GaplessWebEngine } from "@/lib/gapless-web-engine";
import type { PlaybackEngine } from "@/lib/playback-engine";

export function createPlaybackEngine(): PlaybackEngine {
  return isNativePlayerAvailable()
    ? nativePlaybackEngine
    : new GaplessWebEngine();
}
