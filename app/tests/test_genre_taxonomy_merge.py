from uuid import uuid4

from sqlalchemy import text

from crate.db.jobs.global_catalog_genres import project_source_genre_assertions
from crate.db.repositories.genres_taxonomy_nodes import upsert_genre_taxonomy_node
from crate.db.tx import read_scope, transaction_scope
from crate.genre_taxonomy import get_genre_catalog, resolve_genre_slug


def test_merge_keeps_aliases_relations_and_catalog_memberships(pg_db, test_app):
    artist_name = "Genre Merge Artist"
    artist_uid = str(uuid4())
    mbid = str(uuid4())
    pg_db.upsert_artist({"name": artist_name})
    with transaction_scope() as session:
        source = upsert_genre_taxonomy_node(
            "synth-pop", name="Synth Pop", musicbrainz_mbid=mbid, session=session
        )
        target_id = session.execute(
            text("SELECT id FROM genre_taxonomy_nodes WHERE slug = 'synthpop'")
        ).scalar_one()
        raw_id = session.execute(
            text(
                "INSERT INTO genres (name, slug) VALUES ('synth pop', 'synth-pop') "
                "RETURNING id"
            )
        ).scalar_one()
        session.execute(
            text(
                "INSERT INTO artist_genres (artist_name, genre_id) VALUES (:name, :id)"
            ),
            {"name": artist_name, "id": raw_id},
        )
        session.execute(
            text(
                """
                INSERT INTO genre_taxonomy_edges (source_genre_id, target_genre_id, relation_type)
                SELECT :source_id, id, 'parent' FROM genre_taxonomy_nodes WHERE slug = 'pop'
                UNION ALL
                SELECT id, :source_id, 'influenced_by' FROM genre_taxonomy_nodes WHERE slug = 'techno'
                UNION ALL
                SELECT :source_id, :target_id, 'related'
                """
            ),
            {"source_id": source["id"], "target_id": target_id},
        )
        catalog_source_id = session.execute(
            text(
                """
                INSERT INTO global_catalog_sources (
                    entity_type, global_entity_uid, source_kind, node_uid,
                    remote_entity_uid, match_key
                )
                VALUES ('artist', :artist_uid, 'federated', :node_uid, 'merge-artist', 'merge-artist')
                RETURNING id
                """
            ),
            {"artist_uid": artist_uid, "node_uid": str(uuid4())},
        ).scalar_one()
        project_source_genre_assertions(
            session,
            source_id=catalog_source_id,
            entity_type="artist",
            global_entity_uid=artist_uid,
            source_kind="federated",
            source_revision="test",
            assertions=[{"raw_label": "synth pop"}],
        )
    assert resolve_genre_slug("synth pop") == "synth-pop"

    url = "/api/genres/taxonomy/synth-pop/merge"
    payload = {"target_slug": "synthpop"}
    expected = {"ok": True, "source_slug": "synth-pop", "target_slug": "synthpop"}
    response = test_app.post(url, json=payload)
    assert response.status_code == 200, response.text
    assert response.json() == expected
    assert test_app.post(url, json=payload).json() == expected
    assert (
        resolve_genre_slug("synth pop") == resolve_genre_slug("synth-pop") == "synthpop"
    )
    catalog = get_genre_catalog()
    assert "synth-pop" not in catalog
    assert set(catalog["synthpop"]["parents"]) == {"electronic", "pop"}
    assert "synthpop" in catalog["techno"]["influenced_by"]
    assert "synthpop" not in catalog["synthpop"]["related"]
    assert "facets" not in catalog["synthpop"]

    with read_scope() as session:
        assert (
            session.execute(
                text("SELECT genre_id FROM artist_genres WHERE artist_name = :name"),
                {"name": artist_name},
            ).scalar_one()
            == raw_id
        )
        canonical = session.execute(
            text(
                "SELECT musicbrainz_mbid, global_genre_uid FROM genre_taxonomy_nodes WHERE id = :id"
            ),
            {"id": target_id},
        ).one()
        assert canonical.musicbrainz_mbid == mbid
        assert (
            session.execute(
                text(
                    """
                SELECT global_genre_uid FROM global_catalog_entity_genres
                WHERE global_entity_uid = :artist_uid
                """
                ),
                {"artist_uid": artist_uid},
            ).scalar_one()
            == canonical.global_genre_uid
        )
        assertions = session.execute(
            text(
                """
                SELECT global_genre_uid, raw_label, invalidated_at IS NULL
                FROM global_catalog_genre_assertions
                WHERE source_id = :source_id ORDER BY id
                """
            ),
            {"source_id": catalog_source_id},
        ).all()
        assert len(assertions) == 2
        assert assertions[0][1:] == ("synth pop", False)
        assert assertions[1] == (canonical.global_genre_uid, "synth pop", True)


def test_merge_rejects_core_sources_and_rolls_back_a_parent_cycle(pg_db, test_app):
    with transaction_scope() as session:
        nodes = [
            upsert_genre_taxonomy_node(slug, session=session)
            for slug in ("merge-source", "merge-middle", "merge-target")
        ]
        session.execute(
            text(
                """
                INSERT INTO genre_taxonomy_edges (source_genre_id, target_genre_id, relation_type)
                VALUES (:source, :middle, 'parent'), (:middle, :target, 'parent')
                """
            ),
            dict(zip(("source", "middle", "target"), (node["id"] for node in nodes))),
        )
    core = test_app.post(
        "/api/genres/taxonomy/synthpop/merge", json={"target_slug": "electronic"}
    )
    assert core.status_code == 409
    cycle = test_app.post(
        "/api/genres/taxonomy/merge-source/merge", json={"target_slug": "merge-target"}
    )
    assert cycle.status_code == 409
    assert "cycle" in cycle.json()["detail"]
    assert resolve_genre_slug("merge source") == "merge-source"
    assert get_genre_catalog()["merge-source"]["parents"] == ["merge-middle"]


def test_merge_moves_source_node_facets_to_the_target(pg_db, test_app):
    from crate.db.repositories.genres_taxonomy_facets import (
        replace_genre_taxonomy_facets,
    )

    upsert_genre_taxonomy_node("facet-merge-source", name="Facet Merge Source")
    upsert_genre_taxonomy_node("facet-merge-target", name="Facet Merge Target")
    shared = {"dimension": "era", "name": "1980s"}
    replace_genre_taxonomy_facets(
        "facet-merge-source", [shared, {"dimension": "origin", "name": "East Bay"}]
    )
    replace_genre_taxonomy_facets(
        "facet-merge-target", [shared, {"dimension": "mood", "name": "Urgent"}]
    )

    response = test_app.post(
        "/api/genres/taxonomy/facet-merge-source/merge",
        json={"target_slug": "facet-merge-target"},
    )
    assert response.status_code == 200, response.text

    with read_scope() as session:
        facets = session.execute(
            text(
                """
                SELECT facet.dimension, facet.slug
                FROM genre_taxonomy_node_facets node_facet
                JOIN genre_taxonomy_nodes node ON node.id = node_facet.genre_id
                JOIN genre_taxonomy_facet_values facet
                  ON facet.id = node_facet.facet_id
                WHERE node.slug = 'facet-merge-target'
                ORDER BY facet.dimension, facet.slug
                """
            )
        ).all()
    assert [tuple(row) for row in facets] == [
        ("era", "1980s"),
        ("mood", "urgent"),
        ("origin", "east-bay"),
    ]
