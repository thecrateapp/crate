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
