from contextlib import contextmanager


class _Result:
    def __init__(self, *, scalar_value=None, rows=None):
        self.scalar_value = scalar_value
        self.rows = rows or []

    def scalar(self):
        return self.scalar_value

    def mappings(self):
        return self

    def all(self):
        return self.rows


def test_local_catalog_genres_aggregate_aliases(monkeypatch):
    from crate.db.queries import catalog_local_browse

    monkeypatch.setattr(
        catalog_local_browse,
        "get_all_genres",
        lambda: [
            {
                "slug": "post-punk",
                "name": "Post-punk",
                "canonical_slug": "post-punk",
                "canonical_name": "post-punk",
                "artist_count": 2,
                "album_count": 3,
            },
            {
                "slug": "postpunk",
                "name": "Postpunk",
                "canonical_slug": "post-punk",
                "canonical_name": "post-punk",
                "artist_count": 1,
                "album_count": 4,
            },
        ],
    )

    assert catalog_local_browse.list_local_catalog_genres() == [
        {
            "global_genre_uid": None,
            "canonical_slug": "post-punk",
            "canonical_name": "post-punk",
            "entity_count": 10,
            "artist_count": 3,
            "album_count": 7,
            "track_count": 0,
        }
    ]


def test_local_genre_detail_keeps_catalog_contract(monkeypatch):
    from crate.db.queries import catalog_local_browse

    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        catalog_local_browse,
        "get_genre_detail",
        lambda slug, include_global_entities: (
            calls.append((slug, include_global_entities))
            or {"id": 4, "name": "Post-punk", "slug": "post-punk"}
        ),
    )
    monkeypatch.setattr(
        catalog_local_browse,
        "get_core_taxonomy_descriptor",
        lambda: {
            "taxonomy_id": "crate-core",
            "version": "1.0.0",
            "digest": "sha256:test",
        },
    )

    detail = catalog_local_browse.get_local_catalog_genre_detail("post-punk")

    assert detail is not None
    assert detail["taxonomy"] == {
        "id": "crate-core",
        "version": "1.0.0",
        "digest": "sha256:test",
    }
    assert detail["artists"] == []
    assert detail["albums"] == []
    assert detail["shows"] == []
    assert calls == [("post-punk", False)]


def test_local_decade_artists_serializes_canonical_page(monkeypatch):
    from crate.db.queries import catalog_local_browse

    class _Session:
        def __init__(self):
            self.results = iter(
                [
                    _Result(scalar_value=1),
                    _Result(
                        rows=[
                            {
                                "id": 7,
                                "entity_uid": "local-high-vis",
                                "slug": "high-vis",
                                "name": "High Vis",
                                "album_count": 2,
                                "track_count": 20,
                                "total_size": 1024,
                                "formats_json": ["flac"],
                                "primary_format": "flac",
                                "has_photo": True,
                            }
                        ]
                    ),
                ]
            )

        def execute(self, *_args, **_kwargs):
            return next(self.results)

    @contextmanager
    def fake_read_scope():
        yield _Session()

    monkeypatch.setattr(catalog_local_browse, "read_scope", fake_read_scope)

    page = catalog_local_browse.get_local_decade_artists(
        decade_start=2020,
        decade_end=2029,
        page=1,
        per_page=50,
    )

    assert page["total"] == 1
    assert page["items"][0] == {
        "id": 7,
        "entity_uid": "local-high-vis",
        "local_artist_entity_uid": "local-high-vis",
        "global_uid": None,
        "global_artist_uid": None,
        "slug": "high-vis",
        "name": "High Vis",
        "albums": 2,
        "tracks": 20,
        "total_size_mb": 0,
        "formats": ["flac"],
        "primary_format": "flac",
        "has_photo": True,
        "has_issues": False,
        "popularity": None,
        "popularity_score": None,
        "popularity_confidence": None,
        "availability": {
            "catalog": True,
            "stream": True,
            "import": False,
            "local": True,
            "remote": False,
            "healthy": True,
        },
    }


def _seed_canonical_genre_with_raw_tags(pg_db) -> None:
    from sqlalchemy import text

    from crate.db.tx import transaction_scope
    from crate.genre_taxonomy import invalidate_runtime_taxonomy_cache

    for name in ("Wave One", "Wave Two", "Wave Three"):
        pg_db.upsert_artist({"name": name})
    pg_db.set_artist_genres("Wave One", [("obscure tag wave", 1.0, "test")])
    pg_db.set_artist_genres("Wave Two", [("obscure tag wave", 0.9, "test")])
    pg_db.set_artist_genres("Wave Three", [("rare wave", 1.0, "test")])
    with transaction_scope() as session:
        node_id = session.execute(
            text(
                """
                INSERT INTO genre_taxonomy_nodes (slug, name, taxonomy_id, origin)
                VALUES ('canon-wave', 'Canon Wave', 'crate-core', 'core')
                RETURNING id
                """
            )
        ).scalar_one()
        for alias_slug in ("obscure-tag-wave", "rare-wave"):
            session.execute(
                text(
                    """
                    INSERT INTO genre_taxonomy_aliases (alias_slug, alias_name, genre_id)
                    VALUES (:alias_slug, :alias_name, :genre_id)
                    """
                ),
                {
                    "alias_slug": alias_slug,
                    "alias_name": alias_slug.replace("-", " "),
                    "genre_id": node_id,
                },
            )
    invalidate_runtime_taxonomy_cache()


def test_local_genre_detail_still_opens_a_raw_genre_slug(pg_db):
    from crate.db.queries.catalog_local_browse import get_local_catalog_genre_detail

    _seed_canonical_genre_with_raw_tags(pg_db)

    detail = get_local_catalog_genre_detail("rare-wave")

    assert detail is not None
    assert detail["slug"] == "rare-wave"
    assert [artist["artist_name"] for artist in detail["artists"]] == ["Wave Three"]


def test_local_genre_detail_resolves_a_canonical_taxonomy_slug(pg_db):
    from crate.db.queries.catalog_local_browse import get_local_catalog_genre_detail

    _seed_canonical_genre_with_raw_tags(pg_db)

    detail = get_local_catalog_genre_detail("canon-wave")

    # No raw genre carries the canonical slug: the strongest raw alias opens instead.
    assert detail is not None
    assert detail["slug"] == "obscure-tag-wave"
    assert detail["canonical_slug"] == "canon-wave"
    assert sorted(artist["artist_name"] for artist in detail["artists"]) == [
        "Wave One",
        "Wave Two",
    ]


def test_local_genre_detail_unknown_slug_is_still_missing(pg_db):
    from crate.db.queries.catalog_local_browse import get_local_catalog_genre_detail

    _seed_canonical_genre_with_raw_tags(pg_db)

    assert get_local_catalog_genre_detail("no-such-wave") is None
