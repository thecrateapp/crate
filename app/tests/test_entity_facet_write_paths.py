import pytest
from crate.catalog_brain.client import FacetValue
from crate.catalog_brain.mapping import artist_facets
from crate.db.queries.entities import get_artist_entities, get_entity
from crate.db.repositories.artist_facet_values import merge_artist_facet_values
from crate.db.repositories.artist_facets import replace_artist_facets
from crate.db.repositories.entities import create_entity

from tests.test_catalog_facets_repository import _apply, _artist, _change, _value

MBID = "52482ccf-775e-4454-b110-a064d945aa90"


def test_replace_artist_facets_rejects_scene(pg_db):
    artist = _artist()
    with pytest.raises(ValueError, match="/api/scenes"):
        replace_artist_facets(artist, [{"type": "scene", "value": "East Bay Punk"}])


def test_facet_value_merge_rejects_label(pg_db, test_app):
    with pytest.raises(ValueError, match="/api/labels"):
        merge_artist_facet_values("label", "sst", "mute")
    reply = test_app.post(
        "/api/genres/taxonomy/facets/merge",
        json={"dimension": "label", "source_slug": "sst", "target_slug": "mute"},
    )
    assert reply.status_code == 422
    assert "/api/labels" in reply.json()["detail"]


def test_catalog_mapping_drops_scene_values():
    values = [
        FacetValue(
            "scene", "canterbury-scene", "Canterbury Scene", "high", (), None, None
        ),
        FacetValue("label", "sst", "SST", "high", (), None, None),
    ]
    assert [row["dimension"] for row in artist_facets(values)] == ["label"]


def test_apply_batch_creates_label_entity_for_new_mbid(pg_db):
    artist = _artist()
    _apply(
        [
            _change(
                artist,
                "label",
                "old-label",
                "add",
                after=_value("old-label", label_mbid=MBID),
            )
        ]
    )
    label = get_entity("label", "old-label")
    assert (label["musicbrainz_mbid"], label["source"], label["reviewed"]) == (
        MBID,
        "migrated",
        False,
    )


def test_apply_batch_reuses_label_entity_for_known_mbid(pg_db):
    artist = _artist()
    entity = create_entity(
        "label", {"name": "Canonical", "musicbrainz_mbid": MBID}, source="seed"
    )
    _apply(
        [
            _change(
                artist,
                "label",
                "old-label",
                "add",
                after=_value("old-label", label_mbid=MBID),
            )
        ]
    )
    assert get_entity("label", "canonical")["id"] == entity["id"]
    assert get_entity("label", "old-label") is None
    assert [label["slug"] for label in get_artist_entities(artist)["labels"]] == [
        "canonical"
    ]


def test_facet_readers_resolve_entity_aliases(pg_db):
    from crate.db.queries.artist_facets import (
        get_artists_for_facet,
        resolve_artist_facet_slug,
    )
    from crate.db.repositories.entities import assign_artist

    artist = _artist()
    entity = create_entity(
        "scene",
        {
            "name": "Canterbury Scene",
            "kind": "collective",
            "aliases": ["Canterbury Sound"],
        },
        source="seed",
    )
    assign_artist("scene", artist, entity["slug"], source="manual")
    assert resolve_artist_facet_slug("scene", "canterbury-sound") == entity["slug"]
    assert get_artists_for_facet("scene", "canterbury-sound") == [
        {"artist_id": artist, "artist_name": "Catalog Repo Artist"}
    ]
