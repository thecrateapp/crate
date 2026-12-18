from importlib import import_module

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.conftest import PG_AVAILABLE

MODULE = "crate.db.migrations.versions.182_catalog_suppressions"


class RecordingExecutor:
    def __init__(self):
        self.statements = []

    def execute(self, statement):
        self.statements.append(" ".join(str(statement).split()))


class SessionExecutor:
    """Adapts a SQLAlchemy session to the ``cur.execute(sql)`` the sections use."""

    def __init__(self, session):
        self.session = session

    def execute(self, statement):
        self.session.execute(text(statement))


def test_suppressions_migration_matches_bootstrap(monkeypatch):
    from crate.db.schema_bootstrap import create_schema
    from crate.db.schema_sections.catalog_suppressions_v182 import (
        create_catalog_suppressions_v182_schema,
    )

    migration = import_module(MODULE)
    migrated, section, bootstrap = (
        RecordingExecutor(),
        RecordingExecutor(),
        RecordingExecutor(),
    )
    monkeypatch.setattr(migration, "op", migrated)

    migration.upgrade()
    create_catalog_suppressions_v182_schema(section)
    create_schema(bootstrap)

    assert migrated.statements
    assert migrated.statements == section.statements
    assert all(statement in bootstrap.statements for statement in section.statements)
    sql = "\n".join(migrated.statements)
    assert "CREATE TABLE IF NOT EXISTS catalog_facet_suppressions" in sql
    assert "'label'" in sql
    assert "PRIMARY KEY (dimension, slug)" in sql


def test_revisions():
    migration = import_module(MODULE)
    assert (migration.revision, migration.down_revision) == ("182", "181")


pg_only = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

INSERT_VALUE = (
    "INSERT INTO genre_taxonomy_facet_values (dimension, slug, name) "
    "VALUES (:dimension, :slug, :name)"
)


@pytest.fixture
def schema_182(pg_db):
    from crate.db.schema_sections.activity_v190 import (
        drop_user_facet_stats_v190_schema,
    )
    from crate.db.schema_sections.entities_v183 import drop_entities_v183_schema
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        drop_user_facet_stats_v190_schema(SessionExecutor(session))
        drop_entities_v183_schema(SessionExecutor(session))


@pg_only
def test_label_dimension_accepted_after_182(schema_182):
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(INSERT_VALUE),
            {"dimension": "label", "slug": "factory", "name": "Factory"},
        )
    with pytest.raises(IntegrityError), transaction_scope() as session:
        session.execute(
            text(INSERT_VALUE),
            {"dimension": "nonsense", "slug": "x", "name": "X"},
        )
    with transaction_scope() as session:
        session.execute(
            text(
                "DELETE FROM genre_taxonomy_facet_values "
                "WHERE dimension = 'label' AND slug = 'factory'"
            )
        )


@pg_only
def test_downgrade_restores_v136_check(schema_182):
    from crate.db.schema_sections.catalog_suppressions_v182 import (
        create_catalog_suppressions_v182_schema,
        drop_catalog_suppressions_v182_schema,
    )
    from crate.db.tx import transaction_scope

    with transaction_scope() as session:
        session.execute(
            text(INSERT_VALUE),
            {"dimension": "label", "slug": "mute", "name": "Mute"},
        )
        drop_catalog_suppressions_v182_schema(SessionExecutor(session))
        remaining = session.execute(
            text(
                "SELECT count(*) FROM genre_taxonomy_facet_values "
                "WHERE dimension = 'label'"
            )
        ).scalar_one()
        table = session.execute(
            text("SELECT to_regclass('catalog_facet_suppressions')")
        ).scalar_one()
        assert remaining == 0
        assert table is None
        with pytest.raises(IntegrityError), session.begin_nested():
            session.execute(
                text(INSERT_VALUE),
                {"dimension": "label", "slug": "again", "name": "Again"},
            )
        create_catalog_suppressions_v182_schema(SessionExecutor(session))


@pg_only
def test_suppression_checks(schema_182):
    from crate.db.tx import transaction_scope

    insert = (
        "INSERT INTO catalog_facet_suppressions "
        "(dimension, slug, mode, min_confidence, reason) "
        "VALUES (:dimension, :slug, :mode, :min_confidence, 'because')"
    )
    good = {
        "dimension": "scene",
        "slug": "madchester",
        "mode": "hidden",
        "min_confidence": None,
    }
    with transaction_scope() as session:
        session.execute(text(insert), good)

    def rejected(**override):
        with pytest.raises(IntegrityError), transaction_scope() as session:
            session.execute(text(insert), {**good, "slug": "other", **override})

    rejected(mode="hidden", min_confidence="high")
    rejected(mode="min_confidence", min_confidence=None)
    rejected(mode="min_confidence", min_confidence="low")
    rejected(mode="other")
    rejected(dimension="mood")
    rejected(slug="Bad Slug")
    with pytest.raises(IntegrityError), transaction_scope() as session:
        session.execute(text(insert), good)

    with transaction_scope() as session:
        session.execute(
            text(
                "DELETE FROM catalog_facet_suppressions "
                "WHERE dimension = 'scene' AND slug = 'madchester'"
            )
        )
