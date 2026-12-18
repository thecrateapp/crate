"""``/api/me/facets``: per-user listening on a genre, scene or label page."""

from __future__ import annotations

from unittest.mock import patch

import pytest

SUMMARY = {
    "kind": "scene",
    "slug": "bilbao-hardcore",
    "window": "90d",
    "plays": 42,
    "heard_artists": 3,
    "total_artists": 10,
    "new_artists": 6,
    "last_played_at": "2026-12-01T10:00:00+00:00",
}
SCENE_MEMBER = {
    "artist_id": 7,
    "name": "Rise",
    "slug": "rise",
    "source": "manual",
    "role": None,
    "model": None,
    "evidence": "",
    "album_count": 2,
    "top_albums": [{"id": 1, "slug": "a", "name": "A", "year": "2020"}],
}
GENRE_MEMBER = {
    "artist_name": "Rise",
    "artist_id": 7,
    "artist_slug": "rise",
    "weight": 0.9,
    "source": "tags",
    "album_count": 2,
    "track_count": 20,
    "has_photo": True,
    "spotify_popularity": 50,
    "listeners": 1000,
    "membership_score": 0.8,
    "membership_tier": "core",
}

SUMMARY_FN = "crate.api.me_facets.get_user_facet_summary"
ARTISTS_FN = "crate.api.me_facets.list_user_facet_artists"


@pytest.fixture
def anonymous(monkeypatch, test_app):
    async def _no_user(self, request):
        return None

    monkeypatch.setattr("crate.api.auth.AuthMiddleware.resolve_user", _no_user)
    return test_app


@pytest.fixture
def listener_without_library_view(monkeypatch, test_app):
    async def _user(self, request):
        return {"id": 5, "email": "x@test.com", "role": "listener"}

    monkeypatch.setattr("crate.api.auth.AuthMiddleware.resolve_user", _user)
    monkeypatch.setattr("crate.api.me_facets.require_permission", _deny_permission)
    return test_app


def _deny_permission(request, capability):
    from fastapi import HTTPException

    assert capability == "library.view"
    raise HTTPException(status_code=403, detail="Permission denied")


def test_summary_requires_a_session(anonymous):
    assert anonymous.get("/api/me/facets/scene/x/summary").status_code == 401


def test_artists_require_a_session(anonymous):
    resp = anonymous.get("/api/me/facets/scene/x/artists?filter=heard")
    assert resp.status_code == 401


def test_summary_requires_library_view(listener_without_library_view):
    resp = listener_without_library_view.get("/api/me/facets/scene/x/summary")
    assert resp.status_code == 403


def test_unknown_kind_is_422(test_app):
    assert test_app.get("/api/me/facets/artist/x/summary").status_code == 422
    resp = test_app.get("/api/me/facets/tag/x/artists?filter=heard")
    assert resp.status_code == 422


def test_unknown_slug_is_404(test_app):
    with patch(SUMMARY_FN, return_value=None):
        assert test_app.get("/api/me/facets/scene/nope/summary").status_code == 404
    with patch(ARTISTS_FN, return_value=None):
        resp = test_app.get("/api/me/facets/genre/nope/artists?filter=new")
        assert resp.status_code == 404


def test_summary_payload_shape_and_user_scope(test_app):
    with patch(SUMMARY_FN, return_value=SUMMARY) as summary:
        resp = test_app.get("/api/me/facets/scene/bilbao-hardcore/summary")

    assert resp.status_code == 200
    assert resp.json() == SUMMARY
    summary.assert_called_once()
    args, kwargs = summary.call_args
    assert args == (1, "scene", "bilbao-hardcore")
    assert (
        "Cache-Control" not in resp.headers
        or "public" not in resp.headers["Cache-Control"]
    )


def test_summary_accepts_null_last_played_at(test_app):
    with patch(SUMMARY_FN, return_value={**SUMMARY, "last_played_at": None}):
        resp = test_app.get("/api/me/facets/scene/bilbao-hardcore/summary")
    assert resp.status_code == 200
    assert resp.json()["last_played_at"] is None


def test_never_accepts_a_user_id_from_the_client(test_app):
    with patch(SUMMARY_FN, return_value=SUMMARY) as summary:
        test_app.get("/api/me/facets/scene/x/summary?user_id=99")
    with patch(ARTISTS_FN, return_value=[]) as artists:
        test_app.get("/api/me/facets/scene/x/artists?filter=heard&user_id=99")
    assert summary.call_args.args[0] == 1
    assert artists.call_args.args[0] == 1


def test_artists_filter_is_required_and_validated(test_app):
    assert test_app.get("/api/me/facets/scene/x/artists").status_code == 422
    resp = test_app.get("/api/me/facets/scene/x/artists?filter=all")
    assert resp.status_code == 422


@pytest.mark.parametrize("limit", [0, -1, 201])
def test_artists_limit_bounds(test_app, limit):
    resp = test_app.get(f"/api/me/facets/scene/x/artists?filter=heard&limit={limit}")
    assert resp.status_code == 422


@pytest.mark.parametrize("limit", [1, 50, 200])
def test_artists_limit_accepted(test_app, limit):
    with patch(ARTISTS_FN, return_value=[]) as artists:
        resp = test_app.get(f"/api/me/facets/label/x/artists?filter=new&limit={limit}")
    assert resp.status_code == 200
    assert artists.call_args.args == (1, "label", "x", "new")
    assert artists.call_args.kwargs == {"limit": limit}


def test_artists_default_limit_is_50(test_app):
    with patch(ARTISTS_FN, return_value=[]) as artists:
        test_app.get("/api/me/facets/scene/x/artists?filter=heard")
    assert artists.call_args.kwargs == {"limit": 50}


def test_scene_artists_keep_the_entity_member_shape(test_app):
    with patch(ARTISTS_FN, return_value=[SCENE_MEMBER]):
        resp = test_app.get("/api/me/facets/scene/x/artists?filter=heard")
    assert resp.status_code == 200
    assert resp.json() == [SCENE_MEMBER]


def test_genre_artists_keep_the_genre_page_shape(test_app):
    with patch(ARTISTS_FN, return_value=[GENRE_MEMBER]):
        resp = test_app.get("/api/me/facets/genre/hardcore/artists?filter=new")
    assert resp.status_code == 200
    assert resp.json() == [GENRE_MEMBER]


def test_openapi_contract_includes_the_facet_routes(test_app):
    data = test_app.get("/openapi.json").json()
    summary = data["paths"]["/api/me/facets/{kind}/{slug}/summary"]["get"]
    artists = data["paths"]["/api/me/facets/{kind}/{slug}/artists"]["get"]

    for operation in (summary, artists):
        assert operation["security"] == [{"cookieAuth": []}, {"bearerAuth": []}]
        assert "me" in operation["tags"]
        for code in ("401", "403", "404", "422"):
            assert code in operation["responses"]
        kind = next(p for p in operation["parameters"] if p["name"] == "kind")
        assert kind["schema"]["enum"] == ["genre", "scene", "label"]

    assert summary["responses"]["200"]["content"]["application/json"]["schema"][
        "$ref"
    ].endswith("/FacetSummaryResponse")
    window = data["components"]["schemas"]["FacetSummaryResponse"]["properties"][
        "window"
    ]
    assert window["const"] == "90d" or window.get("enum") == ["90d"]
    item = artists["responses"]["200"]["content"]["application/json"]["schema"]["items"]
    refs = [entry["$ref"].rsplit("/", 1)[-1] for entry in item["anyOf"]]
    assert refs == ["EntityMemberOut", "GenreArtistRef"]
    params = {p["name"]: p for p in artists["parameters"]}
    assert params["filter"]["required"] is True
    assert params["filter"]["schema"]["enum"] == ["heard", "new"]
    assert params["limit"]["schema"]["maximum"] == 200
    assert params["limit"]["schema"]["minimum"] == 1


def test_unknown_genre_summary_is_404(test_app):
    with patch(SUMMARY_FN, return_value=None) as summary:
        resp = test_app.get("/api/me/facets/genre/nope/summary")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Facet not found"}
    assert summary.call_args.args == (1, "genre", "nope")


def test_unknown_genre_summary_is_404_against_the_database(pg_db, test_app):
    # Unpatched: the genre resolver finds no local genre for the slug, so the
    # query returns None and the route answers 404 (the UI hides the line).
    resp = test_app.get("/api/me/facets/genre/no-such-genre/summary")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Facet not found"}


def test_an_encoded_slash_in_the_slug_never_reaches_the_handler(test_app):
    # The ASGI server decodes %2F before routing, so ``a%2Fb`` becomes two
    # path segments and matches no route: Starlette's own 404 ("Not Found"),
    # not the handler's "Facet not found". Slugs never contain a slash.
    with patch(SUMMARY_FN, return_value=SUMMARY) as summary:
        resp = test_app.get("/api/me/facets/scene/a%2Fb/summary")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Not Found"}
    summary.assert_not_called()

    with patch(ARTISTS_FN, return_value=[]) as artists:
        resp = test_app.get("/api/me/facets/scene/a%2Fb/artists?filter=heard")
    assert resp.status_code == 404
    artists.assert_not_called()


@pytest.mark.parametrize(
    ("raw", "decoded"),
    [("caf%C3%A9", "café"), ("a%20b", "a b"), ("a.b", "a.b")],
)
def test_special_characters_reach_the_query_decoded(test_app, raw, decoded):
    # Percent-encoded characters other than "/" arrive decoded; an unknown
    # slug is the query's None, so the handler's 404.
    with patch(SUMMARY_FN, return_value=None) as summary:
        resp = test_app.get(f"/api/me/facets/scene/{raw}/summary")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Facet not found"}
    assert summary.call_args.args == (1, "scene", decoded)
