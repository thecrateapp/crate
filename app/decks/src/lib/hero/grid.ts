// The beat grid of a demo, estimated once when it is packaged: Decks' export
// has no beats yet. The outgoing deck's beats are the phase, at its tempo,
// where the onsets of the overlap gather; the downbeat is the beat nearest the
// mix start.

export interface DemoGrid {
  periodS: number;
  downbeatS: number;
}

export function estimateGrid(
  peaks: readonly number[],
  rateHz: number,
  bpm: number,
  fromS: number,
  toS: number,
): DemoGrid {
  const periodS = 60 / bpm;
  let best = 0;
  let bestScore = -1;
  for (let phase = 0; phase < periodS; phase += 0.005) {
    let score = 0;
    for (let t = phase + Math.ceil((fromS - phase) / periodS) * periodS; t < toS; t += periodS) {
      const at = Math.round(t * rateHz);
      for (let k = -2; k <= 2; k++) {
        const rise = (peaks[at + k] ?? 0) - (peaks[at + k - 3] ?? 0);
        score += Math.max(0, rise) * (1 - Math.abs(k) / 4);
      }
    }
    if (score > bestScore) {
      bestScore = score;
      best = phase;
    }
  }
  return { periodS, downbeatS: best + Math.round((fromS - best) / periodS) * periodS };
}
