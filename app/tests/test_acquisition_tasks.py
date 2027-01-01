from crate.acquisition_tasks import (
    build_soulseek_download_params,
    build_tidal_download_params,
    infer_tidal_entity_type,
    soulseek_download_dedup_key,
    tidal_download_dedup_key,
)


def test_infer_tidal_entity_type_distinguishes_track_album_artist_and_playlist():
    assert infer_tidal_entity_type("https://tidal.com/track/123") == "track"
    assert infer_tidal_entity_type("https://tidal.com/browse/album/456") == "album"
    assert infer_tidal_entity_type("https://tidal.com/artist/789") == "artist"
    assert infer_tidal_entity_type("https://tidal.com/playlist/abc") == "playlist"


def test_build_tidal_download_params_keeps_explicit_entity_type():
    params = build_tidal_download_params(
        url="https://tidal.com/album/456",
        quality="max",
        content_type="track",
        artist="Terror",
        album="Still Suffer",
    )

    assert params["entity_type"] == "track"
    assert params["artist"] == "Terror"
    assert params["album"] == "Still Suffer"


def test_tidal_dedup_key_differs_for_track_album_and_artist_entities():
    album = tidal_download_dedup_key(
        build_tidal_download_params(
            url="https://tidal.com/album/456",
            quality="max",
            content_type="album",
            artist="Terror",
            album="Still Suffer",
        )
    )
    track = tidal_download_dedup_key(
        build_tidal_download_params(
            url="https://tidal.com/track/123",
            quality="max",
            content_type="track",
            artist="Terror",
            album="Still Suffer",
        )
    )
    artist = tidal_download_dedup_key(
        build_tidal_download_params(
            url="https://tidal.com/artist/789",
            quality="max",
            content_type="artist",
            artist="Terror",
        )
    )

    assert len({album, track, artist}) == 3


def test_soulseek_dedup_key_is_stable_for_same_album_file_set_regardless_of_order():
    left = soulseek_download_dedup_key(
        build_soulseek_download_params(
            username="peer-a",
            artist="Terror",
            album="One With The Underdogs",
            files=["music/Terror/One/02.flac", "music/Terror/One/01.flac"],
            file_count=2,
        )
    )
    right = soulseek_download_dedup_key(
        build_soulseek_download_params(
            username="peer-a",
            artist="Terror",
            album="One With The Underdogs",
            files=["music/Terror/One/01.flac", "music/Terror/One/02.flac"],
            file_count=2,
        )
    )

    assert left == right


def test_soulseek_dedup_key_matches_direct_and_alternate_requests_for_same_files():
    files = [
        "audio/Lisabö - Gurak (2005)/01.flac",
        "audio/Lisabö - Gurak (2005)/02.flac",
    ]
    direct = soulseek_download_dedup_key(
        build_soulseek_download_params(
            username="peer-a",
            artist="audio",
            album="Lisabö - Gurak (2005)",
            files=files,
            file_count=2,
        )
    )
    alternate = soulseek_download_dedup_key(
        build_soulseek_download_params(
            username="peer-a",
            artist="audio",
            album="Lisabö - Gurak (2005)",
            files=files,
            file_count=2,
            find_alternate=True,
        )
    )

    assert direct == alternate


def _discography_item(**overrides):
    candidate = lambda name: {  # noqa: E731
        "username": name,
        "folder": f"@@x\\{name}\\Low - Album",
        "files": [{"filename": f"{name}\\01.flac", "size": 10}],
        "audio_count": 1,
        "file_count": 1,
        "expected_track_count": 12,
        "quality": "FLAC 16/44",
    }
    item = {
        "id": 42,
        "batch_id": "batch-1",
        "title": "Things We Lost in the Fire",
        "candidates": [candidate("alice"), candidate("bob"), candidate("carol")],
        "selected_candidate": 1,
        "upgrade": False,
        "local_album_id": None,
        "edition_track_counts": [12, 13],
        "release_group_mbid": "rg-42",
    }
    item.update(overrides)
    return item


def test_build_discography_download_params_starts_at_selected_candidate():
    from crate.acquisition_tasks import (
        build_soulseek_discography_download_params,
        discography_batch_dedup_key,
        soulseek_discography_item_dedup_key,
    )

    params, dedup_key = build_soulseek_discography_download_params(
        {"id": "batch-1", "artist_name": "Low", "artist_mbid": " mb-low "},
        _discography_item(),
    )

    assert [c["username"] for c in params["candidates"]] == ["bob", "alice", "carol"]
    assert params["username"] == "bob"
    assert params["files"] == ["bob\\01.flac"]
    assert params["file_count"] == 1
    assert params["artist"] == "Low"
    assert params["album"] == "Things We Lost in the Fire"
    assert params["entity_type"] == "album"
    assert params["discography_batch_id"] == "batch-1"
    assert params["discography_item_id"] == 42
    assert params["candidates"][0]["expected_track_count"] == 12
    # The batch screen shows the quality of the peer being downloaded.
    assert params["candidates"][0]["quality"] == "FLAC 16/44"
    assert params["edition_track_counts"] == [12, 13]
    assert params["release_group_mbid"] == "rg-42"
    assert params["artist_mbid"] == "mb-low"
    assert params["candidates"][0]["files"] == [
        {"filename": "bob\\01.flac", "size": 10}
    ]
    assert dedup_key == "soulseek:discography:42"
    assert soulseek_discography_item_dedup_key(42) == dedup_key
    assert discography_batch_dedup_key("b-1") == "soulseek_discography:b-1"


def test_build_discography_download_params_sets_upgrade_album_id_only_for_upgrades():
    from crate.acquisition_tasks import build_soulseek_discography_download_params

    batch = {"id": "batch-1", "artist_name": "Low"}
    plain, _ = build_soulseek_discography_download_params(
        batch, _discography_item(local_album_id=7, upgrade=False)
    )
    upgrade, _ = build_soulseek_discography_download_params(
        batch, _discography_item(local_album_id=7, upgrade=True)
    )

    assert "upgrade_album_id" not in plain
    assert upgrade["upgrade_album_id"] == 7


def test_build_discography_download_params_defaults_missing_edition_counts():
    from crate.acquisition_tasks import build_soulseek_discography_download_params

    params, _ = build_soulseek_discography_download_params(
        {"id": "batch-1", "artist_name": "Low"},
        _discography_item(edition_track_counts=None),
    )

    assert params["edition_track_counts"] == []
    # A batch without an artist MBID sends an empty id (the tag is skipped).
    assert params["artist_mbid"] == ""
