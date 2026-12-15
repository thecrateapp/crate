import { isAndroidRuntime, isIosRuntime } from "@/lib/capacitor-runtime";
import { clearRetiredMobileEnhancedAudioPreference } from "@/lib/player-playback-prefs";

clearRetiredMobileEnhancedAudioPreference();

/**
 * iOS and Android always play through the stable pipeline: HTML5 audio (or
 * the native engine) with Web Audio off. Nothing stored can turn it back on.
 */
export const isMobileAudioRuntime = isAndroidRuntime || isIosRuntime;
export const stableMobileAudioPipeline = isMobileAudioRuntime;
export const canUseWebAudioEffects = !isMobileAudioRuntime;
