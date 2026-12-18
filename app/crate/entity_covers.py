"""Cover images for scenes and labels.

Files live under ``DATA_DIR/entity-covers/<kind>s/<entity_uid>.<ext>``. They are named by
``entity_uid`` so a rename or a merge never orphans the file. The database keeps the relative
path in ``scenes.cover_path`` / ``labels.cover_path``.
"""

from __future__ import annotations

import os
import re
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

from PIL import Image, UnidentifiedImageError

ENTITY_COVER_KINDS = ("scene", "label")

_ALLOWED_EXTENSIONS = {"jpg", "png", "webp"}
_CONTENT_TYPE_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
_UID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")


def entity_covers_root() -> Path:
    root = Path(os.environ.get("DATA_DIR", "/data")) / "entity-covers"
    root.mkdir(parents=True, exist_ok=True)
    return root


def entity_cover_public_url(
    kind: str, slug: str, *, size: int = 640, image_format: str = "webp"
) -> str:
    encoded = quote((slug or "").strip().lower(), safe="")
    return f"/api/{kind}s/{encoded}/cover?size={size}&format={image_format}"


def entity_cover_abspath(cover_path: str | None) -> Path | None:
    if not cover_path:
        return None
    root = entity_covers_root().resolve()
    candidate = (root / cover_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def entity_cover_media_type(path: Path) -> str:
    return _MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")


def persist_entity_cover(
    kind: str,
    entity_uid: str,
    *,
    filename: str,
    content_type: str | None,
    payload: bytes,
) -> str:
    if kind not in ENTITY_COVER_KINDS:
        raise ValueError("Unsupported entity kind")
    uid = (entity_uid or "").strip().lower()
    if not _UID.fullmatch(uid):
        raise ValueError("Invalid entity id")
    if not payload:
        raise ValueError("Cover image is empty")

    suffix = Path(filename or "").suffix.lower().lstrip(".")
    ext = "jpg" if suffix == "jpeg" else suffix
    if ext not in _ALLOWED_EXTENSIONS:
        ext = _CONTENT_TYPE_EXTENSIONS.get((content_type or "").lower(), "")
    if not ext:
        raise ValueError("Unsupported cover format")

    try:
        Image.open(BytesIO(payload)).verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("Invalid cover image") from exc

    folder = entity_covers_root() / f"{kind}s"
    folder.mkdir(parents=True, exist_ok=True)
    for existing_ext in _ALLOWED_EXTENSIONS:
        existing = folder / f"{uid}.{existing_ext}"
        if existing_ext != ext and existing.exists():
            existing.unlink()

    cover_path = f"{kind}s/{uid}.{ext}"
    (folder / f"{uid}.{ext}").write_bytes(payload)
    return cover_path


def delete_entity_cover(cover_path: str | None) -> None:
    absolute = entity_cover_abspath(cover_path)
    if absolute and absolute.exists():
        absolute.unlink()


__all__ = [
    "ENTITY_COVER_KINDS",
    "delete_entity_cover",
    "entity_cover_abspath",
    "entity_cover_media_type",
    "entity_cover_public_url",
    "entity_covers_root",
    "persist_entity_cover",
]
