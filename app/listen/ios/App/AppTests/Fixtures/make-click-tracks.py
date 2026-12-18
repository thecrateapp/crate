#!/usr/bin/env python3
"""Generates the synthetic tracks of the native deck spike.

Writes 44.1 kHz stereo WAV files and encodes each one as FLAC and AAC (afconvert) and as
MP3 320 (lame) into `generated/`, which git ignores.

- click-120 / click-126: 60 s, a 5 ms 3 kHz burst on every beat over a quiet 220 Hz bed.
- tone-a / tone-b: 6 s each of 220 Hz at -12 dBFS whose phase runs on from tone-a into
  tone-b, so any gap or extra padding at the seam is a discontinuity.
- two-tone: 6 s of 60 Hz plus 1 kHz, each at -12 dBFS, for the gain and low-shelf checks.
- tone-long: 20 s of the same 220 Hz tone, for the 8 s crossfade.
"""

import math
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path

RATE = 44_100
OUT = Path(__file__).resolve().parent / "generated"
BED = 0.05
CLICK = 0.8
LEVEL = 0.25


def write_wav(path: Path, samples: list[float]) -> None:
    frames = bytearray()
    for value in samples:
        pcm = max(-32767, min(32767, round(value * 32767)))
        frames += struct.pack("<hh", pcm, pcm)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(bytes(frames))


def click_track(bpm: float, seconds: float) -> list[float]:
    total = int(seconds * RATE)
    samples = [BED * math.sin(2 * math.pi * 220 * n / RATE) for n in range(total)]
    burst = int(0.005 * RATE)
    beat = 60.0 / bpm
    k = 0
    while (start := round(k * beat * RATE)) + burst < total:
        for i in range(burst):
            window = 0.5 - 0.5 * math.cos(2 * math.pi * i / (burst - 1))
            samples[start + i] += CLICK * window * math.sin(2 * math.pi * 3000 * i / RATE)
        k += 1
    return samples


def tone(start: int, count: int) -> list[float]:
    return [LEVEL * math.sin(2 * math.pi * 220 * (start + n) / RATE) for n in range(count)]


def two_tone(seconds: float) -> list[float]:
    return [
        LEVEL * math.sin(2 * math.pi * 60 * n / RATE)
        + LEVEL * math.sin(2 * math.pi * 1000 * n / RATE)
        for n in range(int(seconds * RATE))
    ]


def encode(wav: Path) -> None:
    stem = wav.with_suffix("")
    subprocess.run(
        ["afconvert", "-f", "flac", "-d", "flac", str(wav), f"{stem}.flac"], check=True
    )
    subprocess.run(
        ["afconvert", "-f", "m4af", "-d", "aac", "-b", "192000", str(wav), f"{stem}.m4a"],
        check=True,
    )
    subprocess.run(
        ["lame", "--quiet", "-b", "320", "--cbr", str(wav), f"{stem}.mp3"], check=True
    )


def main() -> int:
    if shutil.which("lame") is None:
        print("lame is required: brew install lame", file=sys.stderr)
        return 1
    OUT.mkdir(exist_ok=True)
    tracks = {
        "click-120": click_track(120, 60),
        "click-126": click_track(126, 60),
        "tone-a": tone(0, 6 * RATE),
        "tone-b": tone(6 * RATE, 6 * RATE),
        "two-tone": two_tone(6),
        "tone-long": tone(0, 20 * RATE),
    }
    for name, samples in tracks.items():
        wav = OUT / f"{name}.wav"
        write_wav(wav, samples)
        encode(wav)
        wav.unlink()
        print(f"wrote {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
