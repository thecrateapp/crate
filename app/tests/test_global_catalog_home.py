import uuid

import pytest
from sqlalchemy import text

import crate.db.home_builder_upcoming_artists as home_builder_upcoming_artists
import crate.db.home_builder_global_recommendations as home_builder_global_recommendations
import crate.db.home_builder_recent_activity as home_builder_recent_activity
import crate.db.home_builder_track_payloads as home_builder_track_payloads
import crate.db.home_personalized_discovery as home_personalized_discovery
import crate.db.queries.radio_stations as radio_stations
from tests.conftest import PG_AVAILABLE


@pytest.fixture(autouse=True)
def _no_facet_mix_seeds(monkeypatch):
    """These Home tests stub every other read; keep the facet profile read stubbed too."""
    import crate.db.home_builder_mix_generation as mix_generation
    import crate.db.home_personalized_collections as personalized_collections

    monkeypatch.setattr(mix_generation, "_facet_mix_seeds", lambda *_a, **_k: [])
    monkeypatch.setattr(
        personalized_collections, "_facet_mix_seeds", lambda *_a, **_k: []
    )


def test_recent_global_artists_uses_canonical_catalog(monkeypatch):
    monkeypatch.setattr(
        home_builder_upcoming_artists,
        "list_recent_global_collection_artists",
        lambda limit: [
            {
                "artist_id": None,
                "global_artist_uid": "artist-global",
                "artist_entity_uid": None,
                "artist_slug": None,
                "artist_name": "Rival Schools",
                "album_count": 1,
                "track_count": 12,
                "has_photo": True,
                "photo_url": "/api/catalog/artists/artist-global/photo",
            }
        ],
    )

    assert home_builder_upcoming_artists._build_recent_global_artists(7) == [
        {
            "id": None,
            "global_artist_uid": "artist-global",
            "entity_uid": None,
            "slug": None,
            "name": "Rival Schools",
            "album_count": 1,
            "track_count": 12,
            "has_photo": True,
            "photo_url": "/api/catalog/artists/artist-global/photo",
        }
    ]


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")
def test_recent_global_artists_order_by_catalog_arrival(pg_db):
    from crate.db.tx import transaction_scope

    older_artist_uid = str(uuid.uuid4())
    newer_artist_uid = str(uuid.uuid4())
    with transaction_scope() as session:
        session.execute(
            text(
                """
                INSERT INTO global_catalog_artists
                    (global_artist_uid, canonical_name, sort_name, normalized_name)
                VALUES
                    (CAST(:older_artist_uid AS uuid), 'Alpha Archive', 'Alpha Archive', 'alpha archive'),
                    (CAST(:newer_artist_uid AS uuid), 'Zulu Latest', 'Zulu Latest', 'zulu latest')
                """
            ),
            {
                "older_artist_uid": older_artist_uid,
                "newer_artist_uid": newer_artist_uid,
            },
        )
        session.execute(
            text(
                """
                INSERT INTO global_catalog_sources
                    (
                        entity_type,
                        global_entity_uid,
                        source_kind,
                        local_id,
                        match_key,
                        created_at
                    )
                VALUES
                    ('artist', CAST(:older_artist_uid AS uuid), 'local', 900001, 'alpha-archive', '2026-07-01T12:00:00+00:00'),
                    ('artist', CAST(:newer_artist_uid AS uuid), 'local', 900002, 'zulu-latest', '2026-07-29T12:00:00+00:00')
                """
            ),
            {
                "older_artist_uid": older_artist_uid,
                "newer_artist_uid": newer_artist_uid,
            },
        )

    artists = home_builder_upcoming_artists._build_recent_global_artists(2)

    assert [artist["name"] for artist in artists] == [
        "Zulu Latest",
        "Alpha Archive",
    ]


def test_home_suggested_albums_merges_global_catalog_and_dedupes(monkeypatch):
    monkeypatch.setattr(
        home_personalized_discovery,
        "_build_suggested_albums",
        lambda recent_releases, limit: [
            {
                "album_id": 9,
                "artist_name": "High Vis",
                "album_name": "Blending",
            },
            {
                "album_id": 10,
                "artist_name": "Fiddlehead",
                "album_name": "Death Is Nothing To Us",
            },
        ],
    )
    monkeypatch.setattr(
        home_personalized_discovery,
        "global_suggested_albums",
        lambda limit: [
            {
                "album_id": None,
                "global_album_uid": "global-blending",
                "global_artist_uid": "global-high-vis",
                "album_entity_uid": None,
                "slug": None,
                "artist_name": "High Vis",
                "artist_id": None,
                "artist_entity_uid": None,
                "artist_slug": None,
                "album_name": "Blending",
                "year": "2022",
                "cover_url": "/api/catalog/albums/global-blending/cover",
            },
            {
                "album_id": None,
                "global_album_uid": "global-pedals",
                "global_artist_uid": "global-rival-schools",
                "album_entity_uid": None,
                "slug": None,
                "artist_name": "Rival Schools",
                "artist_id": None,
                "artist_entity_uid": None,
                "artist_slug": None,
                "album_name": "Pedals",
                "year": "2011",
                "cover_url": "/api/catalog/albums/global-pedals/cover",
            },
        ],
    )

    albums = home_personalized_discovery._build_home_suggested_albums([], 3)

    assert [album["album_name"] for album in albums] == [
        "Blending",
        "Pedals",
        "Death Is Nothing To Us",
    ]
    assert albums[0]["global_album_uid"] == "global-blending"
    assert albums[1]["global_album_uid"] == "global-pedals"


def test_home_suggested_albums_orders_catalog_by_public_release_date(monkeypatch):
    monkeypatch.setattr(
        home_personalized_discovery,
        "_build_suggested_albums",
        lambda recent_releases, limit: [
            {
                "album_id": 9,
                "artist_name": "Local Artist",
                "album_name": "Newest Local Album",
                "release_date": "2026-08-12",
            }
        ],
    )
    monkeypatch.setattr(
        home_personalized_discovery,
        "global_suggested_albums",
        lambda limit: [
            {
                "global_album_uid": "global-older",
                "artist_name": "Remote Artist",
                "album_name": "Older Public Album",
                "release_date": "2026-08-01",
            }
        ],
    )

    albums = home_personalized_discovery._build_home_suggested_albums([], 2)

    assert [album["album_name"] for album in albums] == [
        "Newest Local Album",
        "Older Public Album",
    ]


def test_global_suggested_albums_preserves_public_release_date(monkeypatch):
    monkeypatch.setattr(
        home_builder_global_recommendations,
        "list_global_collection_albums",
        lambda limit: [
            {
                "id": None,
                "global_album_uid": "global-latest",
                "global_artist_uid": "global-artist",
                "album_entity_uid": None,
                "slug": None,
                "artist": "Remote Artist",
                "artist_id": None,
                "artist_entity_uid": None,
                "artist_slug": None,
                "name": "Latest Public Album",
                "year": "2026",
                "release_date": "2026-08-14",
                "cover_url": "/api/catalog/albums/global-latest/cover",
            }
        ],
    )

    albums = home_builder_global_recommendations.global_suggested_albums(1)

    assert albums[0]["release_date"] == "2026-08-14"


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")
def test_global_collection_albums_orders_by_public_release_date(pg_db):
    from crate.db.repositories.global_user_library import list_global_collection_albums
    from crate.db.tx import transaction_scope

    artist_uid = str(uuid.uuid4())
    older_album_uid = str(uuid.uuid4())
    newer_album_uid = str(uuid.uuid4())
    artist_name = f"Home Date Artist {artist_uid[:8]}"

    with transaction_scope() as session:
        session.execute(
            text(
                """
                INSERT INTO global_catalog_artists
                    (global_artist_uid, canonical_name, sort_name, normalized_name)
                VALUES
                    (CAST(:artist_uid AS uuid), :artist_name, :artist_name, :artist_name)
                """
            ),
            {"artist_uid": artist_uid, "artist_name": artist_name},
        )
        session.execute(
            text(
                """
                INSERT INTO global_catalog_albums
                    (
                        global_album_uid,
                        global_artist_uid,
                        canonical_name,
                        normalized_name,
                        artist_name,
                        year,
                        release_date
                    )
                VALUES
                    (
                        CAST(:older_album_uid AS uuid),
                        CAST(:artist_uid AS uuid),
                        'Older Album',
                        'older album',
                        :artist_name,
                        '2026',
                        '2026-01-01'
                    ),
                    (
                        CAST(:newer_album_uid AS uuid),
                        CAST(:artist_uid AS uuid),
                        'Latest Album',
                        'latest album',
                        :artist_name,
                        '2026',
                        '2026-08-14'
                    )
                """
            ),
            {
                "artist_uid": artist_uid,
                "artist_name": artist_name,
                "older_album_uid": older_album_uid,
                "newer_album_uid": newer_album_uid,
            },
        )

    albums = list_global_collection_albums(2000)
    matching = [album for album in albums if album["artist"] == artist_name]

    assert [album["name"] for album in matching[:2]] == [
        "Latest Album",
        "Older Album",
    ]
    assert matching[0]["release_date"] == "2026-08-14"


def test_home_recently_played_preserves_global_catalog_routes(monkeypatch):
    monkeypatch.setattr(
        home_builder_recent_activity,
        "get_play_history",
        lambda user_id, limit: [
            {
                "title": "0151",
                "artist": "High Vis",
                "album": "Blending",
                "global_track_uid": "global-track",
                "global_artist_uid": "global-high-vis",
                "global_album_uid": "global-blending",
                "artist_id": None,
                "artist_entity_uid": None,
                "artist_slug": None,
                "album_id": None,
                "album_entity_uid": None,
                "album_slug": None,
                "played_at": "2026-07-11T10:00:00Z",
            }
        ],
    )
    monkeypatch.setattr(
        home_builder_recent_activity,
        "get_recent_playlist_rows_with_artwork",
        lambda user_id, limit: [],
    )

    items = home_builder_recent_activity.build_recently_played(7, limit=4)

    assert items == [
        {
            "type": "artist",
            "artist_id": None,
            "artist_entity_uid": None,
            "global_artist_uid": "global-high-vis",
            "artist_slug": None,
            "artist_name": "High Vis",
            "subtitle": "Artist",
            "played_at": "2026-07-11T10:00:00Z",
        },
        {
            "type": "album",
            "album_id": None,
            "album_entity_uid": None,
            "global_album_uid": "global-blending",
            "album_slug": None,
            "album_name": "Blending",
            "artist_name": "High Vis",
            "artist_id": None,
            "artist_entity_uid": None,
            "global_artist_uid": "global-high-vis",
            "artist_slug": None,
            "subtitle": "Album",
            "played_at": "2026-07-11T10:00:00Z",
        },
    ]


def test_home_track_payload_preserves_global_catalog_refs():
    payload = home_builder_track_payloads._track_payload(
        {
            "track_id": None,
            "global_track_uid": "global-track",
            "track_entity_uid": None,
            "track_path": "global-track",
            "title": "0151",
            "artist": "High Vis",
            "artist_id": None,
            "global_artist_uid": "global-high-vis",
            "artist_entity_uid": None,
            "artist_slug": None,
            "album": "Blending",
            "album_id": None,
            "global_album_uid": "global-blending",
            "album_entity_uid": None,
            "album_slug": None,
        }
    )

    assert payload["global_track_uid"] == "global-track"
    assert payload["global_artist_uid"] == "global-high-vis"
    assert payload["global_album_uid"] == "global-blending"


def test_home_artwork_preserves_global_catalog_refs():
    rows = [
        {
            "artist": "High Vis",
            "artist_id": None,
            "global_artist_uid": "global-high-vis",
            "artist_entity_uid": None,
            "artist_slug": None,
            "album": "Blending",
            "album_id": None,
            "global_album_uid": "global-blending",
            "album_entity_uid": None,
            "album_slug": None,
        }
    ]

    assert home_builder_track_payloads._artwork_tracks(rows) == [
        {
            "artist": "High Vis",
            "artist_id": None,
            "artist_entity_uid": None,
            "artist_slug": None,
            "album": "Blending",
            "album_id": None,
            "album_entity_uid": None,
            "album_slug": None,
            "global_artist_uid": "global-high-vis",
            "global_album_uid": "global-blending",
        }
    ]
    assert home_builder_track_payloads._artwork_artists(rows) == [
        {
            "artist_name": "High Vis",
            "artist_id": None,
            "artist_entity_uid": None,
            "artist_slug": None,
            "global_artist_uid": "global-high-vis",
        }
    ]


def test_radio_stations_use_global_catalog(monkeypatch):
    monkeypatch.setattr(
        radio_stations,
        "get_cached_home_context",
        lambda *_args, **_kwargs: {
            "top_genres": [],
            "top_artists": [
                {
                    "artist_id": None,
                    "global_artist_uid": "global-high-vis",
                    "artist_name": "High Vis",
                    "play_count": 9,
                    "minutes_listened": 31,
                }
            ],
            "followed": [],
        },
    )
    monkeypatch.setattr(
        radio_stations,
        "list_global_collection_artists",
        lambda limit: [
            {
                "artist_id": None,
                "global_artist_uid": "global-rival-schools",
                "artist_entity_uid": None,
                "artist_slug": None,
                "artist_name": "Rival Schools",
                "has_photo": True,
                "photo_url": "/api/catalog/artists/global-rival-schools/photo",
                "track_count": 12,
                "album_count": 1,
            }
        ],
    )

    payload = radio_stations.get_user_radio_stations(7)

    assert payload["artist_stations"] == [
        {
            "type": "artist",
            "seed_type": "artist",
            "seed_value": "global-high-vis",
            "seed_label": "High Vis",
            "seed_subtitle": "Artist",
            "artist_id": None,
            "global_artist_uid": "global-high-vis",
            "artist_entity_uid": None,
            "artist_slug": None,
            "artist_name": "High Vis",
            "title": "High Vis Radio",
            "subtitle": "",
            "play_count": 9,
            "minutes_listened": 31,
        },
        {
            "type": "artist",
            "seed_type": "artist",
            "seed_value": "global-rival-schools",
            "seed_label": "Rival Schools",
            "seed_subtitle": "Artist",
            "artist_id": None,
            "global_artist_uid": "global-rival-schools",
            "artist_entity_uid": None,
            "artist_slug": None,
            "artist_name": "Rival Schools",
            "title": "Rival Schools Radio",
            "subtitle": "",
            "play_count": 0,
            "minutes_listened": 0,
            "cover_url": "/api/catalog/artists/global-rival-schools/photo",
        },
    ]


def test_global_artist_core_home_playlist_returns_catalog_tracks(monkeypatch):
    from crate.db import home_personalized_collections

    monkeypatch.setattr(
        home_personalized_collections,
        "get_global_radio_seed_tracks",
        lambda seed_type, global_uid, **_: {
            "label": "High Vis",
            "tracks": [
                {
                    "track_id": None,
                    "global_track_uid": "global-track-1",
                    "global_artist_uid": global_uid,
                    "global_album_uid": "global-album-1",
                    "track_entity_uid": None,
                    "track_path": None,
                    "title": "0151",
                    "artist": "High Vis",
                    "artist_id": None,
                    "artist_entity_uid": None,
                    "artist_slug": None,
                    "album": "Blending",
                    "album_id": None,
                    "album_entity_uid": None,
                    "album_slug": None,
                    "duration": 181,
                }
            ],
        },
    )

    payload = home_personalized_collections.get_home_playlist(
        7,
        "core-tracks-global-artist-global-high-vis",
    )

    assert payload["id"] == "core-tracks-global-artist-global-high-vis"
    assert payload["tracks"][0]["global_track_uid"] == "global-track-1"
    assert payload["tracks"][0]["global_artist_uid"] == "global-high-vis"
    assert payload["artwork_tracks"][0]["global_album_uid"] == "global-album-1"


def test_home_recommended_tracks_endpoint_merges_global_tracks(monkeypatch):
    from crate.db import home_personalized_collections

    monkeypatch.setattr(
        home_personalized_collections,
        "get_cached_home_context",
        lambda *_args, **_kwargs: {
            "interest_artists_lower": ["high vis"],
            "top_artists": [{"global_artist_uid": "global-high-vis"}],
            "followed": [],
        },
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "recent_releases_from_context",
        lambda _ctx: [],
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "_build_recommended_tracks",
        lambda *_args, **_kwargs: [],
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "global_artist_uids_from_context",
        lambda _ctx: ["global-high-vis"],
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "global_recommended_track_rows",
        lambda _uids, **_kwargs: [
            {
                "track_id": None,
                "global_track_uid": "global-track-1",
                "global_artist_uid": "global-high-vis",
                "global_album_uid": "global-album-1",
                "track_entity_uid": None,
                "track_path": None,
                "title": "0151",
                "artist": "High Vis",
                "artist_id": None,
                "artist_entity_uid": None,
                "artist_slug": None,
                "album": "Blending",
                "album_id": None,
                "album_entity_uid": None,
                "album_slug": None,
                "duration": 181,
            }
        ],
    )

    payload = home_personalized_collections.get_home_recommended_tracks(7)

    assert payload[0]["global_track_uid"] == "global-track-1"
    assert payload[0]["global_artist_uid"] == "global-high-vis"
    assert payload[0]["global_album_uid"] == "global-album-1"


def test_home_suggested_albums_endpoint_merges_global_albums(monkeypatch):
    from crate.db import home_personalized_collections

    monkeypatch.setattr(
        home_personalized_collections,
        "get_cached_home_context",
        lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "recent_releases_from_context",
        lambda _ctx: [],
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "_build_suggested_albums",
        lambda _recent, _limit: [],
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "global_suggested_albums",
        lambda _limit: [
            {
                "global_album_uid": "global-album-1",
                "global_artist_uid": "global-high-vis",
                "artist_name": "High Vis",
                "album_name": "Blending",
            }
        ],
    )

    payload = home_personalized_collections.get_home_suggested_albums(7)

    assert payload[0]["global_album_uid"] == "global-album-1"
    assert payload[0]["global_artist_uid"] == "global-high-vis"


def test_home_custom_mixes_endpoint_uses_global_tracks_when_local_mix_is_empty(
    monkeypatch,
):
    from crate.db import home_builder_mix_generation, home_personalized_collections

    monkeypatch.setattr(
        home_personalized_collections,
        "get_cached_home_context",
        lambda *_args, **_kwargs: {
            "mix_seed_genres": [],
            "interest_artists_lower": ["high vis"],
            "top_genres_lower": [],
            "top_artists": [{"global_artist_uid": "global-high-vis"}],
            "followed": [],
        },
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "recent_releases_from_context",
        lambda _ctx: [],
    )
    monkeypatch.setattr(
        home_builder_mix_generation,
        "_build_mix_rows",
        lambda *_args, **_kwargs: ("Daily Discovery", "Fresh tracks.", []),
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "_build_mix_rows",
        lambda *_args, **_kwargs: ("Daily Discovery", "Fresh tracks.", []),
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "global_artist_uids_from_context",
        lambda _ctx: ["global-high-vis"],
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "global_recommended_track_rows",
        lambda _uids, **_kwargs: [
            {
                "track_id": None,
                "global_track_uid": "global-track-1",
                "global_artist_uid": "global-high-vis",
                "global_album_uid": "global-album-1",
                "track_entity_uid": None,
                "track_path": None,
                "title": "Guided Tour",
                "artist": "High Vis",
                "artist_id": None,
                "artist_entity_uid": None,
                "artist_slug": None,
                "album": "Guided Tour",
                "album_id": None,
                "album_entity_uid": None,
                "album_slug": None,
                "duration": 265,
            }
        ],
    )

    payload = home_personalized_collections.get_home_mixes(7)

    assert payload[0]["id"] == "daily-discovery"
    assert payload[0]["artwork_tracks"][0]["global_album_uid"] == "global-album-1"
    assert payload[0]["artwork_artists"][0]["global_artist_uid"] == "global-high-vis"


def test_home_custom_mix_detail_merges_global_tracks(monkeypatch):
    from crate.db import home_builder_mix_generation, home_personalized_collections

    monkeypatch.setattr(
        home_personalized_collections,
        "get_cached_home_context",
        lambda *_args, **_kwargs: {
            "interest_artists_lower": ["high vis"],
            "top_genres_lower": [],
            "top_artists": [{"global_artist_uid": "global-high-vis"}],
            "followed": [],
        },
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "recent_releases_from_context",
        lambda _ctx: [],
    )
    monkeypatch.setattr(
        home_builder_mix_generation,
        "_build_mix_rows",
        lambda *_args, **_kwargs: ("Daily Discovery", "Fresh tracks.", []),
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "_build_mix_rows",
        lambda *_args, **_kwargs: ("Daily Discovery", "Fresh tracks.", []),
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "global_artist_uids_from_context",
        lambda _ctx: ["global-high-vis"],
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "global_recommended_track_rows",
        lambda _uids, **_kwargs: [
            {
                "track_id": None,
                "global_track_uid": "global-track-1",
                "global_artist_uid": "global-high-vis",
                "global_album_uid": "global-album-1",
                "track_entity_uid": None,
                "track_path": None,
                "title": "Guided Tour",
                "artist": "High Vis",
                "artist_id": None,
                "artist_entity_uid": None,
                "artist_slug": None,
                "album": "Guided Tour",
                "album_id": None,
                "album_entity_uid": None,
                "album_slug": None,
                "duration": 265,
            }
        ],
    )

    payload = home_personalized_collections.get_home_mix(7, "daily-discovery", limit=8)

    assert payload is not None
    assert payload["tracks"][0]["global_track_uid"] == "global-track-1"
    assert payload["artwork_tracks"][0]["global_album_uid"] == "global-album-1"


def test_home_genre_custom_mix_detail_filters_global_tracks_by_direct_genre(
    monkeypatch,
):
    from crate.db import home_personalized_collections

    monkeypatch.setattr(
        home_personalized_collections,
        "get_cached_home_context",
        lambda *_args, **_kwargs: {
            "interest_artists_lower": ["birds in row"],
            "top_genres_lower": ["screamo"],
            "top_artists": [{"global_artist_uid": "global-high-vis"}],
            "followed": [],
        },
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "recent_releases_from_context",
        lambda _ctx: [],
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "_build_mix_rows",
        lambda *_args, **_kwargs: (
            "screamo mix",
            "Screamo tracks.",
            [
                {
                    "track_id": 10,
                    "track_entity_uid": "local-screamo-track",
                    "track_path": "/music/birds-in-row/local.flac",
                    "title": "Local Screamo Track",
                    "artist": "Birds In Row",
                    "artist_id": 1,
                    "artist_entity_uid": "local-birds",
                    "artist_slug": "birds-in-row",
                    "album": "Local Screamo Album",
                    "album_id": 2,
                    "album_entity_uid": "local-album",
                    "album_slug": "local-screamo-album",
                    "duration": 180,
                    "genres": ["screamo"],
                }
            ],
        ),
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "global_artist_uids_from_context",
        lambda _ctx: ["global-high-vis"],
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "global_recommended_track_rows",
        lambda _uids, **_kwargs: [
            {
                "track_id": None,
                "global_track_uid": "global-high-vis-track",
                "global_artist_uid": "global-high-vis",
                "global_album_uid": "global-high-vis-album",
                "track_entity_uid": None,
                "track_path": None,
                "title": "Guided Tour",
                "artist": "High Vis",
                "artist_id": None,
                "artist_entity_uid": None,
                "artist_slug": None,
                "album": "Guided Tour",
                "album_id": None,
                "album_entity_uid": None,
                "album_slug": None,
                "duration": 265,
                "genres": ["hardcore punk"],
            },
            {
                "track_id": None,
                "global_track_uid": "global-screamo-track",
                "global_artist_uid": "global-screamo-artist",
                "global_album_uid": "global-screamo-album",
                "track_entity_uid": None,
                "track_path": None,
                "title": "Actual Screamo Track",
                "artist": "Screamo Artist",
                "artist_id": None,
                "artist_entity_uid": None,
                "artist_slug": None,
                "album": "Actual Screamo Album",
                "album_id": None,
                "album_entity_uid": None,
                "album_slug": None,
                "duration": 180,
                "genres": ["screamo"],
            },
        ],
    )

    payload = home_personalized_collections.get_home_mix(7, "genre-screamo", limit=8)

    assert payload is not None
    track_global_uids = {
        track.get("global_track_uid")
        for track in payload["tracks"]
        if track.get("global_track_uid")
    }
    assert "global-screamo-track" in track_global_uids
    assert "global-high-vis-track" not in track_global_uids


def test_genre_custom_mix_filters_global_tracks_by_direct_genre():
    from crate.db.home_builder_mix_generation import _build_custom_mix_summaries

    mixes = _build_custom_mix_summaries(
        7,
        mix_seed_genres=[{"slug": "screamo"}],
        interest_artists_lower=[],
        top_genres_lower=[],
        mix_count=3,
        precomputed_mixes={
            "daily-discovery": ("", "", []),
            "my-new-arrivals": ("", "", []),
            "genre-screamo": ("screamo mix", "Screamo tracks.", []),
        },
        global_track_rows=[
            {
                "track_id": None,
                "global_track_uid": "global-high-vis-track",
                "global_artist_uid": "global-high-vis",
                "global_album_uid": "global-high-vis-album",
                "track_entity_uid": None,
                "track_path": None,
                "title": "Guided Tour",
                "artist": "High Vis",
                "artist_id": None,
                "artist_entity_uid": None,
                "artist_slug": None,
                "album": "Guided Tour",
                "album_id": None,
                "album_entity_uid": None,
                "album_slug": None,
                "duration": 265,
                "genres": ["hardcore punk"],
            },
            {
                "track_id": None,
                "global_track_uid": "global-screamo-track",
                "global_artist_uid": "global-screamo-artist",
                "global_album_uid": "global-screamo-album",
                "track_entity_uid": None,
                "track_path": None,
                "title": "Actual Screamo Track",
                "artist": "Screamo Artist",
                "artist_id": None,
                "artist_entity_uid": None,
                "artist_slug": None,
                "album": "Actual Screamo Album",
                "album_id": None,
                "album_entity_uid": None,
                "album_slug": None,
                "duration": 180,
                "genres": ["screamo"],
            },
        ],
    )

    assert len(mixes) == 1
    assert mixes[0]["id"] == "genre-screamo"
    assert mixes[0]["artwork_tracks"] == [
        {
            "artist": "Screamo Artist",
            "artist_id": None,
            "artist_entity_uid": None,
            "artist_slug": None,
            "album": "Actual Screamo Album",
            "album_id": None,
            "album_entity_uid": None,
            "album_slug": None,
            "global_artist_uid": "global-screamo-artist",
            "global_album_uid": "global-screamo-album",
        }
    ]


def test_global_radio_track_payload_preserves_genres():
    from crate.db.queries.global_catalog import _global_radio_track_payload

    payload = _global_radio_track_payload(
        {
            "local_track_id": None,
            "global_track_uid": "global-track",
            "global_artist_uid": "global-artist",
            "global_album_uid": "global-album",
            "local_track_entity_uid": None,
            "canonical_title": "Actual Screamo Track",
            "artist_name": "Screamo Artist",
            "local_artist_id": None,
            "local_artist_entity_uid": None,
            "album_name": "Actual Screamo Album",
            "local_album_id": None,
            "local_album_entity_uid": None,
            "duration_seconds": 180,
            "year": "2026",
            "bpm": None,
            "audio_key": None,
            "audio_scale": None,
            "energy": None,
            "danceability": None,
            "valence": None,
            "bliss_vector": None,
            "availability_json": {},
            "has_local": False,
            "has_remote": True,
            "genres": ["screamo", "post-hardcore"],
        }
    )

    assert payload["genres"] == ["screamo", "post-hardcore"]


def test_home_recently_played_orders_playlists_by_when_they_were_played(
    monkeypatch,
):
    from datetime import datetime, timezone

    monkeypatch.setattr(
        home_builder_recent_activity,
        "get_play_history",
        lambda user_id, limit: [
            {
                "artist": "KNEECAP",
                "album": "FENIAN",
                "artist_id": 3,
                "album_id": 9,
                "played_at": datetime(2026, 10, 6, 21, 15, tzinfo=timezone.utc),
            }
        ],
    )
    monkeypatch.setattr(
        home_builder_recent_activity,
        "get_recent_playlist_rows_with_artwork",
        lambda user_id, limit: [
            {
                "type": "playlist",
                "playlist_id": 15,
                "name": "Deftones",
                "played_at": datetime(2026, 6, 24, 7, 27, tzinfo=timezone.utc),
            }
        ],
    )

    items = home_builder_recent_activity.build_recently_played(1, limit=3)

    assert [item["type"] for item in items] == ["artist", "album", "playlist"]


def test_home_mix_detail_reads_facet_seeds_only_for_facet_mixes(monkeypatch):
    from crate.db import home_personalized_collections

    seed_calls: list[list[str]] = []
    received: list[object] = []
    monkeypatch.setattr(
        home_personalized_collections,
        "get_cached_home_context",
        lambda *_args, **_kwargs: {
            "interest_artists_lower": ["high vis"],
            "top_genres_lower": [],
            "top_artists": [],
            "followed": [],
        },
    )
    monkeypatch.setattr(
        home_personalized_collections, "recent_releases_from_context", lambda _ctx: []
    )
    monkeypatch.setattr(
        home_personalized_collections,
        "_facet_mix_seeds",
        lambda names, **_kwargs: (
            seed_calls.append(list(names))
            or [{"dimension": "scene", "slug": "uk-punk", "name": "uk punk"}]
        ),
    )

    def fake_build(*_args, facet_seeds=None, **_kwargs):
        received.append(facet_seeds)
        return ("", "", [])

    monkeypatch.setattr(home_personalized_collections, "_build_mix_rows", fake_build)
    monkeypatch.setattr(
        home_personalized_collections, "_global_home_track_rows", lambda *_a, **_k: []
    )

    assert home_personalized_collections.get_home_mix(7, "daily-discovery") is None
    assert seed_calls == []
    assert received == [None]

    home_personalized_collections.get_home_mix(7, "facet-scene-uk-punk")
    assert seed_calls == [["high vis"]]
    assert received[-1] == [
        {"dimension": "scene", "slug": "uk-punk", "name": "uk punk"}
    ]
