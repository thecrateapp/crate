from io import BytesIO

import pytest
from PIL import Image

UID = "6f1d3c1e-2b7a-4c55-9d52-0f4a1d6a9e10"


def _png() -> bytes:
    output = BytesIO()
    Image.new("RGB", (2, 2), (10, 20, 30)).save(output, format="PNG")
    return output.getvalue()


def test_persist_stores_the_image_under_the_entity_uid(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from crate.entity_covers import entity_cover_abspath, persist_entity_cover

    cover_path = persist_entity_cover(
        "scene", UID, filename="cover.png", content_type="image/png", payload=_png()
    )

    assert cover_path == f"scenes/{UID}.png"
    absolute = entity_cover_abspath(cover_path)
    assert absolute is not None and absolute.read_bytes() == _png()


def test_labels_and_scenes_use_separate_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from crate.entity_covers import persist_entity_cover

    scene = persist_entity_cover(
        "scene", UID, filename="a.png", content_type="image/png", payload=_png()
    )
    label = persist_entity_cover(
        "label", UID, filename="a.png", content_type="image/png", payload=_png()
    )

    assert scene != label
    assert label.startswith("labels/")


def test_a_new_format_replaces_the_previous_file(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from crate.entity_covers import entity_cover_abspath, persist_entity_cover

    first = persist_entity_cover(
        "scene", UID, filename="a.png", content_type="image/png", payload=_png()
    )
    buffer = BytesIO()
    Image.new("RGB", (2, 2)).save(buffer, format="WEBP")
    second = persist_entity_cover(
        "scene",
        UID,
        filename="a.webp",
        content_type="image/webp",
        payload=buffer.getvalue(),
    )

    assert second == f"scenes/{UID}.webp"
    old = entity_cover_abspath(first)
    assert old is not None and not old.exists()


@pytest.mark.parametrize(
    ("kind", "uid", "payload", "message"),
    [
        ("scene", UID, b"not an image", "Invalid cover image"),
        ("scene", UID, b"", "Cover image is empty"),
        ("genre", UID, _png(), "Unsupported entity kind"),
        ("scene", "../escape", _png(), "Invalid entity id"),
    ],
)
def test_persist_rejects_bad_input(tmp_path, monkeypatch, kind, uid, payload, message):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from crate.entity_covers import persist_entity_cover

    with pytest.raises(ValueError, match=message):
        persist_entity_cover(
            kind, uid, filename="a.png", content_type="image/png", payload=payload
        )


def test_abspath_refuses_paths_outside_the_root(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from crate.entity_covers import entity_cover_abspath

    assert entity_cover_abspath("../../etc/passwd") is None
    assert entity_cover_abspath(None) is None


def test_delete_removes_the_file_and_tolerates_a_missing_one(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from crate.entity_covers import (
        delete_entity_cover,
        entity_cover_abspath,
        persist_entity_cover,
    )

    cover_path = persist_entity_cover(
        "label", UID, filename="a.png", content_type="image/png", payload=_png()
    )
    delete_entity_cover(cover_path)
    absolute = entity_cover_abspath(cover_path)
    assert absolute is not None and not absolute.exists()
    delete_entity_cover(cover_path)
    delete_entity_cover(None)


def test_public_url_names_the_kind_and_slug():
    from crate.entity_covers import entity_cover_public_url

    assert (
        entity_cover_public_url("scene", "canterbury-scene")
        == "/api/scenes/canterbury-scene/cover?size=640&format=webp"
    )
    assert entity_cover_public_url("label", "a b").startswith("/api/labels/a%20b/cover")
