"""Grades photos into the sites' backdrops, with the record shop's tone and duotone.

    python app/web/scripts/grade_backdrops.py --sources <dir with the originals>

Each photo takes the luminance distribution of the shop backdrop, is shaded where
the pages write over it, and is recoloured through the shop's own
shadow-to-highlight ramp. The originals are not committed; a source is
`<name>.jpg` for each name in SCENES.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

BACKDROPS = Path(__file__).resolve().parent.parent / "public" / "backdrop"
LANDSCAPE = ((1920, 1080), (1280, 720))
PORTRAIT = ((1080, 1920), (720, 1280))
QUALITY = 80

# The shop leaves its middle dark, which is where the pages put their hero. Other
# photos get the same room: an ellipse as (centre y, radius x, radius y) in
# shares of the frame, for landscape and portrait.
WELL_LANDSCAPE = (0.55, 0.40, 0.50)
WELL_PORTRAIT = (0.60, 0.85, 0.50)
WELL_DEPTH = 0.58
# Highlights above the knee are flattened so none of them outshines the copy.
KNEE, SLOPE = 70, 0.5
# Share of the height shaded behind the navigation bar, and how much.
BAR, BAR_DEPTH = 0.16, 0.5

# Colour of shop-1920.jpg at each luminance: (luminance, (r, g, b)).
RAMP = (
    (0, (0, 0, 0)),
    (7, (7, 7, 7)),
    (9, (9, 9, 9)),
    (12, (11, 12, 14)),
    (16, (12, 17, 20)),
    (27, (19, 29, 33)),
    (48, (30, 52, 60)),
    (84, (60, 90, 93)),
    (129, (107, 135, 129)),
    (162, (137, 170, 162)),
    (255, (214, 240, 232)),
)


@dataclass(frozen=True)
class Scene:
    """Where each crop looks, as fractions of the source."""

    name: str
    landscape: tuple[float, float] = (0.5, 0.5)
    portrait: tuple[float, float] = (0.5, 0.5)
    # How far the tones follow the shop's: 1 is its exact distribution.
    match: float = 0.86


# decks.cratemusic.app. cratemusic.app keeps the shop itself.
SCENES = (Scene("mixer", landscape=(0.5, 0.57)),)


def crop_box(
    size: tuple[int, int], target: tuple[int, int], focus: tuple[float, float]
) -> tuple[int, int, int, int]:
    """The largest box of the target's shape, centred on the focus and kept inside."""
    width, height = size
    shape = target[0] / target[1]
    if width / height > shape:
        box_width, box_height = round(height * shape), height
    else:
        box_width, box_height = width, round(width / shape)
    left = min(max(round(width * focus[0] - box_width / 2), 0), width - box_width)
    top = min(max(round(height * focus[1] - box_height / 2), 0), height - box_height)
    return left, top, left + box_width, top + box_height


def luminance(image: Image.Image) -> np.ndarray:
    return np.asarray(image.convert("L"), dtype=np.float64)


def match_tones(luma: np.ndarray, reference: np.ndarray, amount: float) -> np.ndarray:
    """Moves `luma` towards the reference's distribution, keeping the order of its tones."""
    values, inverse, counts = np.unique(luma, return_inverse=True, return_counts=True)
    ranks = (np.cumsum(counts) - counts / 2) / luma.size
    matched = np.quantile(reference, ranks)
    mixed = matched * amount + values * (1 - amount)
    return mixed[inverse].reshape(luma.shape)


def smooth(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def shade_for_content(luma: np.ndarray) -> np.ndarray:
    """Darkens a toned frame where the pages write: the hero and the bar."""
    height, width = luma.shape
    centre, radius_x, radius_y = WELL_LANDSCAPE if width > height else WELL_PORTRAIT
    y, x = np.mgrid[0:height, 0:width]
    x, y = (x + 0.5) / width, (y + 0.5) / height
    distance = np.hypot((x - 0.5) / radius_x, (y - centre) / radius_y)
    # Full inside the ellipse's core, gone a quarter beyond its edge.
    well = smooth((1.25 - distance) / 0.7)
    flattened = np.where(luma > KNEE, KNEE + (luma - KNEE) * SLOPE, luma)
    bar = smooth((BAR - y) / BAR)
    return flattened * (1 - WELL_DEPTH * well) * (1 - BAR_DEPTH * bar)


def duotone(luma: np.ndarray, seed: int = 0) -> Image.Image:
    """Colours a luminance array with the shop's ramp, dithered against banding."""
    stops = [stop for stop, _ in RAMP]
    noise = np.random.default_rng(seed).uniform(-0.5, 0.5, luma.shape)
    channels = [
        np.interp(luma, stops, [colour[i] for _, colour in RAMP]) + noise
        for i in range(3)
    ]
    pixels = np.clip(np.rint(np.stack(channels, axis=-1)), 0, 255).astype(np.uint8)
    return Image.fromarray(pixels)


def render(
    source: Image.Image,
    scene: Scene,
    size: tuple[int, int],
    reference: np.ndarray,
) -> Image.Image:
    upright = ImageOps.exif_transpose(source).convert("RGB")
    focus = scene.landscape if size[0] > size[1] else scene.portrait
    framed = upright.crop(crop_box(upright.size, size, focus)).resize(
        size, Image.Resampling.LANCZOS
    )
    toned = match_tones(luminance(framed), reference, scene.match)
    return duotone(shade_for_content(toned))


def file_name(scene: str, size: tuple[int, int]) -> str:
    shape = "" if size[0] > size[1] else "portrait-"
    return f"{scene}-{shape}{size[0]}.jpg"


def grade(
    sources: Path,
    out: Path,
    backdrops: Path = BACKDROPS,
    scenes: tuple[Scene, ...] = SCENES,
) -> list[Path]:
    """Writes every size of every scene, toned after the shop backdrop in `backdrops`."""
    references = {
        sizes: luminance(Image.open(backdrops / file_name("shop", sizes[0])))
        for sizes in (LANDSCAPE, PORTRAIT)
    }
    written = []
    out.mkdir(parents=True, exist_ok=True)
    for scene in scenes:
        source = Image.open(sources / f"{scene.name}.jpg")
        for sizes, reference in references.items():
            large = render(source, scene, sizes[0], reference)
            for size in sizes:
                image = large
                if size != large.size:
                    image = large.resize(size, Image.Resampling.LANCZOS)
                path = out / file_name(scene.name, size)
                image.save(path, quality=QUALITY, optimize=True, progressive=True)
                written.append(path)
    return written


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=BACKDROPS)
    args = parser.parse_args(argv)
    for path in grade(args.sources, args.out):
        print(f"{path.name} {path.stat().st_size} B")


if __name__ == "__main__":
    main()
