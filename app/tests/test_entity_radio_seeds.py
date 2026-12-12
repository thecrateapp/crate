import pytest
from crate.db.queries.artist_facets import get_artists_for_facet
from crate.db.queries.paths_endpoint_queries import resolve_endpoint_label
from crate.db.repositories.entities import assign_artist, create_entity
from crate.db.tx import transaction_scope

from tests.test_entities_migration import insert_artist


@pytest.mark.parametrize(
    ("kind", "name", "attrs"),
    [
        ("scene", "Canterbury Scene", {"kind": "collective"}),
        ("label", "Factory Records", {}),
    ],
)
def test_scene_and_label_facet_seeds_resolve_members_and_name(pg_db, kind, name, attrs):
    entity = create_entity(kind, {"name": name, **attrs}, source="manual")
    with transaction_scope() as session:
        artist_id = insert_artist(session, "seed-member")
    assign_artist(kind, artist_id, entity["slug"], source="manual")

    assert get_artists_for_facet(kind, entity["slug"]) == [
        {"artist_id": artist_id, "artist_name": "seed-member"}
    ]
    assert resolve_endpoint_label("facet", f"{kind}:{entity['slug']}") == (
        f"{kind}: {name}"
    )
    assert get_artists_for_facet(kind, "no-such-entity") == []
    assert (
        resolve_endpoint_label("facet", f"{kind}:no-such-entity")
        == f"{kind}: no-such-entity"
    )
