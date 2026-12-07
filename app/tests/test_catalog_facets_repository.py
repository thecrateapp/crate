"""Catalog facet repository and queries: batches, undo, activity, rejections."""

from uuid import uuid4

import pytest
from crate.db.tx import transaction_scope
from sqlalchemy import text

from tests.conftest import PG_AVAILABLE

pg_only = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

VERSION = "2026-12-05"
ACTIVE = {"origin": {"high", "medium"}, "label": {"high", "medium"}, "era": {"high"}}


def _artist(name: str = "Catalog Repo Artist", mbid: str | None = None) -> int:
    with transaction_scope() as session:
        return session.execute(
            text(
                "INSERT INTO library_artists (name, slug, mbid) "
                "VALUES (:name, :slug, :mbid) RETURNING id"
            ),
            {"name": name, "slug": uuid4().hex[:12], "mbid": mbid},
        ).scalar_one()


def _value(slug: str, confidence: str = "high", **extra) -> dict:
    return {
        "name": slug.replace("-", " "),
        "confidence": confidence,
        "sources": ["discogs", "mb"],
        "role": None,
        "label_mbid": None,
        "catalog_version": VERSION,
        **extra,
    }


def _change(artist_id, dimension, slug, action, before=None, after=None) -> dict:
    return {
        "artist_id": artist_id,
        "dimension": dimension,
        "slug": slug,
        "action": action,
        "before": before,
        "after": after,
    }


def _rows(artist_id: int) -> list[dict]:
    from crate.db.queries.catalog_facets import catalog_rows

    rows = catalog_rows([artist_id]).get(artist_id, [])
    return [
        {key: row[key] for key in ("dimension", "slug", "name", "confidence", "active")}
        for row in rows
    ]


def _seed_rows(artist_id: int, rows: list[tuple[str, str, str]]) -> None:
    """Write catalog rows through an applied batch: (dimension, slug, confidence)."""
    from crate.db.repositories import catalog_facets as repo

    batch_id = repo.create_batch("sweep", "auto", VERSION)
    repo.record_changes(
        batch_id,
        [
            _change(artist_id, dim, slug, "add", after=_value(slug, confidence))
            for dim, slug, confidence in rows
        ],
    )
    repo.apply_batch(batch_id, active_by_dimension=ACTIVE)


@pg_only
def test_apply_then_undo_restores_previous_state(pg_db):
    from crate.db.queries.catalog_facets import batch, batch_changes, catalog_rows
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    _seed_rows(artist_id, [("origin", "irun", "high"), ("label", "c86", "medium")])
    first_state = catalog_rows([artist_id])[artist_id]

    batch_id = repo.create_batch("refresh", "review", "2026-12-20")
    before_update = next(row for row in first_state if row["slug"] == "irun")
    before_remove = next(row for row in first_state if row["slug"] == "c86")
    repo.record_changes(
        batch_id,
        [
            _change(artist_id, "era", "1990s", "add", after=_value("1990s", "low")),
            _change(
                artist_id,
                "origin",
                "irun",
                "update",
                before=before_update,
                after=_value("irun", "low", catalog_version="2026-12-20"),
            ),
            _change(artist_id, "label", "c86", "remove", before=before_remove),
        ],
    )
    assert batch(batch_id)["status"] == "previewed"
    # Nothing is written until the batch is applied.
    assert catalog_rows([artist_id])[artist_id] == first_state

    summary = repo.apply_batch(batch_id, active_by_dimension=ACTIVE)

    assert summary["total"] == 3
    assert summary["by_dimension"] == {
        "era": {"add": 1},
        "origin": {"update": 1},
        "label": {"remove": 1},
    }
    applied = batch(batch_id)
    assert applied["status"] == "applied"
    assert applied["applied_at"] is not None
    assert applied["summary"] == summary
    assert _rows(artist_id) == [
        {
            "dimension": "era",
            "slug": "1990s",
            "name": "1990s",
            "confidence": "low",
            "active": False,
        },
        {
            "dimension": "origin",
            "slug": "irun",
            "name": "irun",
            "confidence": "low",
            "active": False,
        },
    ]
    assert {row["batch_id"] for row in catalog_rows([artist_id])[artist_id]} == {
        batch_id
    }

    repo.undo_batch(batch_id)

    assert catalog_rows([artist_id])[artist_id] == first_state
    undone = batch(batch_id)
    assert undone["status"] == "undone"
    assert undone["undone_at"] is not None
    assert len(batch_changes(batch_id, 10, 0)) == 3


@pg_only
def test_undo_refused_unless_applied(pg_db):
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    previewed = repo.create_batch("sweep", "review", VERSION)
    repo.record_changes(
        previewed,
        [_change(artist_id, "origin", "irun", "add", after=_value("irun"))],
    )
    with pytest.raises(ValueError):
        repo.undo_batch(previewed)

    applied = repo.create_batch("sweep", "auto", VERSION)
    repo.record_changes(
        applied, [_change(artist_id, "origin", "irun", "add", after=_value("irun"))]
    )
    repo.apply_batch(applied, active_by_dimension=ACTIVE)
    repo.undo_batch(applied)
    with pytest.raises(ValueError):
        repo.undo_batch(applied)  # already undone
    with pytest.raises(ValueError):
        repo.apply_batch(applied, active_by_dimension=ACTIVE)

    policy = repo.create_batch("policy", "auto", VERSION)
    repo.apply_batch(policy, active_by_dimension=ACTIVE)
    with pytest.raises(ValueError):
        repo.undo_batch(policy)

    with pytest.raises(ValueError):
        repo.undo_batch(987654321)


@pg_only
def test_apply_is_all_or_nothing(pg_db):
    from crate.db.queries.catalog_facets import batch
    from crate.db.repositories import catalog_facets as repo
    from sqlalchemy.exc import IntegrityError

    artist_id = _artist()
    batch_id = repo.create_batch("sweep", "auto", VERSION)
    repo.record_changes(
        batch_id,
        [
            _change(artist_id, "origin", "irun", "add", after=_value("irun")),
            # Violates the slug CHECK, so the whole batch must roll back.
            _change(artist_id, "origin", "Bad Slug", "add", after=_value("x")),
        ],
    )
    with pytest.raises(IntegrityError):
        repo.apply_batch(batch_id, active_by_dimension=ACTIVE)

    assert _rows(artist_id) == []
    assert batch(batch_id)["status"] == "previewed"


@pg_only
def test_apply_inside_a_caller_session_rolls_back_to_a_savepoint(pg_db):
    from crate.db.repositories import catalog_facets as repo
    from sqlalchemy.exc import IntegrityError

    artist_id = _artist()
    with transaction_scope() as session:
        batch_id = repo.create_batch("sweep", "auto", VERSION, session=session)
        repo.record_changes(
            batch_id,
            [
                _change(artist_id, "origin", "irun", "add", after=_value("irun")),
                _change(artist_id, "origin", "Bad Slug", "add", after=_value("x")),
            ],
            session=session,
        )
        with pytest.raises(IntegrityError):
            repo.apply_batch(batch_id, active_by_dimension=ACTIVE, session=session)
        # The caller's transaction is still usable and holds no partial write.
        count = session.execute(
            text(
                "SELECT COUNT(*) FROM library_artist_catalog_facets "
                "WHERE artist_id = :a"
            ),
            {"a": artist_id},
        ).scalar_one()
        assert count == 0


@pg_only
def test_low_confidence_is_stored_inactive(pg_db):
    from crate.db.queries.artist_facets import get_artist_facets
    from crate.db.queries.catalog_facets import catalog_rows
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    batch_id = repo.create_batch("sweep", "auto", VERSION)
    repo.record_changes(
        batch_id,
        [
            _change(artist_id, "origin", "irun", "add", after=_value("irun", "high")),
            _change(
                artist_id, "origin", "bilbao", "add", after=_value("bilbao", "low")
            ),
            _change(artist_id, "era", "1990s", "add", after=_value("1990s", "medium")),
            _change(
                artist_id,
                "label",
                "sub-pop",
                "add",
                after=_value("sub-pop", "high", role="original", label_mbid="x"),
            ),
        ],
    )
    summary = repo.apply_batch(
        batch_id,
        active_by_dimension={
            key: value for key, value in ACTIVE.items() if key != "label"
        },
    )

    by_slug = {row["slug"]: row for row in catalog_rows([artist_id])[artist_id]}
    assert by_slug["irun"]["active"] is True
    assert by_slug["bilbao"]["active"] is False  # low is never in the set
    assert by_slug["1990s"]["active"] is False  # era needs high
    assert by_slug["sub-pop"]["active"] is False  # no entry for the dimension
    assert by_slug["sub-pop"]["role"] == "original"
    assert by_slug["irun"]["sources"] == ["discogs", "mb"]
    assert summary["active"] == 1
    assert summary["inactive"] == 3
    assert [row["slug"] for row in get_artist_facets(artist_id)] == ["irun"]


@pg_only
def test_reevaluate_active_changes_view_membership(pg_db):
    from crate.db.queries.artist_facets import get_artist_facets
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    _seed_rows(artist_id, [("origin", "irun", "high"), ("era", "1990s", "medium")])
    assert [row["slug"] for row in get_artist_facets(artist_id)] == ["irun"]

    changed = repo.reevaluate_active(
        {"origin": {"high"}, "era": {"high", "medium"}, "label": set()}
    )
    assert changed == 1
    assert [row["slug"] for row in get_artist_facets(artist_id)] == ["1990s", "irun"]

    changed = repo.reevaluate_active({"origin": set(), "era": {"high", "medium"}})
    assert changed == 1
    assert [row["slug"] for row in get_artist_facets(artist_id)] == ["1990s"]
    assert repo.reevaluate_active({"origin": set(), "era": {"high", "medium"}}) == 0


@pg_only
def test_reject_drops_the_row_and_the_rejection_is_idempotent(pg_db):
    from crate.db.queries.catalog_facets import rejected_values
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    _seed_rows(artist_id, [("origin", "irun", "high")])
    repo.reject(artist_id, [("origin", "irun"), ("label", "c86")])

    assert rejected_values([artist_id]) == {
        artist_id: {("origin", "irun"), ("label", "c86")}
    }
    # Rejecting a value takes the catalog row away as well.
    assert _rows(artist_id) == []

    batch_id = repo.create_batch("refresh", "auto", "2026-12-20")
    repo.record_changes(
        batch_id,
        [_change(artist_id, "era", "1990s", "add", after=_value("1990s"))],
    )
    repo.apply_batch(batch_id, active_by_dimension=ACTIVE)
    repo.undo_batch(batch_id)

    assert rejected_values([artist_id]) == {
        artist_id: {("origin", "irun"), ("label", "c86")}
    }
    repo.reject(artist_id, [("origin", "irun")])  # idempotent
    repo.clear_rejection(artist_id, "origin", "irun")
    assert rejected_values([artist_id, 0]) == {artist_id: {("label", "c86")}}


@pg_only
def test_curated_values_ignore_catalog_rows(pg_db):
    from crate.db.queries.catalog_facets import curated_values
    from crate.db.repositories.artist_facets import replace_artist_facets

    artist_id = _artist()
    other_id = _artist("Catalog Repo Other")
    _seed_rows(artist_id, [("origin", "irun", "high")])
    replace_artist_facets(
        artist_id,
        [
            {"type": "era", "value": "1990s", "confidence": "high"},
            {"type": "origin", "value": "Madchester", "confidence": "high"},
        ],
    )

    assert curated_values([artist_id, other_id]) == {
        artist_id: {("era", "1990s"), ("origin", "madchester")}
    }
    assert curated_values([]) == {}


@pg_only
def test_delete_values_only_touches_the_given_catalog_rows(pg_db):
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    other_id = _artist("Catalog Repo Other")
    _seed_rows(
        artist_id,
        [
            ("origin", "irun", "high"),
            ("label", "c86", "high"),
            ("era", "1990s", "high"),
        ],
    )
    _seed_rows(other_id, [("origin", "irun", "high")])

    deleted = repo.delete_values(
        artist_id, [("origin", "irun"), ("era", "1990s"), ("label", "missing")]
    )

    assert deleted == 2
    assert [row["slug"] for row in _rows(artist_id)] == ["c86"]
    assert [row["slug"] for row in _rows(other_id)] == ["irun"]
    assert repo.delete_values(artist_id, []) == 0


@pg_only
def test_state_sweep_cursor_and_status_counts(pg_db):
    from crate.db.queries.catalog_facets import artists_for_sweep, states, status_counts
    from crate.db.repositories import catalog_facets as repo

    first = _artist("Catalog Sweep A", mbid="mbid-a")
    second = _artist("Catalog Sweep B", mbid=None)
    third = _artist("Catalog Sweep C", mbid="mbid-c")

    page = artists_for_sweep(first - 1, 2)
    assert [row["id"] for row in page] == [first, second]
    assert page[0] == {"id": first, "name": "Catalog Sweep A", "mbid": "mbid-a"}
    assert artists_for_sweep(second, 1)[0]["id"] == third

    repo.set_state(first, "found", catalog_version=VERSION, name_match=True)
    repo.set_state(second, "not_found", catalog_version=VERSION, name_match=None)
    repo.set_state(
        third, "error", catalog_version=None, name_match=None, error_code="timeout"
    )
    repo.set_state(first, "mismatch", catalog_version=VERSION, name_match=False)

    mismatched = states("mismatch", 10, 0)
    assert [(row["artist_id"], row["name"]) for row in mismatched] == [
        (first, "Catalog Sweep A")
    ]
    assert mismatched[0]["name_match"] is False
    errors = states("error", 10, 0)
    assert errors[0]["error_code"] == "timeout"
    assert states("error", 10, 1) == []

    counts = status_counts()
    assert counts["states"]["mismatch"] == 1
    assert counts["states"]["not_found"] == 1
    assert counts["states"]["found"] == 0
    assert counts["states"]["pending"] == 0
    with pytest.raises(ValueError):
        repo.set_state(first, "bogus", catalog_version=None, name_match=None)


@pg_only
def test_batches_listing_and_changes_pagination(pg_db):
    from crate.db.queries.catalog_facets import batch, batch_changes, batches
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    older = repo.create_batch("sweep", "auto", VERSION)
    newer = repo.create_batch("enrichment", "review", VERSION)
    repo.record_changes(
        newer,
        [
            _change(artist_id, "origin", "irun", "add", after=_value("irun")),
            _change(artist_id, "label", "c86", "add", after=_value("c86")),
            _change(artist_id, "era", "1990s", "add", after=_value("1990s")),
        ],
    )

    assert [row["id"] for row in batches(10)][:2] == [newer, older]
    assert len(batches(1)) == 1
    assert batch(newer)["kind"] == "enrichment"
    assert batch(newer)["mode"] == "review"
    assert batch(424242) == {}
    page = batch_changes(newer, 2, 0)
    rest = batch_changes(newer, 2, 2)
    assert len(page) == 2 and len(rest) == 1
    assert {row["slug"] for row in page + rest} == {"irun", "c86", "1990s"}
    assert page[0]["after"]["confidence"] == "high"

    with pytest.raises(ValueError):
        repo.record_changes(
            newer, [_change(artist_id, "origin", "irun", "bogus", after={})]
        )


def _apply(artist_changes: list[dict], kind: str = "refresh") -> int:
    from crate.db.repositories import catalog_facets as repo

    batch_id = repo.create_batch(kind, "auto", "2026-12-20")
    repo.record_changes(batch_id, artist_changes)
    repo.apply_batch(batch_id, active_by_dimension=ACTIVE)
    return batch_id


def _reject_in_sql(artist_id: int, dimension: str, slug: str) -> None:
    """Add a rejection without touching the catalog row (as a racing writer would)."""
    with transaction_scope() as session:
        session.execute(
            text(
                "INSERT INTO library_artist_catalog_rejections "
                "(artist_id, dimension, slug) VALUES (:a, :d, :s)"
            ),
            {"a": artist_id, "d": dimension, "s": slug},
        )


@pg_only
def test_apply_drops_values_rejected_while_the_batch_was_previewed(pg_db):
    from crate.db.queries.catalog_facets import batch, catalog_rows
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    _seed_rows(artist_id, [("origin", "irun", "high"), ("label", "c86", "high")])
    seeded = {row["slug"]: row for row in catalog_rows([artist_id])[artist_id]}

    batch_id = repo.create_batch("refresh", "review", "2026-12-20")
    repo.record_changes(
        batch_id,
        [
            # update of a row that stays in the table (rejection added by SQL)
            _change(
                artist_id,
                "origin",
                "irun",
                "update",
                after=_value("irun", "low", catalog_version="2026-12-20"),
            ),
            # add that gets rejected through the repository
            _change(artist_id, "label", "sub-pop", "add", after=_value("sub-pop")),
            # update whose row disappears with the rejection
            _change(artist_id, "label", "c86", "update", after=_value("c86", "low")),
            _change(artist_id, "era", "1990s", "add", after=_value("1990s")),
        ],
    )
    _reject_in_sql(artist_id, "origin", "irun")
    repo.reject(artist_id, [("label", "sub-pop"), ("label", "c86")])

    summary = repo.apply_batch(batch_id, active_by_dimension=ACTIVE)

    assert summary["rejected"] == 3
    assert summary["skipped"] == 0
    assert summary["total"] == 1
    assert summary["by_dimension"] == {"era": {"add": 1}}
    assert batch(batch_id)["summary"] == summary
    rows = {row["slug"]: row for row in catalog_rows([artist_id])[artist_id]}
    assert set(rows) == {"irun", "1990s"}
    # The rejected row that was still in the table is neither updated nor activated.
    assert rows["irun"] == seeded["irun"]


@pg_only
def test_undo_never_restores_a_rejected_value(pg_db):
    from crate.db.queries.catalog_facets import rejected_values
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    _seed_rows(artist_id, [("origin", "irun", "high"), ("label", "c86", "high")])
    removal = _apply(
        [
            _change(artist_id, "origin", "irun", "remove"),
            _change(artist_id, "label", "c86", "remove"),
        ]
    )
    repo.reject(artist_id, [("origin", "irun")])

    result = repo.undo_batch(removal)

    assert [row["slug"] for row in _rows(artist_id)] == ["c86"]
    assert result["restored"] == 1
    assert result["rejected"] == 1
    assert result["skipped"] == 1
    assert rejected_values([artist_id]) == {artist_id: {("origin", "irun")}}


@pg_only
def test_undo_keeps_what_a_later_batch_wrote(pg_db):
    from crate.db.queries.catalog_facets import catalog_rows
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    created = _apply(
        [
            _change(artist_id, "origin", "irun", "add", after=_value("irun", "high")),
            _change(artist_id, "label", "c86", "add", after=_value("c86", "high")),
            _change(artist_id, "era", "1990s", "add", after=_value("1990s", "high")),
        ],
        kind="sweep",
    )
    changed = _apply(
        [
            _change(
                artist_id, "origin", "irun", "update", after=_value("irun", "medium")
            ),
            _change(artist_id, "label", "c86", "remove"),
        ]
    )
    later = _apply(
        [
            _change(artist_id, "origin", "irun", "update", after=_value("irun", "low")),
            _change(artist_id, "label", "c86", "add", after=_value("c86", "medium")),
        ]
    )
    state = {row["slug"]: row for row in catalog_rows([artist_id])[artist_id]}

    # The middle batch is fully superseded: irun was rewritten, c86 was added back.
    result = repo.undo_batch(changed)
    assert result["superseded"] == 2
    assert result["rejected"] == 0
    assert result["skipped"] == 2
    assert result["restored"] == 0 and result["deleted"] == 0
    assert {row["slug"]: row for row in catalog_rows([artist_id])[artist_id]} == state

    # The oldest batch loses only the row nobody touched afterwards.
    result = repo.undo_batch(created)
    assert result["deleted"] == 1
    assert result["superseded"] == 2
    remaining = {row["slug"]: row for row in catalog_rows([artist_id])[artist_id]}
    assert set(remaining) == {"irun", "c86"}
    assert remaining["irun"] == state["irun"]
    assert remaining["irun"]["batch_id"] == later


@pg_only
def test_apply_skips_artists_deleted_since_the_preview(pg_db):
    from crate.db.repositories import catalog_facets as repo

    gone_id = _artist("Catalog Repo Gone")
    kept_id = _artist("Catalog Repo Kept")
    batch_id = repo.create_batch("sweep", "review", VERSION)
    repo.record_changes(
        batch_id,
        [
            _change(gone_id, "origin", "irun", "add", after=_value("irun")),
            _change(kept_id, "origin", "irun", "add", after=_value("irun")),
        ],
    )
    with transaction_scope() as session:
        session.execute(
            text("DELETE FROM library_artists WHERE id = :a"), {"a": gone_id}
        )

    summary = repo.apply_batch(batch_id, active_by_dimension=ACTIVE)

    assert summary["skipped"] == 1
    assert summary["rejected"] == 0
    assert summary["total"] == 1
    assert [row["slug"] for row in _rows(kept_id)] == ["irun"]


@pg_only
def test_apply_can_store_a_caller_summary_on_a_policy_batch(pg_db):
    from crate.db.queries.catalog_facets import batch
    from crate.db.repositories import catalog_facets as repo

    batch_id = repo.create_batch("policy", "auto", VERSION)
    summary = repo.apply_batch(
        batch_id,
        active_by_dimension=ACTIVE,
        summary={"turned_active": 4, "turned_inactive": 1},
    )

    assert summary["turned_active"] == 4
    assert batch(batch_id)["summary"] == summary
    assert batch(batch_id)["status"] == "applied"


@pg_only
def test_apply_drops_values_curated_after_the_preview(pg_db):
    from crate.db.queries.catalog_facets import batch
    from crate.db.repositories import catalog_facets as repo
    from crate.db.repositories.artist_facets import replace_artist_facets

    artist_id = _artist()
    _seed_rows(artist_id, [("origin", "irun", "high")])
    batch_id = repo.create_batch("sweep", "review", VERSION)
    repo.record_changes(
        batch_id,
        [
            _change(artist_id, "era", "1990s", "add", after=_value("1990s")),
            _change(artist_id, "origin", "c86", "add", after=_value("c86")),
            _change(
                artist_id, "origin", "irun", "update", after=_value("irun", "medium")
            ),
        ],
    )
    # A person approves two of the previewed values before the batch is applied.
    replace_artist_facets(
        artist_id,
        [
            {"type": "origin", "value": "c86", "confidence": "high"},
            {"type": "origin", "value": "irun", "confidence": "high"},
        ],
    )

    summary = repo.apply_batch(batch_id, active_by_dimension=ACTIVE)

    assert summary["curated"] == 2
    assert summary["total"] == 1
    assert summary["by_dimension"] == {"era": {"add": 1}}
    assert batch(batch_id)["summary"] == summary
    rows = {row["slug"]: row for row in _rows(artist_id)}
    assert set(rows) == {"1990s", "irun"}
    # The update was dropped: the stored row keeps its old confidence.
    assert rows["irun"]["confidence"] == "high"


@pg_only
def test_apply_skips_changes_that_a_newer_batch_overtook(pg_db):
    from crate.db.queries.catalog_facets import catalog_rows
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    _seed_rows(artist_id, [("origin", "irun", "high"), ("label", "c86", "high")])
    stored = {row["slug"]: row for row in catalog_rows([artist_id])[artist_id]}

    old = repo.create_batch("refresh", "review", VERSION)
    repo.record_changes(
        old,
        [
            _change(artist_id, "era", "1990s", "add", after=_value("1990s")),
            _change(
                artist_id,
                "origin",
                "irun",
                "update",
                before=stored["irun"],
                after=_value("irun", "medium"),
            ),
            _change(artist_id, "label", "c86", "remove", before=stored["c86"]),
        ],
    )
    # A newer batch, applied first, rewrites every row the old one planned for.
    newer = repo.create_batch("sweep", "auto", VERSION)
    repo.record_changes(
        newer,
        [
            _change(artist_id, "era", "1990s", "add", after=_value("1990s", "low")),
            _change(
                artist_id,
                "origin",
                "irun",
                "update",
                before=stored["irun"],
                after=_value("irun", "low"),
            ),
            _change(artist_id, "label", "c86", "update", after=_value("c86", "medium")),
        ],
    )
    repo.apply_batch(newer, active_by_dimension=ACTIVE)

    summary = repo.apply_batch(old, active_by_dimension=ACTIVE)

    assert summary["stale"] == 3
    assert summary["total"] == 0
    rows = {row["slug"]: row["confidence"] for row in _rows(artist_id)}
    assert rows == {"1990s": "low", "irun": "low", "c86": "medium"}


@pg_only
def test_undo_leaves_alone_the_changes_apply_dropped(pg_db):
    from crate.db.queries.catalog_facets import catalog_rows
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    _seed_rows(artist_id, [("label", "c86", "high")])
    stored = catalog_rows([artist_id])[artist_id][0]
    old = repo.create_batch("refresh", "review", VERSION)
    repo.record_changes(
        old, [_change(artist_id, "label", "c86", "remove", before=stored)]
    )
    newer = repo.create_batch("sweep", "auto", VERSION)
    repo.record_changes(newer, [_change(artist_id, "label", "c86", "remove")])
    repo.apply_batch(newer, active_by_dimension=ACTIVE)
    assert repo.apply_batch(old, active_by_dimension=ACTIVE)["stale"] == 1

    undone = repo.undo_batch(old)

    # The old batch removed nothing, so its undo must not bring the row back.
    assert undone["restored"] == 0
    assert _rows(artist_id) == []


@pg_only
def test_apply_keeps_only_written_changes_and_a_bounded_dropped_sample(pg_db):
    from crate.db.queries.catalog_facets import batch, batch_changes
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    slugs = [f"scene-{index}" for index in range(60)]
    repo.reject(artist_id, [("label", slug) for slug in slugs])
    batch_id = repo.create_batch("sweep", "review", VERSION)
    repo.record_changes(
        batch_id,
        [
            *(
                _change(artist_id, "label", slug, "add", after=_value(slug))
                for slug in slugs
            ),
            _change(artist_id, "era", "1990s", "add", after=_value("1990s")),
        ],
    )

    summary = repo.apply_batch(batch_id, active_by_dimension=ACTIVE)

    assert summary["rejected"] == 60
    assert summary["dropped_count"] == 60
    assert len(summary["dropped"]) == 50
    assert summary["dropped"][0] == {
        "artist_id": artist_id,
        "dimension": "label",
        "slug": "scene-0",
        "reason": "rejected",
    }
    assert batch(batch_id)["summary"] == summary
    # The batch keeps the changes it wrote; the dropped ones are only counted.
    assert [row["slug"] for row in batch_changes(batch_id, 100, 0)] == ["1990s"]


@pg_only
def test_undo_reevaluates_active_in_its_own_transaction(pg_db, monkeypatch):
    from crate.db.queries.catalog_facets import batch
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    _seed_rows(artist_id, [("label", "c86", "medium")])
    remover = repo.create_batch("sweep", "auto", VERSION)
    repo.record_changes(remover, [_change(artist_id, "label", "c86", "remove")])
    repo.apply_batch(remover, active_by_dimension=ACTIVE)
    stricter = {**ACTIVE, "label": {"high"}}

    def broken(*_args, **_kwargs):
        raise RuntimeError("synthetic failure")

    with monkeypatch.context() as patch:
        patch.setattr(repo, "reevaluate_active", broken)
        with pytest.raises(RuntimeError):
            repo.undo_batch(remover, active_by_dimension=stricter)
    assert batch(remover)["status"] == "applied"
    assert _rows(artist_id) == []

    result = repo.undo_batch(remover, active_by_dimension=stricter)

    assert result["restored"] == 1
    assert [(row["slug"], row["active"]) for row in _rows(artist_id)] == [
        ("c86", False)
    ]


@pg_only
def test_clear_rejection_reports_whether_one_was_removed(pg_db):
    from crate.db.queries.catalog_facets import rejected_values
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    repo.reject(artist_id, [("origin", "irun")])

    assert repo.clear_rejection(artist_id, "origin", "irun") is True
    assert rejected_values([artist_id]) == {}
    assert repo.clear_rejection(artist_id, "origin", "irun") is False


@pg_only
def test_policy_change_counts_turned_rows_in_one_policy_batch(pg_db):
    from crate.db.queries.catalog_facets import batch, batch_change_counts
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    _seed_rows(
        artist_id,
        [
            ("origin", "irun", "high"),
            ("label", "c86", "medium"),
            ("era", "1990s", "medium"),
        ],
    )
    # era turns medium on; scene turns medium off.
    looser = {
        "origin": {"high", "medium"},
        "label": {"high"},
        "era": {"high", "medium"},
    }

    result = repo.record_policy_change(
        looser,
        catalog_version=VERSION,
        summary={"min_confidence": {"before": {}, "after": {}}},
    )

    assert result["turned_active"] == 1
    assert result["turned_inactive"] == 1
    stored = batch(result["batch_id"])
    assert stored["kind"] == "policy"
    assert stored["mode"] == "auto"
    assert stored["status"] == "applied"
    assert stored["summary"]["turned_active"] == 1
    assert stored["summary"]["turned_inactive"] == 1
    assert stored["summary"]["min_confidence"] == {"before": {}, "after": {}}
    assert batch_change_counts([result["batch_id"]]) == {}
    active = {row["slug"]: row["active"] for row in _rows(artist_id)}
    assert active == {"irun": True, "c86": False, "1990s": True}


@pg_only
def test_facet_counts_cover_active_and_inactive_rows(pg_db):
    from crate.db.queries.catalog_facets import facet_counts

    artist_id = _artist()
    _seed_rows(
        artist_id,
        [
            ("origin", "irun", "high"),
            ("label", "c86", "low"),
            ("label", "madchester", "low"),
            ("era", "1990s", "medium"),
        ],
    )

    assert facet_counts() == {
        "era": {"medium": 1},
        "origin": {"high": 1},
        "label": {"low": 2},
    }


@pg_only
def test_batch_change_counts_and_batches_offset(pg_db):
    from crate.db.queries.catalog_facets import batch_change_counts, batches
    from crate.db.repositories import catalog_facets as repo

    artist_id = _artist()
    _seed_rows(artist_id, [("origin", "irun", "high")])
    first = repo.create_batch("sweep", "review", VERSION)
    repo.record_changes(
        first,
        [
            _change(artist_id, "era", "1990s", "add", after=_value("1990s")),
            _change(artist_id, "label", "c86", "add", after=_value("c86")),
            _change(artist_id, "origin", "irun", "remove"),
        ],
    )
    second = repo.create_batch("refresh", "review", VERSION)
    repo.record_changes(
        second, [_change(artist_id, "era", "2000s", "add", after=_value("2000s"))]
    )

    assert batch_change_counts([first, second, 424242]) == {
        first: {"era": {"add": 1}, "label": {"add": 1}, "origin": {"remove": 1}},
        second: {"era": {"add": 1}},
    }
    assert batch_change_counts([]) == {}
    newest = batches(10)
    assert [row["id"] for row in batches(1, offset=1)] == [newest[1]["id"]]
