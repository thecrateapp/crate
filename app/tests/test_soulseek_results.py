from crate import soulseek


def test_search_results_include_folder(monkeypatch):
    folder = "Music\\Artist\\2001 - Album"
    monkeypatch.setattr(
        soulseek,
        "_get",
        lambda endpoint, params=None: [
            {
                "username": "peer",
                "uploadSpeed": 500,
                "hasFreeUploadSlot": True,
                "files": [
                    {
                        "filename": f"{folder}\\01 One.flac",
                        "size": 10,
                        "extension": "flac",
                    },
                    {
                        "filename": f"{folder}\\02 Two.flac",
                        "size": 20,
                        "extension": "flac",
                    },
                ],
            }
        ],
    )
    monkeypatch.setattr(soulseek, "get_setting", lambda key, default=None: default)

    rows = soulseek.get_search_results("search-id")

    assert len(rows) == 1
    row = rows[0]
    # _group_files_by_album normalizes separators to "/".
    assert row["folder"] == "Music/Artist/2001 - Album"
    assert row["username"] == "peer"
    assert row["speed"] == 500
    assert row["freeSlot"] is True
    assert row["album"] == "Album"
    assert row["artist"] == "Artist"
    assert len(row["files"]) == 2
    assert row["quality"] == "FLAC 16/44kHz"
    assert row["totalSize"] == 30


def test_cancel_downloads_removes_each_transfer_by_id(monkeypatch):
    from crate import soulseek

    calls = []
    monkeypatch.setattr(
        soulseek, "_delete", lambda endpoint: calls.append(endpoint) or True
    )

    cancelled = soulseek.cancel_downloads(
        [
            {"username": "peer a", "id": "abc-1"},
            {"username": "peer a", "id": ""},
            {"username": "peer b", "id": "def-2"},
        ]
    )

    assert cancelled == 2
    assert calls == [
        "transfers/downloads/peer%20a/abc-1?remove=true",
        "transfers/downloads/peer%20b/def-2?remove=true",
    ]
