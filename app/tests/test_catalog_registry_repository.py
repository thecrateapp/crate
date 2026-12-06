"""The registry mirror: replacing a version, pruning, usage and filtered reads."""

from __future__ import annotations

from uuid import uuid4

import pytest
from crate.db.tx import transaction_scope
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.conftest import PG_AVAILABLE

pg_only = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")


@pytest.fixture(autouse=True)
def _clean_registry(pg_db):
    def clean() -> None:
        with transaction_scope() as session:
            session.execute(text("DELETE FROM catalog_registry_entries"))
            session.execute(
                text("DELETE FROM settings WHERE key = 'catalog_registry.last_sync'")
            )

    clean()
    yield
    clean()


def _entry(kind: str, key: str, **extra: object) -> dict:
    return {
        "kind": kind,
        "entry_key": key,
        "state": "published",
        "slug": key,
        "name": key.replace("-", " ").title(),
        "mark": "fixed" if kind == "scene" else None,
        "record": {"facet": key},
        "evidence": {"artists": 1},
        **extra,
    }


def _versions() -> dict[str, int]:
    with transaction_scope() as session:
        rows = session.execute(
            text(
                "SELECT catalog_version, COUNT(*) FROM catalog_registry_entries "
                "GROUP BY catalog_version"
            )
        ).all()
    return {version: count for version, count in rows}


@pg_only
def test_replace_version_swaps_only_that_version():
    from crate.db.repositories.catalog_registry import replace_version

    replace_version("v1", [_entry("label", "factory"), _entry("scene", "madchester")])
    replace_version("v2", [_entry("label", "factory")])
    result = replace_version("v2", [_entry("label", "mute"), _entry("label", "rough")])

    assert _versions() == {"v1": 2, "v2": 2}
    assert result["inserted"] == 2


@pg_only
def test_failed_replace_keeps_previous_rows():
    from crate.db.repositories.catalog_registry import replace_version

    replace_version("v1", [_entry("label", "factory")])
    replace_version("v2", [_entry("label", "mute")])
    broken = [_entry("label", "rough"), _entry("label", "rough")]  # duplicate key

    with pytest.raises(IntegrityError):
        replace_version("v2", broken)

    assert _versions() == {"v1": 1, "v2": 1}


@pg_only
def test_prune_keeps_two_newest_versions():
    from crate.db.repositories.catalog_registry import replace_version

    for version in ("2026-12-01", "2026-12-02", "2026-12-03"):
        replace_version(version, [_entry("label", "factory")])

    assert set(_versions()) == {"2026-12-02", "2026-12-03"}


@pg_only
def test_record_sync_and_last_sync_round_trip():
    from crate.db.queries.catalog_registry import current_version, last_sync
    from crate.db.repositories.catalog_registry import record_sync

    assert last_sync() is None
    assert current_version() is None

    record_sync(
        "ok",
        catalog_version="v1",
        registry_hash="h1",
        counts={"labels": 3, "scenes": 2},
    )
    record_sync("error", catalog_version=None, registry_hash=None, error_code="timeout")

    state = last_sync()
    assert state is not None
    assert state["status"] == "error"
    assert state["error_code"] == "timeout"
    # An error does not move the version the tabs read.
    assert current_version() == "v1"
    with pytest.raises(ValueError):
        record_sync("nonsense", catalog_version=None, registry_hash=None)


@pg_only
def test_entries_filter_by_state_mark_and_query():
    from crate.db.queries.catalog_registry import entries, entry
    from crate.db.repositories.catalog_registry import replace_version

    replace_version(
        "v1",
        [
            _entry("label", "factory"),
            _entry("label", "mute-records"),
            _entry("label", "cand-1", state="candidate", slug=None, name="Cand One"),
            _entry("scene", "madchester", mark="fixed"),
            _entry("scene", "c86", mark="tag_only"),
            _entry("scene", "baggy", mark="reviewed"),
        ],
    )

    everything = entries("label", catalog_version="v1", limit=10, offset=0)
    assert everything["total"] == 3
    published = entries(
        "label", catalog_version="v1", state="published", limit=10, offset=0
    )
    assert [item["entry_key"] for item in published["items"]] == [
        "factory",
        "mute-records",
    ]
    assert (
        entries("label", catalog_version="v1", q="mute", limit=10, offset=0)["total"]
        == 1
    )
    tag_only = entries(
        "scene", catalog_version="v1", mark="tag_only", limit=10, offset=0
    )
    assert [item["entry_key"] for item in tag_only["items"]] == ["c86"]
    page = entries("scene", catalog_version="v1", limit=2, offset=2)
    assert page["total"] == 3 and len(page["items"]) == 1
    assert entry("label", "factory", catalog_version="v1")["record"] == {
        "facet": "factory"
    }
    assert entry("label", "nope", catalog_version="v1") is None
    assert entry("label", "factory", catalog_version="other") is None


def _artist(session, name: str) -> int:
    return session.execute(
        text("INSERT INTO library_artists (name, slug) VALUES (:n, :s) RETURNING id"),
        {"n": name, "s": f"{name.lower().replace(' ', '-')}-{uuid4().hex[:8]}"},
    ).scalar_one()


def _catalog_row(session, artist_id, slug, *, active=True, dimension="scene"):
    session.execute(
        text(
            "INSERT INTO library_artist_catalog_facets (artist_id, dimension, slug, "
            "name, confidence, sources, active, catalog_version) VALUES "
            "(:a, :d, :s, :s, 'high', '[]'::jsonb, :active, 'v1')"
        ),
        {"a": artist_id, "d": dimension, "s": slug, "active": active},
    )


@pg_only
def test_crate_usage_counts_each_path_separately():
    from crate.db.queries.catalog_registry import crate_usage

    token = uuid4().hex[:6]
    slug = f"usage-{token}"
    with transaction_scope() as session:
        active_artist = _artist(session, f"Usage Active {token}")
        inactive_artist = _artist(session, f"Usage Inactive {token}")
        manual_artist = _artist(session, f"Usage Manual {token}")
        ai_artist = _artist(session, f"Usage Ai {token}")
        _catalog_row(session, active_artist, slug)
        _catalog_row(session, inactive_artist, slug, active=False)
        for artist_id, provenance in (
            (manual_artist, "manual"),
            (ai_artist, "ai_inference"),
        ):
            session.execute(
                text(
                    "INSERT INTO library_artist_facets (artist_id, dimension, slug, "
                    "name, confidence, provenance) VALUES (:a, 'scene', :s, :s, "
                    "'high', :p)"
                ),
                {"a": artist_id, "s": slug, "p": provenance},
            )

    usage = crate_usage("scene", [slug, "missing-slug"])

    assert usage[slug]["catalog_active"] == 1
    assert usage[slug]["catalog_inactive"] == 1
    assert usage[slug]["curated"] == {"manual": 1, "ai_inference": 1}
    assert usage[slug]["hybrid_tag"] == 0
    assert usage["missing-slug"] == {
        "catalog_active": 0,
        "catalog_inactive": 0,
        "curated": {},
        "hybrid_tag": 0,
    }


@pg_only
def test_usage_counts_catalog_rows_under_their_canonical_alias():
    from crate.db.queries.catalog_registry import crate_usage

    token = uuid4().hex[:6]
    canonical, alias = f"canon-{token}", f"alias-{token}"
    with transaction_scope() as session:
        facet_id = session.execute(
            text(
                "INSERT INTO genre_taxonomy_facet_values (dimension, slug, name) "
                "VALUES ('scene', :s, :s) RETURNING id"
            ),
            {"s": canonical},
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO genre_taxonomy_facet_aliases "
                "(dimension, alias_slug, alias_name, facet_id) "
                "VALUES ('scene', :a, :a, :f)"
            ),
            {"a": alias, "f": facet_id},
        )
        artist_id = _artist(session, f"Alias Usage {token}")
        _catalog_row(session, artist_id, alias)

    usage = crate_usage("scene", [canonical])

    assert usage[canonical]["catalog_active"] == 1


@pg_only
def test_hybrid_tag_usage_and_tag_links():
    from crate.db.queries.catalog_registry import crate_usage, hybrid_tags_for

    from tests.test_artist_facets import _insert_artist, _seed_hybrid_tag

    token = uuid4().hex[:6]
    tag = f"hyb-tag-{token}"
    scene_name = f"Hyb Scene {token}"
    genre_id = _seed_hybrid_tag(tag, [{"dimension": "scene", "name": scene_name}])
    slug = scene_name.lower().replace(" ", "-")
    with transaction_scope() as session:
        _insert_artist(session, f"Hyb Artist {token}", f"hyb-artist-{token}")
        session.execute(
            text("INSERT INTO artist_genres (artist_name, genre_id) VALUES (:n, :g)"),
            {"n": f"Hyb Artist {token}", "g": genre_id},
        )

    tags = hybrid_tags_for("scene", slug)

    assert [item["slug"] for item in tags] == [tag]
    assert crate_usage("scene", [slug])[slug]["hybrid_tag"] == 1
