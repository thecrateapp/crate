import pytest

from crate import soulseek_discography_matching as m


def _files(folder: str, count: int, ext: str = "flac", **extra) -> list[dict]:
    return [
        {
            "filename": f"{folder}\\{i:02d} Track.{ext}",
            "size": 1000,
            "extension": ext,
            **extra,
        }
        for i in range(1, count + 1)
    ]


def _row(
    folder: str,
    count: int = 10,
    *,
    username: str = "peer",
    quality: str = "FLAC 16/44kHz",
    free: bool = True,
    speed: int = 100,
    ext: str = "flac",
) -> dict:
    parts = folder.split("\\")
    album = parts[-1].split(" - ", 1)[-1] if " - " in parts[-1] else parts[-1]
    return {
        "username": username,
        "speed": speed,
        "freeSlot": free,
        "album": album,
        "artist": parts[-2] if len(parts) > 1 else "Unknown",
        "folder": folder,
        "files": _files(folder, count, ext),
        "quality": quality,
        "totalSize": count * 1000,
    }


def _match(rows, editions=(10,), title="Album", artist="Artist", **kwargs):
    return m.match_candidates(
        rows,
        artist=artist,
        title=title,
        edition_track_counts=list(editions),
        **kwargs,
    )


def test_build_search_queries_strips_edition_parentheses():
    assert m.build_search_queries(
        "Low", "Things We Lost in the Fire (Deluxe Edition)"
    ) == ["low things we lost in the fire", "things we lost in the fire"]


def test_merge_multidisc_rows_joins_disc_subfolders():
    rows = [
        _row("Music\\Artist\\Album\\CD1", 6, speed=300, quality="FLAC 24/96kHz"),
        _row("Music\\Artist\\Album\\CD2", 7, speed=100, free=False),
        _row("Music\\Artist\\Album\\CD1", 6, username="other"),
        _row("Music\\Artist\\Other\\Disc 1", 5),
    ]
    merged = m.merge_multidisc_rows(rows)
    by_user = {(r["username"], r["folder"]): r for r in merged}
    joined = by_user[("peer", "Music\\Artist\\Album")]
    assert joined["folder"].endswith("Album")
    assert len(joined["files"]) == 13
    assert joined["album"] == "Album"
    assert joined["artist"] == "Artist"
    assert joined["freeSlot"] is False
    assert joined["speed"] == 100
    assert joined["quality"] == "FLAC 16/44kHz"
    # A different peer is never merged into the first one.
    assert len(by_user[("other", "Music\\Artist\\Album")]["files"]) == 6
    assert len(merged) == 3


def test_match_found_with_exact_track_count():
    result = _match([_row("Music\\Artist\\2001 - Album", 10)])
    assert result["status"] == "found"
    cand = result["candidates"][0]
    assert cand["track_match"] == "exact"
    assert cand["name_match"] == "exact"
    assert cand["expected_track_count"] == 10
    assert cand["audio_count"] == 10
    assert cand["folder"] == "Music\\Artist\\2001 - Album"
    assert set(cand["files"][0]) == {"filename", "size"}


def test_match_found_with_one_bonus_track():
    result = _match([_row("Music\\Artist\\Album", 11)])
    assert result["status"] == "found"
    assert result["candidates"][0]["track_match"] == "near"


def test_match_doubtful_when_track_count_is_off_by_two():
    result = _match([_row("Music\\Artist\\Album", 12)])
    assert result["status"] == "doubtful"
    assert result["candidates"][0]["track_match"] == "mismatch"


def test_one_short_folder_is_doubtful():
    result = _match([_row("Music\\Artist\\Album", 10)], editions=(11,))
    assert result["candidates"][0]["track_match"] == "mismatch"
    assert result["candidates"][0]["expected_track_count"] == 11
    assert result["status"] == "doubtful"


def test_match_doubtful_when_title_is_only_similar():
    result = _match(
        [_row("Music\\Artist\\Album Remastered Version", 10)], title="Album"
    )
    assert result["status"] == "doubtful"
    assert result["candidates"][0]["name_match"] == "similar"


def test_match_rejects_compilation_and_other_artist_paths():
    rows = [
        _row("Music\\Various Artists\\Album", 10),
        _row("Music\\VA - Hits\\Album", 10),
        _row("Music\\Other Artist\\2001 - Album", 10),
    ]
    assert _match(rows) == {"status": "not_found", "candidates": []}

    # A title that itself contains a marker is not discarded because of it.
    result = _match([_row("Music\\Artist\\Compilation", 10)], title="Compilation")
    assert result["status"] == "found"


def test_match_orders_by_quality_tracks_slot_speed():
    rows = [
        _row(
            "Music\\Artist\\Album", 10, username="mp3", quality="MP3 320kbps", ext="mp3"
        ),
        _row("Music\\Artist\\Album", 12, username="flac-mismatch"),
        _row("Music\\Artist\\Album", 10, username="flac-slow", speed=10),
        _row("Music\\Artist\\Album", 10, username="flac-fast", speed=900),
        _row("Music\\Artist\\Album", 10, username="flac-busy", free=False, speed=5000),
        _row("Music\\Artist\\Album", 10, username="hires", quality="FLAC 24/96kHz"),
    ]
    order = [c["username"] for c in _match(rows)["candidates"]]
    assert order == ["hires", "flac-fast", "flac-slow", "flac-busy", "flac-mismatch"]


def test_match_keeps_at_most_five_candidates():
    rows = [_row("Music\\Artist\\Album", 10, username=f"p{i}") for i in range(8)]
    assert len(_match(rows)["candidates"]) == m.MAX_CANDIDATES == 5


def test_upgrade_mode_requires_strictly_better_quality():
    rows = [
        _row("Music\\Artist\\Album", 10, username="same", quality="FLAC 16/44kHz"),
        _row("Music\\Artist\\Album", 10, username="better", quality="FLAC 24/96kHz"),
    ]
    result = _match(rows, min_quality_rank=2)
    assert [c["username"] for c in result["candidates"]] == ["better"]


def test_quality_rank_treats_unknown_bit_depth_as_16():
    assert m.quality_rank("flac", 24) == 3
    assert m.quality_rank("FLAC", 16) == 2
    assert m.quality_rank("flac", None) == 2
    assert m.quality_rank("mp3", None) == 1
    assert m.quality_rank(None, None) == 0
    assert m.candidate_quality_rank("FLAC 24/96kHz") == 3
    assert m.candidate_quality_rank("FLAC 16/44kHz") == 2
    assert m.candidate_quality_rank("MP3 320kbps") == 1
    assert m.candidate_quality_rank("Unknown") == 0


def _cand(user, rank=2, track="exact", free=True):
    return {
        "username": user,
        "quality_rank": rank,
        "track_match": track,
        "free_slot": free,
    }


def test_spread_candidates_across_peers_prefers_unused_peer():
    items = [
        {"id": 1, "status": "found", "candidates": [_cand("a"), _cand("b")]},
        {"id": 2, "status": "found", "candidates": [_cand("a"), _cand("b")]},
        {"id": 3, "status": "doubtful", "candidates": [_cand("a"), _cand("c", rank=1)]},
        {"id": 4, "status": "not_found", "candidates": []},
        {
            "id": 5,
            "status": "found",
            "candidates": [_cand("a", free=False), _cand("b")],
        },
    ]
    assert m.spread_candidates_across_peers(items) == {1: 0, 2: 1, 3: 0, 5: 0}


@pytest.mark.parametrize(
    ("sem_max", "manual", "expected"),
    [(2, 0, 1), (2, 3, 1), (3, 0, 2), (1, 0, 1), (1, 1, 0), (0, 0, 0)],
)
def test_batch_download_quota(sem_max, manual, expected):
    assert m.batch_download_quota(sem_max, manual) == expected
