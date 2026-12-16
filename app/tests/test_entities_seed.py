import csv

from crate.db.queries.entities import get_artist_entities, get_entity
from crate.db.repositories.entities import create_entity
from crate.db.tx import transaction_scope
from crate.entities_seed import DEFAULT_VOCABULARY_DIR, import_seed, validate_seed
from sqlalchemy import text

from tests.test_entities_migration import insert_artist


def _write(directory, name, columns, rows):
    with (directory / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(columns.split(","))
        writer.writerows(rows)


def _fixture(directory, *, broader="", aliases="", artist=None):
    _write(directory, "genres", "name,kind", [("Emo Revival", "dual")])
    _write(
        directory,
        "labels",
        "slug,name,aliases,country,description",
        [
            ("fixture-label", "Fixture Label", "", "", ""),
        ],
    )
    _write(
        directory,
        "scenes",
        "slug,name,kind,place,genre,first_year,last_year,aliases,broader,dual_genre",
        [
            (
                "emo-revival",
                "Emo Revival",
                "translocal",
                "",
                "Emo Revival",
                2009,
                "",
                aliases,
                broader,
                "yes",
            ),
            (
                "second-scene",
                "Second Scene",
                "collective",
                "",
                "",
                "",
                "",
                "",
                "",
                "no",
            ),
        ],
    )
    if artist is not None:
        _write(
            directory,
            "artist_scenes",
            "artist_id,artist_name,scene_slug,evidence",
            [
                (artist, "Fixture artist", "emo-revival", "Fixture evidence"),
            ],
        )
    return directory


def test_repo_vocabulary_validates():
    assert validate_seed(DEFAULT_VOCABULARY_DIR) == []


def test_validator_reports_alias_collision(tmp_path):
    seed = _fixture(tmp_path, aliases="Second Scene")
    assert any(
        "second-scene" in error and "alias" in error for error in validate_seed(seed)
    )


def test_validator_reports_missing_broader(tmp_path):
    seed = _fixture(tmp_path, broader="absent")
    assert any(
        "absent" in error and "broader" in error for error in validate_seed(seed)
    )


def test_import_is_idempotent(pg_db, tmp_path):
    with transaction_scope() as session:
        artist = insert_artist(session)
    seed = _fixture(tmp_path, artist=artist)
    assert import_seed(seed) == import_seed(seed)
    with transaction_scope() as session:
        assert (
            session.execute(text("SELECT count(*) FROM artist_scenes")).scalar_one()
            == 1
        )
        assert (
            session.execute(
                text("SELECT count(*) FROM scenes WHERE source = 'seed'")
            ).scalar_one()
            == 2
        )
    assert get_artist_entities(artist)["scenes"][0]["source"] == "seed"


def test_dry_run_writes_nothing(pg_db, tmp_path):
    with transaction_scope() as session:
        artist = insert_artist(session)
    seed = _fixture(tmp_path, artist=artist)
    report = import_seed(seed, dry_run=True)
    assert (report.scenes, report.artist_scenes) == (2, 1)
    assert get_entity("scene", "emo-revival") is None
    assert get_artist_entities(artist)["scenes"] == []


def test_dry_run_accepts_a_genre_the_seed_introduces(pg_db, tmp_path):
    with transaction_scope() as session:
        artist = insert_artist(session)
    seed = _fixture(tmp_path)
    _write(seed, "genres", "name,kind", [("Emo Revival", "dual"), ("Tronica X", "")])
    _write(
        seed,
        "artist_genres",
        "artist_id,artist_name,genre",
        [(artist, "Fixture artist", "Tronica X")],
    )

    report = import_seed(seed, dry_run=True)

    assert report.artist_genres == 1
    with transaction_scope() as session:
        nodes = session.execute(
            text("SELECT count(*) FROM genre_taxonomy_nodes WHERE slug = 'tronica-x'")
        ).scalar_one()
    assert nodes == 0


def test_shipped_vocabulary_leaves_a_migrated_east_bay_punk_scene_alone(pg_db):
    create_entity(
        "scene",
        {"name": "east bay punk", "kind": "translocal"},
        source="migrated",
    )

    import_seed(DEFAULT_VOCABULARY_DIR)

    assert get_entity("scene", "east bay punk")["slug"] == "east-bay-punk"


def test_unknown_artist_is_reported_not_fatal(pg_db, tmp_path):
    report = import_seed(_fixture(tmp_path, artist=-42))
    assert report.artist_scenes == 0
    assert len(report.unresolved_artists) == 1
    assert "Fixture artist" in report.unresolved_artists[0]


def test_dual_scene_links_genre_slug(pg_db, tmp_path):
    import_seed(_fixture(tmp_path))
    assert get_entity("scene", "emo-revival")["genre_slug"] == "emo-revival"


def test_the_wave_is_translocal_without_place(pg_db, tmp_path):
    import_seed(_fixture(tmp_path))
    wave = get_entity("scene", "emo-revival")
    assert (wave["kind"], wave["place"], wave["last_year"]) == (
        "translocal",
        None,
        None,
    )


def test_import_shipped_vocabulary_in_empty_library(pg_db):
    report = import_seed(DEFAULT_VOCABULARY_DIR)
    assert (report.scenes, report.labels, report.artist_scenes) == (163, 23, 0)
    assert get_entity("scene", "new-wave-of-british-hardcore")["kind"] == "national"


def test_can_preseed_revision_182_without_changing_legacy_view(pg_db, tmp_path):
    from crate.db.schema_sections.activity_v185 import (
        drop_user_facet_stats_v185_schema,
    )
    from crate.db.schema_sections.entities_v183 import (
        create_entities_v183_schema,
        drop_entities_v183_schema,
    )

    from tests.test_catalog_suppressions_migration import SessionExecutor
    from tests.test_entities_migration import _assignment_rows, _insert_facet

    with transaction_scope() as session:
        executor = SessionExecutor(session)
        drop_user_facet_stats_v185_schema(executor)
        drop_entities_v183_schema(executor)
        session.execute(text("UPDATE alembic_version SET version_num = '182'"))
        artist = insert_artist(session)
        _insert_facet(session, artist, "scene", "emo-revival")
        import_seed(_fixture(tmp_path), session=session)
        assert _assignment_rows(session, artist) == [
            ("scene", "emo-revival", "emo-revival")
        ]
        create_entities_v183_schema(executor)
        assert _assignment_rows(session, artist) == [
            ("scene", "emo-revival", "Emo Revival")
        ]
        assert get_entity("scene", "emo-revival", session=session)["source"] == "seed"


def test_import_shipped_vocabulary_twice_keeps_aliases(pg_db):
    first = import_seed(DEFAULT_VOCABULARY_DIR)
    assert import_seed(DEFAULT_VOCABULARY_DIR) == first
    with transaction_scope() as session:
        assert (
            session.execute(text("SELECT count(*) FROM scene_aliases")).scalar_one() > 0
        )
