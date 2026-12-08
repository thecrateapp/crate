import pytest
from crate.entities import (
    EntityValidationError,
    find_alias_conflicts,
    validate_label,
    validate_scene,
)


def test_scene_requires_known_kind():
    with pytest.raises(EntityValidationError, match="kind"):
        validate_scene({"name": "Canterbury Scene", "kind": "planet"})


def test_city_scene_requires_place():
    with pytest.raises(EntityValidationError, match="place"):
        validate_scene({"name": "Canterbury Scene", "kind": "city"})


def test_translocal_scene_allows_empty_place():
    scene = validate_scene({"name": "Emo Revival", "kind": "translocal", "place": ""})
    assert scene["place"] is None


def test_last_year_before_first_year_rejected():
    with pytest.raises(EntityValidationError, match="last_year"):
        validate_scene(
            {
                "name": "A Scene",
                "kind": "collective",
                "first_year": 1991,
                "last_year": 1990,
            }
        )


def test_blank_last_year_means_active():
    scene = validate_scene({"name": "A Scene", "kind": "collective", "last_year": ""})
    assert scene["last_year"] is None


def test_alias_conflict_across_entities():
    assert find_alias_conflicts(
        {"bristol-sound": [], "trip-hop": ["Bristol Sound"]}
    ) == [("trip-hop", "bristol-sound")]


def test_alias_equal_to_own_name_is_dropped():
    label = validate_label(
        {"name": "Éditions Mego", "aliases": ["Editions Mego", "Mego"]}
    )
    assert label["aliases"] == ["Mego"]


def test_label_name_slug_is_normalised():
    label = validate_label({"name": "  Discos   Él  "})
    assert (label["name"], label["slug"]) == ("Discos Él", "discos-el")
