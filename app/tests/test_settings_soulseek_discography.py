"""Soulseek discography batch settings: search pace and albums per batch."""

from __future__ import annotations

import pytest


def test_get_settings_returns_discography_defaults(pg_db, test_app) -> None:
    del pg_db
    soulseek = test_app.get("/api/settings").json()["soulseek"]
    assert soulseek["discography_search_interval"] == 10
    assert soulseek["discography_max_albums"] == 50


def test_put_soulseek_settings_saves_discography_limits(pg_db, test_app) -> None:
    del pg_db
    response = test_app.put(
        "/api/settings/soulseek",
        json={"discography_search_interval": 30, "discography_max_albums": 120},
    )
    assert response.status_code == 200
    soulseek = test_app.get("/api/settings").json()["soulseek"]
    assert soulseek["discography_search_interval"] == 30
    assert soulseek["discography_max_albums"] == 120

    # Omitting them keeps the stored values.
    test_app.put("/api/settings/soulseek", json={"quality": "any"})
    soulseek = test_app.get("/api/settings").json()["soulseek"]
    assert soulseek["discography_search_interval"] == 30
    assert soulseek["discography_max_albums"] == 120


@pytest.mark.parametrize(
    "payload",
    [
        {"discography_search_interval": 1},
        {"discography_search_interval": 121},
        {"discography_max_albums": 0},
        {"discography_max_albums": 201},
    ],
)
def test_put_soulseek_settings_rejects_out_of_range_limits(
    pg_db, test_app, payload
) -> None:
    del pg_db
    assert test_app.put("/api/settings/soulseek", json=payload).status_code == 422
    soulseek = test_app.get("/api/settings").json()["soulseek"]
    assert soulseek["discography_search_interval"] == 10
    assert soulseek["discography_max_albums"] == 50


@pytest.mark.parametrize(
    ("key", "field", "default"),
    [
        ("soulseek_discography_search_interval", "discography_search_interval", 10),
        ("soulseek_discography_max_albums", "discography_max_albums", 50),
    ],
)
def test_get_settings_falls_back_to_default_for_a_corrupt_discography_value(
    pg_db, test_app, caplog, key, field, default
) -> None:
    from crate.db.cache_settings import set_setting

    del pg_db
    set_setting(key, "not-a-number")

    with caplog.at_level("WARNING", logger="crate.db.cache_settings"):
        response = test_app.get("/api/settings")

    assert response.status_code == 200
    assert response.json()["soulseek"][field] == default
    assert any(key in record.getMessage() for record in caplog.records)
