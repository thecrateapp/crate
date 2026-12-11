from unittest.mock import MagicMock

import pytest

from crate import equalizer
from crate.db.repositories.equalizer_presets import (
    EqualizerPresetRecord,
    TrackEqualizerContext,
    normalize_eq_gains,
)


def _track_context(
    *,
    track_entity_uid: str | None = "11111111-1111-1111-1111-111111111111",
    album_entity_uid: str | None = "22222222-2222-2222-2222-222222222222",
    energy: float | None = None,
    spectral_complexity: float | None = None,
) -> TrackEqualizerContext:
    return TrackEqualizerContext(
        track_id=10,
        track_entity_uid=track_entity_uid,
        album_id=20 if album_entity_uid else None,
        album_entity_uid=album_entity_uid,
        title="Track",
        artist="Artist",
        album="Album",
        energy=energy,
        loudness=None,
        dynamic_range=None,
        spectral_complexity=spectral_complexity,
        danceability=None,
        valence=None,
        acousticness=None,
        instrumentalness=None,
    )


def _preset(
    *,
    scope: str,
    target_type: str,
    target_entity_uid: str,
    user_id: int | None = None,
    gain: float,
    label: str,
) -> EqualizerPresetRecord:
    return EqualizerPresetRecord(
        id=1,
        scope=scope,
        target_type=target_type,
        target_entity_uid=target_entity_uid,
        user_id=user_id,
        gains=[gain] * 10,
        label=label,
        reasoning="test",
        source="manual",
        created_by=user_id,
    )


def test_normalize_eq_gains_validates_and_clamps_bands():
    assert normalize_eq_gains([-20, -12.123, -1, 0, 1, 2, 3, 4, 12.129, 20]) == [
        -12.0,
        -12.0,
        -1.0,
        0.0,
        1.0,
        2.0,
        3.0,
        4.0,
        12.0,
        12.0,
    ]


def test_resolve_effective_eq_prefers_user_track_preset(monkeypatch):
    context = _track_context()
    presets = {
        ("user", "track", context.track_entity_uid, 7): _preset(
            scope="user",
            target_type="track",
            target_entity_uid=context.track_entity_uid or "",
            user_id=7,
            gain=1.0,
            label="Mine",
        ),
        ("instance", "track", context.track_entity_uid, None): _preset(
            scope="instance",
            target_type="track",
            target_entity_uid=context.track_entity_uid or "",
            gain=2.0,
            label="Curator track",
        ),
        ("instance", "album", context.album_entity_uid, None): _preset(
            scope="instance",
            target_type="album",
            target_entity_uid=context.album_entity_uid or "",
            gain=3.0,
            label="Curator album",
        ),
    }

    monkeypatch.setattr(
        equalizer, "get_track_equalizer_context", lambda _track_id: context
    )
    monkeypatch.setattr(
        equalizer,
        "get_equalizer_preset",
        lambda **kwargs: presets.get(
            (
                kwargs["scope"],
                kwargs["target_type"],
                kwargs["target_entity_uid"],
                kwargs.get("user_id"),
            )
        ),
    )
    monkeypatch.setattr(equalizer, "_resolve_genre_eq", lambda _context: None)

    result = equalizer.resolve_effective_track_eq(10, user_id=7)

    assert result is not None
    assert result.source == "user_track_preset"
    assert result.gains == [1.0] * 10
    assert result.label == "Mine"


def test_resolve_effective_eq_falls_back_to_album_before_analysis(monkeypatch):
    context = _track_context(energy=0.9, spectral_complexity=0.8)
    album_preset = _preset(
        scope="instance",
        target_type="album",
        target_entity_uid=context.album_entity_uid or "",
        gain=3.0,
        label="Album curve",
    )

    def fake_get_preset(**kwargs):
        if kwargs["scope"] == "instance" and kwargs["target_type"] == "album":
            return album_preset
        return None

    monkeypatch.setattr(
        equalizer, "get_track_equalizer_context", lambda _track_id: context
    )
    monkeypatch.setattr(equalizer, "get_equalizer_preset", fake_get_preset)
    monkeypatch.setattr(equalizer, "_resolve_genre_eq", lambda _context: None)

    result = equalizer.resolve_effective_track_eq(10, user_id=7)

    assert result is not None
    assert result.source == "instance_album_preset"
    assert result.gains == [3.0] * 10


def test_resolve_effective_eq_uses_audio_analysis_before_flat(monkeypatch):
    context = _track_context(energy=0.9, spectral_complexity=0.8)
    monkeypatch.setattr(
        equalizer, "get_track_equalizer_context", lambda _track_id: context
    )
    monkeypatch.setattr(equalizer, "get_equalizer_preset", lambda **_kwargs: None)
    monkeypatch.setattr(equalizer, "_resolve_genre_eq", lambda _context: None)

    result = equalizer.resolve_effective_track_eq(10, user_id=7)

    assert result is not None
    assert result.source == "audio_analysis_preset"
    assert result.gains != equalizer.FLAT_EQ_GAINS


def test_save_user_track_preset_requires_track_entity_uid(monkeypatch):
    monkeypatch.setattr(
        equalizer,
        "get_track_equalizer_context",
        lambda _track_id: _track_context(track_entity_uid=None),
    )

    try:
        equalizer.save_user_track_eq_preset(10, user_id=7, gains=[0] * 10)
    except ValueError as exc:
        assert "entity UID" in str(exc)
    else:
        raise AssertionError("Expected missing entity UID to raise")


def _fake_preset_store(monkeypatch, context, presets):
    monkeypatch.setattr(
        equalizer, "get_track_equalizer_context", lambda _track_id: context
    )
    monkeypatch.setattr(
        equalizer,
        "get_equalizer_preset",
        lambda **kwargs: presets.get(
            (kwargs["scope"], kwargs["target_type"], kwargs.get("user_id"))
        ),
    )
    monkeypatch.setattr(equalizer, "_resolve_genre_eq", lambda _context: None)


def test_user_album_preset_beats_curator_track_and_album(monkeypatch):
    context = _track_context()
    _fake_preset_store(
        monkeypatch,
        context,
        {
            ("user", "album", 7): _preset(
                scope="user",
                target_type="album",
                target_entity_uid=context.album_entity_uid or "",
                user_id=7,
                gain=4.0,
                label="",
            ),
            ("instance", "track", None): _preset(
                scope="instance",
                target_type="track",
                target_entity_uid=context.track_entity_uid or "",
                gain=2.0,
                label="Curator track",
            ),
            ("instance", "album", None): _preset(
                scope="instance",
                target_type="album",
                target_entity_uid=context.album_entity_uid or "",
                gain=3.0,
                label="Curator album",
            ),
        },
    )

    result = equalizer.resolve_effective_track_eq(10, user_id=7)

    assert result is not None
    assert result.source == "user_album_preset"
    assert result.gains == [4.0] * 10
    assert result.label == "Your album preset"
    # Another listener never sees it.
    other = equalizer.resolve_effective_track_eq(10, user_id=8)
    assert other is not None and other.source == "instance_track_preset"


def test_user_track_preset_beats_user_album_preset(monkeypatch):
    context = _track_context()
    _fake_preset_store(
        monkeypatch,
        context,
        {
            ("user", "track", 7): _preset(
                scope="user",
                target_type="track",
                target_entity_uid=context.track_entity_uid or "",
                user_id=7,
                gain=1.0,
                label="Mine",
            ),
            ("user", "album", 7): _preset(
                scope="user",
                target_type="album",
                target_entity_uid=context.album_entity_uid or "",
                user_id=7,
                gain=4.0,
                label="My album",
            ),
        },
    )

    result = equalizer.resolve_effective_track_eq(10, user_id=7)

    assert result is not None
    assert result.source == "user_track_preset"


def test_save_user_album_preset_targets_the_album_of_the_track(monkeypatch):
    context = _track_context()
    saved = {}

    def fake_upsert(**kwargs):
        saved.update(kwargs)
        return _preset(
            scope="user",
            target_type="album",
            target_entity_uid=kwargs["target_entity_uid"],
            user_id=kwargs["user_id"],
            gain=2.0,
            label="",
        )

    _fake_preset_store(monkeypatch, context, {})
    monkeypatch.setattr(equalizer, "upsert_equalizer_preset", fake_upsert)

    result = equalizer.save_user_album_eq_preset(10, user_id=7, gains=[2.0] * 10)

    assert result is not None
    assert result.album_id == 20
    assert (saved["scope"], saved["target_type"]) == ("user", "album")
    assert saved["target_entity_uid"] == context.album_entity_uid
    assert saved["user_id"] == 7 and saved["created_by"] == 7


def test_save_user_album_preset_needs_a_known_track_with_an_album(monkeypatch):
    monkeypatch.setattr(equalizer, "get_track_equalizer_context", lambda _id: None)
    assert equalizer.save_user_album_eq_preset(10, user_id=7, gains=[0] * 10) is None

    monkeypatch.setattr(
        equalizer,
        "get_track_equalizer_context",
        lambda _id: _track_context(album_entity_uid=None),
    )
    with pytest.raises(ValueError, match="album"):
        equalizer.save_user_album_eq_preset(10, user_id=7, gains=[0] * 10)


def test_clear_user_album_preset_deletes_only_that_users_album_row(monkeypatch):
    context = _track_context()
    deleted = {}
    monkeypatch.setattr(equalizer, "get_track_equalizer_context", lambda _id: context)
    monkeypatch.setattr(
        equalizer,
        "delete_equalizer_preset",
        lambda **kwargs: deleted.update(kwargs) or True,
    )

    assert equalizer.clear_user_album_eq_preset(10, user_id=7) is True
    assert deleted == {
        "scope": "user",
        "target_type": "album",
        "target_entity_uid": context.album_entity_uid,
        "user_id": 7,
    }

    monkeypatch.setattr(
        equalizer,
        "get_track_equalizer_context",
        lambda _id: _track_context(album_entity_uid=None),
    )
    assert equalizer.clear_user_album_eq_preset(10, user_id=7) is False
    monkeypatch.setattr(equalizer, "get_track_equalizer_context", lambda _id: None)
    assert equalizer.clear_user_album_eq_preset(10, user_id=7) is None


def _album_effective_result():
    return equalizer.EffectiveEqualizerResult(
        track_id=10,
        track_entity_uid="11111111-1111-1111-1111-111111111111",
        album_id=20,
        album_entity_uid="22222222-2222-2222-2222-222222222222",
        gains=[1.0] * 10,
        source="user_album_preset",
        label="Your album preset",
        reasoning="",
    )


def test_album_preset_endpoint_saves_and_returns_what_now_applies(
    test_app, monkeypatch
):
    from crate.api import browse_media

    calls, broadcasts = [], []
    monkeypatch.setattr(
        browse_media,
        "save_user_album_eq_preset",
        lambda track_id, **kwargs: (
            calls.append((track_id, kwargs)) or _album_effective_result()
        ),
    )
    monkeypatch.setattr(
        browse_media,
        "resolve_effective_track_eq",
        lambda track_id, **kwargs: _album_effective_result(),
    )
    monkeypatch.setattr(
        browse_media,
        "_broadcast_eq_preset_changed",
        lambda **kwargs: broadcasts.append(kwargs),
    )

    response = test_app.put(
        "/api/tracks/10/eq-preset/album", json={"gains": [1.0] * 10}
    )

    assert response.status_code == 200
    assert response.json()["preset"]["source"] == "user_album_preset"
    assert calls[0][0] == 10 and calls[0][1]["gains"] == [1.0] * 10
    assert broadcasts == [{"track_id": 10, "album_id": 20}]


def test_album_preset_endpoint_maps_missing_track_and_album(test_app, monkeypatch):
    from crate.api import browse_media

    monkeypatch.setattr(browse_media, "save_user_album_eq_preset", lambda *a, **k: None)
    body = {"gains": [0.0] * 10}
    assert test_app.put("/api/tracks/9/eq-preset/album", json=body).status_code == 404

    def no_album(*_args, **_kwargs):
        raise ValueError("Track does not belong to an album")

    monkeypatch.setattr(browse_media, "save_user_album_eq_preset", no_album)
    assert test_app.put("/api/tracks/9/eq-preset/album", json=body).status_code == 400

    monkeypatch.setattr(
        browse_media, "clear_user_album_eq_preset", lambda *a, **k: None
    )
    assert test_app.delete("/api/tracks/9/eq-preset/album").status_code == 404


def test_album_preset_endpoint_clear_returns_the_next_curve(test_app, monkeypatch):
    from crate.api import browse_media

    monkeypatch.setattr(
        browse_media, "clear_user_album_eq_preset", lambda *a, **k: True
    )
    monkeypatch.setattr(
        browse_media,
        "resolve_effective_track_eq",
        lambda track_id, **kwargs: _album_effective_result(),
    )
    monkeypatch.setattr(
        browse_media, "_broadcast_eq_preset_changed", lambda **kwargs: None
    )

    response = test_app.delete("/api/tracks/10/eq-preset/album")

    assert response.status_code == 200
    assert response.json()["preset"]["albumId"] == 20


def test_album_preset_endpoint_rejects_anonymous_requests(test_app, monkeypatch):
    from crate.api import browse_media
    from fastapi import HTTPException

    def deny(_request):
        raise HTTPException(status_code=401, detail="Authentication required")

    save = MagicMock()
    monkeypatch.setattr(browse_media, "_require_auth", deny)
    monkeypatch.setattr(browse_media, "save_user_album_eq_preset", save)
    response = test_app.put(
        "/api/tracks/10/eq-preset/album", json={"gains": [0.0] * 10}
    )
    assert response.status_code == 401
    save.assert_not_called()
