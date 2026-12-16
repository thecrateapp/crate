import { canUseWebAudioEffects } from "@/lib/mobile-audio-mode";
import {
  isNativePlayerAvailable,
  useNativeCapabilities,
} from "@/lib/native-playback-runtime";

/**
 * Whether this runtime can apply an equalizer: Web Audio where it is allowed,
 * or the native engine when it reports EQ support. The single gate for every
 * player surface (bar, extended and fullscreen) so they never disagree.
 */
export function isEqualizerRuntimeAvailable(nativeEq: boolean): boolean {
  return canUseWebAudioEffects || (isNativePlayerAvailable() && nativeEq);
}

export function useEqualizerRuntimeAvailable(): boolean {
  return isEqualizerRuntimeAvailable(useNativeCapabilities().eq);
}
