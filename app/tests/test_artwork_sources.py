from __future__ import annotations


def test_revision_scoped_artist_hero_source_does_not_fall_back_to_legacy_file(
    monkeypatch, tmp_path
):
    from crate import artwork_sources
    from crate.artist_hero_publication import (
        ArtistHeroArtifactIdentity,
        publish_artist_hero_artifact,
    )
    from crate.artwork_variants import ArtworkAsset
    from PIL import Image

    monkeypatch.setenv("CACHE_DIR", str(tmp_path))
    artist_dir = tmp_path / "Artist"
    artist_dir.mkdir()
    (artist_dir / "artist-hero-desktop.webp").write_bytes(b"legacy")
    monkeypatch.setattr(
        artwork_sources,
        "get_library_artist_by_entity_uid",
        lambda _uid: {"entity_uid": "artist-entity", "name": "Artist"},
    )
    monkeypatch.setattr(artwork_sources, "library_path", lambda: tmp_path)
    monkeypatch.setattr(
        artwork_sources,
        "resolve_artist_dir",
        lambda *_args, **_kwargs: artist_dir,
    )
    identity = ArtistHeroArtifactIdentity(
        "artist-entity", "desktop", "renderer:revision-a"
    )
    publish_artist_hero_artifact(
        identity,
        Image.new("RGB", (16, 8), color="red"),
        source_fingerprint="sha256:source-a",
        recipe_hash="recipe-a",
        renderer_version="renderer",
        source_content=b"editable-source-a",
    )

    source = artwork_sources.resolve_artwork_source(
        ArtworkAsset("artist-hero", identity.asset_key)
    )

    assert source is not None
    assert source.content != b"legacy"
    assert source.origin == "revision-artifact"


def test_revision_scoped_artist_hero_source_rejects_artifact_symlink_escape(
    monkeypatch, tmp_path
):
    from crate import artwork_sources
    from crate.artist_hero_publication import (
        ArtistHeroArtifactIdentity,
        artist_hero_artifact_source_path,
    )
    from crate.artwork_variants import ArtworkAsset

    cache_root = tmp_path / "cache"
    outside_artifact = tmp_path / "outside.webp"
    outside_artifact.write_bytes(b"outside")
    monkeypatch.setenv("CACHE_DIR", str(cache_root))
    identity = ArtistHeroArtifactIdentity(
        "artist-entity", "desktop", "renderer:revision-a"
    )
    artifact_path = artist_hero_artifact_source_path(identity)
    artifact_path.parent.mkdir(parents=True)
    artifact_path.symlink_to(outside_artifact)

    source = artwork_sources.resolve_artwork_source(
        ArtworkAsset("artist-hero", identity.asset_key)
    )

    assert source is None


def test_album_source_prefers_canonical_cover(monkeypatch, tmp_path):
    from crate import artwork_sources
    from crate.artwork_variants import ArtworkAsset

    album_dir = tmp_path / "Artist" / "Album"
    album_dir.mkdir(parents=True)
    (album_dir / "cover.jpg").write_bytes(b"jpeg-cover")
    monkeypatch.setattr(artwork_sources, "library_path", lambda: tmp_path)
    monkeypatch.setattr(
        artwork_sources,
        "get_library_album_by_entity_uid",
        lambda _uid: {"entity_uid": "album-entity", "artist": "Artist"},
    )
    monkeypatch.setattr(
        artwork_sources, "get_library_artist", lambda _name: {"name": "Artist"}
    )
    monkeypatch.setattr(
        artwork_sources,
        "resolve_album_dir",
        lambda *_args, **_kwargs: album_dir,
    )

    source = artwork_sources.resolve_artwork_source(
        ArtworkAsset("album-cover", "album-entity")
    )

    assert source is not None
    assert source.content == b"jpeg-cover"
    assert source.media_type == "image/jpeg"
    assert source.origin == "local-file"


def test_album_source_uses_embedded_artwork_in_worker(monkeypatch, tmp_path):
    from crate import artwork_sources
    from crate.artwork_variants import ArtworkAsset

    album_dir = tmp_path / "Artist" / "Album"
    album_dir.mkdir(parents=True)
    track = album_dir / "01.flac"
    track.write_bytes(b"audio")
    monkeypatch.setattr(artwork_sources, "library_path", lambda: tmp_path)
    monkeypatch.setattr(
        artwork_sources,
        "get_library_album_by_entity_uid",
        lambda _uid: {"entity_uid": "album-entity", "artist": "Artist"},
    )
    monkeypatch.setattr(
        artwork_sources, "get_library_artist", lambda _name: {"name": "Artist"}
    )
    monkeypatch.setattr(
        artwork_sources,
        "resolve_album_dir",
        lambda *_args, **_kwargs: album_dir,
    )
    monkeypatch.setattr(artwork_sources, "extensions", lambda: [".flac"])
    monkeypatch.setattr(artwork_sources, "get_audio_files", lambda *_args: [track])
    monkeypatch.setattr(
        artwork_sources,
        "extract_embedded_artwork",
        lambda _path: (b"embedded", "image/png"),
    )

    source = artwork_sources.resolve_artwork_source(
        ArtworkAsset("album-cover", "album-entity")
    )

    assert source is not None
    assert source.content == b"embedded"
    assert source.media_type == "image/png"
    assert source.origin == "embedded"


def test_artist_sources_keep_photo_and_background_distinct(monkeypatch, tmp_path):
    from crate import artwork_sources
    from crate.artwork_variants import ArtworkAsset

    artist_dir = tmp_path / "Artist"
    artist_dir.mkdir()
    (artist_dir / "artist.jpg").write_bytes(b"photo")
    (artist_dir / "background.jpg").write_bytes(b"background")
    monkeypatch.setattr(artwork_sources, "library_path", lambda: tmp_path)
    monkeypatch.setattr(
        artwork_sources,
        "get_library_artist_by_entity_uid",
        lambda _uid: {"entity_uid": "artist-entity", "name": "Artist"},
    )
    monkeypatch.setattr(
        artwork_sources,
        "resolve_artist_dir",
        lambda *_args, **_kwargs: artist_dir,
    )

    photo = artwork_sources.resolve_artwork_source(
        ArtworkAsset("artist-photo", "artist-entity")
    )
    background = artwork_sources.resolve_artwork_source(
        ArtworkAsset("artist-background", "artist-entity")
    )

    assert photo is not None and photo.content == b"photo"
    assert background is not None and background.content == b"background"


def test_source_resolver_returns_none_for_unknown_entity(monkeypatch):
    from crate import artwork_sources
    from crate.artwork_variants import ArtworkAsset

    monkeypatch.setattr(
        artwork_sources, "get_library_album_by_entity_uid", lambda _uid: None
    )

    assert (
        artwork_sources.resolve_artwork_source(
            ArtworkAsset("album-cover", "missing-entity")
        )
        is None
    )


def test_genre_release_and_external_sources_use_durable_local_files(
    monkeypatch, tmp_path
):
    from crate import artwork_sources
    from crate.artwork_variants import ArtworkAsset

    genre = tmp_path / "genre.jpg"
    release = tmp_path / "release.jpg"
    external = tmp_path / "external.webp"
    genre.write_bytes(b"genre")
    release.write_bytes(b"release")
    external.write_bytes(b"external")
    monkeypatch.setattr(
        artwork_sources, "get_genre_taxonomy_cover_path", lambda _slug: "genre.jpg"
    )
    monkeypatch.setattr(artwork_sources, "genre_cover_abspath", lambda _path: genre)
    monkeypatch.setattr(
        artwork_sources, "release_cover_abspath", lambda _release_id: release
    )
    monkeypatch.setattr(
        artwork_sources,
        "external_artist_artwork_path_from_key",
        lambda _key: external,
    )

    assert (
        artwork_sources.resolve_artwork_source(
            ArtworkAsset("genre-cover", "post-hardcore")
        ).content
        == b"genre"
    )
    assert (
        artwork_sources.resolve_artwork_source(
            ArtworkAsset("release-cover", "42")
        ).content
        == b"release"
    )
    assert (
        artwork_sources.resolve_artwork_source(
            ArtworkAsset("external-artist", "a" * 64)
        ).content
        == b"external"
    )


def test_playlist_cover_source_uses_the_persisted_playlist_cover(monkeypatch, tmp_path):
    from crate import artwork_sources
    from crate.artwork_variants import ArtworkAsset

    cover = tmp_path / "playlist-7.jpg"
    cover.write_bytes(b"playlist-cover")
    monkeypatch.setattr(
        artwork_sources,
        "get_playlist_cover_path",
        lambda playlist_id: cover.name if playlist_id == 7 else None,
    )
    monkeypatch.setattr(
        artwork_sources,
        "playlist_cover_abspath",
        lambda _cover_path: cover,
        raising=False,
    )

    source = artwork_sources.resolve_artwork_source(
        ArtworkAsset("playlist-cover", "7"), allow_provider=False
    )

    assert source is not None
    assert source.content == b"playlist-cover"
    assert source.media_type == "image/jpeg"


def test_missing_artist_background_is_resolved_by_worker_provider(
    monkeypatch, tmp_path
):
    from crate import artwork_sources
    from crate.artwork_variants import ArtworkAsset

    artist_dir = tmp_path / "Artist"
    artist_dir.mkdir()
    monkeypatch.setattr(artwork_sources, "library_path", lambda: tmp_path)
    monkeypatch.setattr(
        artwork_sources,
        "get_library_artist_by_entity_uid",
        lambda _uid: {"entity_uid": "artist-entity", "name": "Artist"},
    )
    monkeypatch.setattr(
        artwork_sources,
        "resolve_artist_dir",
        lambda *_args, **_kwargs: artist_dir,
    )
    monkeypatch.setattr(
        artwork_sources,
        "_fetch_artist_background_provider",
        lambda _name: (b"provider-background", "image/jpeg"),
    )

    source = artwork_sources.resolve_artwork_source(
        ArtworkAsset("artist-background", "artist-entity")
    )

    assert source is not None
    assert source.content == b"provider-background"
    assert source.origin == "provider"


def test_bulk_source_resolution_skips_remote_artist_provider(monkeypatch, tmp_path):
    from crate import artwork_sources
    from crate.artwork_variants import ArtworkAsset

    artist_dir = tmp_path / "Artist"
    artist_dir.mkdir()
    monkeypatch.setattr(artwork_sources, "library_path", lambda: tmp_path)
    monkeypatch.setattr(
        artwork_sources,
        "get_library_artist_by_entity_uid",
        lambda _uid: {"entity_uid": "artist-entity", "name": "Artist"},
    )
    monkeypatch.setattr(
        artwork_sources,
        "resolve_artist_dir",
        lambda *_args, **_kwargs: artist_dir,
    )
    monkeypatch.setattr(
        artwork_sources,
        "_fetch_artist_photo_provider",
        lambda _name: (_ for _ in ()).throw(
            AssertionError("backfill must not contact artwork providers")
        ),
    )

    assert (
        artwork_sources.resolve_artwork_source(
            ArtworkAsset("artist-photo", "artist-entity"), allow_provider=False
        )
        is None
    )


def test_file_source_rejects_oversized_payload_before_read(monkeypatch, tmp_path):
    from crate import artwork_sources

    source_path = tmp_path / "large.jpg"
    source_path.write_bytes(b"x")
    monkeypatch.setattr(artwork_sources, "_MAX_SOURCE_BYTES", 0)
    monkeypatch.setattr(
        type(source_path),
        "read_bytes",
        lambda _self: (_ for _ in ()).throw(
            AssertionError("oversized artwork must not be read")
        ),
    )

    assert artwork_sources._file_source(source_path) is None


def test_source_resolver_rejects_oversized_embedded_or_provider_payloads(monkeypatch):
    from crate import artwork_sources
    from crate.artwork_variants import ArtworkAsset

    monkeypatch.setattr(artwork_sources, "_MAX_SOURCE_BYTES", 4)
    monkeypatch.setattr(
        artwork_sources,
        "_album_source",
        lambda _asset: artwork_sources.ArtworkSource(
            b"oversized", "image/png", "embedded"
        ),
    )

    assert (
        artwork_sources.resolve_artwork_source(
            ArtworkAsset("album-cover", "album-entity")
        )
        is None
    )


def test_frozen_embedded_artwork_reads_exact_source_and_rejects_replacement(
    tmp_path,
):
    import base64
    import zlib
    from io import BytesIO

    import pytest
    from crate import artwork_sources
    from mutagen.flac import FLAC, Picture
    from PIL import Image

    from tests.test_agent_acquisition import SILENT_FLAC

    path = tmp_path / "one.flac"
    path.write_bytes(zlib.decompress(base64.b64decode(SILENT_FLAC)))
    content = BytesIO()
    Image.new("RGB", (12, 12), "blue").save(content, format="PNG")
    picture = Picture()
    picture.type = 3
    picture.mime = "image/png"
    picture.data = content.getvalue()
    audio = FLAC(path)
    audio.add_picture(picture)
    audio.save()
    reference = artwork_sources.freeze_album_artwork_source(tmp_path, {".flac"})
    assert reference["embedded"] is True
    assert (
        artwork_sources.read_bound_artwork_source(reference).content
        == content.getvalue()
    )
    # A new cover cannot retarget the queued embedded source.
    Image.new("RGB", (10, 10), "red").save(tmp_path / "cover.jpg")
    assert (
        artwork_sources.read_bound_artwork_source(reference).content
        == content.getvalue()
    )
    path.write_bytes(path.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="changed"):
        artwork_sources.read_bound_artwork_source(reference)


def test_entity_covers_resolve_through_the_uid_path(monkeypatch, tmp_path):
    from crate import artwork_sources
    from crate.artwork_variants import ArtworkAsset

    scene = tmp_path / "scene.png"
    scene.write_bytes(b"scene")
    asked = []

    def cover_path(kind, entity_uid):
        asked.append((kind, entity_uid))
        return f"{kind}s/{entity_uid}.png"

    monkeypatch.setattr(artwork_sources, "get_entity_cover_path", cover_path)
    monkeypatch.setattr(artwork_sources, "entity_cover_abspath", lambda _path: scene)

    source = artwork_sources.resolve_artwork_source(
        ArtworkAsset("scene-cover", "6f1d3c1e-2b7a-4c55-9d52-0f4a1d6a9e10")
    )

    assert source is not None and source.content == b"scene"
    assert asked == [("scene", "6f1d3c1e-2b7a-4c55-9d52-0f4a1d6a9e10")]
    asked.clear()
    artwork_sources.resolve_artwork_source(
        ArtworkAsset("label-cover", "6f1d3c1e-2b7a-4c55-9d52-0f4a1d6a9e10")
    )
    assert asked == [("label", "6f1d3c1e-2b7a-4c55-9d52-0f4a1d6a9e10")]


def test_entity_cover_without_a_stored_path_has_no_source(monkeypatch):
    from crate import artwork_sources
    from crate.artwork_variants import ArtworkAsset

    monkeypatch.setattr(artwork_sources, "get_entity_cover_path", lambda *_a: None)
    monkeypatch.setattr(artwork_sources, "entity_cover_abspath", lambda _path: None)

    assert (
        artwork_sources.resolve_artwork_source(
            ArtworkAsset("scene-cover", "6f1d3c1e-2b7a-4c55-9d52-0f4a1d6a9e10")
        )
        is None
    )
