"""Near what you hear: reviewed scenes next to the ones a user plays, on a small tree."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from crate.db.queries import near_scenes as near_module
from crate.db.queries.near_scenes import near_scenes
from crate.db.repositories.entities import assign_artist, create_entity, set_anchors
from crate.db.tx import read_scope, transaction_scope
from tests.conftest import PG_AVAILABLE

pytestmark = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")


def _artists(names: list[str]) -> dict[str, int]:
    with transaction_scope() as session:
        return {
            name: session.execute(
                text(
                    "INSERT INTO library_artists (slug, name) "
                    "VALUES (:slug, :name) RETURNING id"
                ),
                {"slug": name.lower().replace(" ", "-"), "name": name},
            ).scalar_one()
            for name in names
        }


def _scene(
    name: str,
    *,
    broader: str | None = None,
    reviewed: bool = True,
    members: tuple[str, ...] = (),
    ids: dict[str, int] | None = None,
) -> dict:
    attrs: dict = {"name": name, "kind": "collective", "reviewed": reviewed}
    if broader:
        attrs["broader"] = broader
    entity = create_entity("scene", attrs, source="manual")
    for artist in members:
        assign_artist("scene", (ids or {})[artist], entity["slug"], source="manual")
    return entity


@pytest.fixture
def scene_tree(pg_db):
    """
    electronic (reviewed)
    ├── detroit-techno (heard) ── anchor: tresor
    │   └── berlin-techno (narrower)
    ├── chicago-house (sibling)
    ├── draft-sibling (unreviewed sibling)
    └── empty-sibling (sibling sharing no heard artist)
    anchored-scene (root) ──────── anchor: tresor
    other-label-scene (root) ───── anchor: warp
    unrelated-scene (root)
    """
    ids = _artists(["A", "B", "C", "D", "E"])
    scenes = {
        "electronic": _scene("Electronic", members=("A", "E"), ids=ids),
        "detroit": _scene(
            "Detroit Techno", broader="electronic", members=("A", "B", "C"), ids=ids
        ),
        "chicago": _scene(
            "Chicago House", broader="electronic", members=("A", "B", "D"), ids=ids
        ),
        "draft": _scene(
            "Draft Sibling",
            broader="electronic",
            reviewed=False,
            members=("A", "B", "C"),
            ids=ids,
        ),
        "empty": _scene("Empty Sibling", broader="electronic", members=("D",), ids=ids),
        "berlin": _scene(
            "Berlin Techno", broader="detroit-techno", members=("C", "D"), ids=ids
        ),
        "anchored": _scene("Anchored Scene", members=("C",), ids=ids),
        "other_label": _scene("Other Label Scene", members=("A",), ids=ids),
        "unrelated": _scene("Unrelated Scene", members=("A", "B", "C"), ids=ids),
    }
    create_entity("label", {"name": "Tresor", "reviewed": True}, source="manual")
    create_entity("label", {"name": "Warp", "reviewed": True}, source="manual")
    set_anchors("detroit-techno", ["tresor"])
    set_anchors("anchored-scene", ["tresor"])
    set_anchors("other-label-scene", ["warp"])
    return {key: scene["id"] for key, scene in scenes.items()}


def _by_slug(rows: list[dict]) -> dict[str, dict]:
    return {row["slug"]: row for row in rows}


def test_near_scenes_exclude_heard_and_unreviewed(scene_tree):
    rows = near_scenes([scene_tree["detroit"]])

    assert set(_by_slug(rows)) == {
        "electronic",
        "chicago-house",
        "berlin-techno",
        "anchored-scene",
    }
    # A related scene that shares no artist with the heard ones is not near.
    assert "empty-sibling" not in _by_slug(rows)
    assert all(set(row) == {"scene_id", "slug", "shared_artists"} for row in rows)


def test_near_scenes_rank_by_shared_artists(scene_tree):
    rows = near_scenes([scene_tree["detroit"]])

    # Chicago shares A and B; the rest share one artist each and fall back to name
    # order. D is not an artist of the heard scene, so it never counts.
    assert [(row["slug"], row["shared_artists"]) for row in rows] == [
        ("chicago-house", 2),
        ("anchored-scene", 1),
        ("berlin-techno", 1),
        ("electronic", 1),
    ]
    assert rows[0]["scene_id"] == scene_tree["chicago"]


def test_near_scenes_use_label_anchors(scene_tree):
    rows = _by_slug(near_scenes([scene_tree["detroit"]]))

    # Anchored Scene has no tree relation: only Tresor links it.
    assert "anchored-scene" in rows
    # Other Label Scene shares an artist but only a different label: not a neighbour.
    assert "other-label-scene" not in rows


def test_near_scenes_exclude_every_heard_scene(scene_tree):
    rows = near_scenes([scene_tree["detroit"], scene_tree["chicago"]])

    slugs = [row["slug"] for row in rows]
    assert "detroit-techno" not in slugs
    assert "chicago-house" not in slugs
    # D is heard now (through Chicago House), so Berlin shares C and D, and the
    # Empty Sibling (D) becomes near.
    assert slugs[0] == "berlin-techno"
    assert rows[0]["shared_artists"] == 2
    assert "empty-sibling" in slugs


def test_near_scenes_limit_and_empty_input(scene_tree):
    assert [row["slug"] for row in near_scenes([scene_tree["detroit"]], limit=2)] == [
        "chicago-house",
        "anchored-scene",
    ]
    assert near_scenes([]) == []
    assert near_scenes([scene_tree["detroit"]], limit=0) == []


def test_near_scenes_use_the_given_session(scene_tree):
    with read_scope() as session:
        rows = near_scenes([scene_tree["detroit"]], session=session)

    assert len(rows) == 4


def test_a_failing_near_query_leaves_the_session_usable(scene_tree, monkeypatch):
    # A statement that reaches PostgreSQL and fails there (division by zero).
    monkeypatch.setattr(
        near_module,
        "_NEAR_SCENES_SQL",
        "SELECT 1 / 0 WHERE cardinality(CAST(:ids AS integer[])) > 0 AND :limit > 0",
    )

    with read_scope() as session:
        with pytest.raises(DBAPIError):
            near_scenes([scene_tree["detroit"]], session=session)
        # The failure is rolled back to a savepoint: the Home build goes on reading.
        assert session.execute(text("SELECT 1")).scalar_one() == 1
