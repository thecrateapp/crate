// The shapes of a Smart Mix transition as crate::curves computes them
// (src/crate/smartmix/curves.cpp at the pinned commit), to draw the figure.

export const DJ_BLEND_ENTRY = 0.3;
export const DJ_BLEND_EXIT = 0.7;
export const BASS_CUT_DB = -24;
export const BASS_SWAP_FRACTION = 0.125;

const unit = (value: number) => Math.min(1, Math.max(0, value));
const smoothstep = (value: number) => unit(value) ** 2 * (3 - 2 * unit(value));

export function equalPower(crossfade: number): { outgoing: number; incoming: number } {
  const x = unit(crossfade);
  return { outgoing: x >= 1 ? 0 : Math.cos((x * Math.PI) / 2), incoming: Math.sin((x * Math.PI) / 2) };
}

export function djBlend(progress: number): number {
  const p = unit(progress);
  if (p <= DJ_BLEND_ENTRY) return 0.5 * smoothstep(p / DJ_BLEND_ENTRY);
  if (p < DJ_BLEND_EXIT) return 0.5;
  return 0.5 + 0.5 * smoothstep((p - DJ_BLEND_EXIT) / (1 - DJ_BLEND_EXIT));
}

export function swapProgress(progress: number, centre: number): number {
  const middle = Math.min(1 - BASS_SWAP_FRACTION / 2, Math.max(BASS_SWAP_FRACTION / 2, centre));
  const position = (progress - (middle - BASS_SWAP_FRACTION / 2)) / BASS_SWAP_FRACTION;
  if (position >= 1) return 1;
  return position > 0 ? 0.5 - 0.5 * Math.cos(Math.PI * position) : 0;
}

export function bassCutDb(role: "outgoing" | "incoming", progress: number, handoff: number): number {
  const swapped = swapProgress(progress, handoff);
  return BASS_CUT_DB * (role === "incoming" ? 1 - swapped : swapped);
}
