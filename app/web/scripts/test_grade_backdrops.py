from __future__ import annotations

from pathlib import Path

import numpy as np
from grade_backdrops import (
    LANDSCAPE,
    PORTRAIT,
    SCENES,
    Scene,
    crop_box,
    duotone,
    file_name,
    grade,
    luminance,
    main,
    match_tones,
    render,
    shade_for_content,
    smooth,
)
from PIL import Image


def gradient(width: int, height: int) -> Image.Image:
    ramp = np.tile(np.linspace(0, 255, width, dtype=np.uint8), (height, 1))
    return Image.fromarray(ramp).convert("RGB")


def references(folder: Path) -> None:
    for size in (LANDSCAPE[0], PORTRAIT[0]):
        Image.new("RGB", size, (12, 17, 20)).save(folder / file_name("shop", size))


def test_crop_box_takes_the_largest_box_around_the_focus() -> None:
    assert crop_box((4000, 6000), (1920, 1080), (0.5, 0.5)) == (0, 1875, 4000, 4125)
    assert crop_box((6000, 4000), (1080, 1920), (0.5, 0.5)) == (1875, 0, 4125, 4000)


def test_crop_box_stays_inside_the_source() -> None:
    assert crop_box((4000, 6000), (1920, 1080), (0.5, 0.0)) == (0, 0, 4000, 2250)
    assert crop_box((4000, 6000), (1920, 1080), (0.5, 1.0)) == (0, 3750, 4000, 6000)


def test_luminance_is_a_single_channel() -> None:
    assert (
        luminance(Image.new("RGB", (3, 2), (255, 255, 255))).tolist()
        == [[255.0] * 3] * 2
    )


def test_match_tones_follows_the_reference_and_keeps_the_order() -> None:
    luma = np.linspace(0, 255, 1000)
    reference = np.linspace(0, 40, 1000)

    matched = match_tones(luma, reference, 1.0)

    assert abs(matched.mean() - reference.mean()) < 0.5
    assert np.all(np.diff(matched) >= 0)
    assert np.array_equal(match_tones(luma, reference, 0.0), luma)


def test_duotone_colours_greys_with_the_shop_ramp() -> None:
    pixels = np.asarray(duotone(np.full((32, 32), 84.0))).reshape(-1, 3).mean(axis=0)

    assert np.allclose(pixels, (60, 90, 93), atol=1)


def test_smooth_eases_between_zero_and_one() -> None:
    assert smooth(np.array([-1.0, 0.0, 0.5, 1.0, 2.0])).tolist() == [0, 0, 0.5, 1, 1]


def test_shade_for_content_darkens_the_hero_and_the_bar() -> None:
    shaded = shade_for_content(np.full((108, 192), 60.0))

    side = shaded[59, 2]
    assert side > 59  # the edge of the frame is left alone
    assert shaded[59, 96] < side * 0.5
    assert shaded[0, 2] < side * 0.6


def test_shade_for_content_keeps_the_detail_sharp() -> None:
    stripes = np.tile(np.array([20.0, 60.0]), (108, 96))

    middle = shade_for_content(stripes)[59, 96:98]

    assert middle[1] / middle[0] > 2.9


def test_shade_for_content_flattens_highlights() -> None:
    assert shade_for_content(np.full((108, 192), 160.0))[59, 2] < 120


def test_render_returns_the_requested_size_in_the_reference_tones() -> None:
    dark = np.full((100, 100), 10.0)

    image = render(gradient(400, 600), Scene("x", match=1.0), (192, 108), dark)

    assert image.size == (192, 108)
    assert np.asarray(image).max() <= 12


def test_file_name_marks_portrait_sizes() -> None:
    assert file_name("dig", (1920, 1080)) == "dig-1920.jpg"
    assert file_name("dig", (720, 1280)) == "dig-portrait-720.jpg"


def test_grade_writes_every_size_without_metadata(tmp_path: Path) -> None:
    references(tmp_path)
    gradient(2400, 2400).save(tmp_path / "one.jpg")

    written = grade(
        tmp_path, tmp_path / "out", backdrops=tmp_path, scenes=(Scene("one"),)
    )

    assert [Image.open(path).size for path in written] == [*LANDSCAPE, *PORTRAIT]
    assert all(not Image.open(path).getexif() for path in written)


def test_main_grades_every_scene_into_the_out_folder(tmp_path: Path, capsys) -> None:
    for scene in SCENES:
        gradient(600, 600).save(tmp_path / f"{scene.name}.jpg")

    main(["--sources", str(tmp_path), "--out", str(tmp_path / "out")])

    assert len(list((tmp_path / "out").glob("*.jpg"))) == len(SCENES) * 4
    assert "mixer-1920.jpg" in capsys.readouterr().out
