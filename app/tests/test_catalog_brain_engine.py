"""The catalog change planner and the sweep that applies it.

The planner is pure. The sweep runs against PostgreSQL (`pg_db`) with the
catalog service replaced by an `httpx.MockTransport` that answers in the real
response shape.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from crate.catalog_brain.client import ArtistResult, BrainClient, FacetValue
from crate.catalog_brain.engine import plan_changes, run_sweep
from crate.db.tx import transaction_scope
from tests.conftest import PG_AVAILABLE

pg_only = pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL not available")

VERSION = "2026-12-05"
ARTIST_ID = 7


# --- pure planner -----------------------------------------------------------


def _fv(
    dimension: str,
    name: str,
    confidence: str = "high",
    sources: tuple[str, ...] = ("discogs", "mb"),
    role: str | None = None,
    label_mbid: str | None = None,
) -> FacetValue:
    return FacetValue(
        dimension=dimension,
        slug=name.lower(),
        name=name,
        confidence=confidence,
        sources=sources,
        role=role,
        label_mbid=label_mbid,
    )


def _result(
    *values: FacetValue, found: bool = True, name_match: bool | None = True
) -> ArtistResult:
    return ArtistResult(
        id="mbid", found=found, name_match=name_match, facet_values=tuple(values)
    )


def _row(
    dimension: str,
    slug: str,
    confidence: str = "high",
    sources: list[str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """A stored catalog row as `catalog_rows` returns it."""
    return {
        "artist_id": ARTIST_ID,
        "dimension": dimension,
        "slug": slug,
        "name": slug.replace("-", " "),
        "confidence": confidence,
        "sources": sources if sources is not None else ["discogs", "mb"],
        "role": None,
        "label_mbid": None,
        "active": True,
        "catalog_version": "2026-11-01",
        "batch_id": 3,
        "updated_at": datetime(2026, 11, 1, tzinfo=UTC),
        **extra,
    }


def _plan(
    result: ArtistResult,
    current: Iterable[dict[str, Any]] = (),
    *,
    curated: set[tuple[str, str]] | None = None,
    rejected: set[tuple[str, str]] | None = None,
    room: int = 12,
) -> list[dict[str, Any]]:
    return plan_changes(
        ARTIST_ID,
        list(current),
        result,
        curated=curated or set(),
        rejected=rejected or set(),
        room=room,
    )


def _keys(changes: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    return [(c["action"], c["dimension"], c["slug"]) for c in changes]


def test_new_values_are_added() -> None:
    changes = _plan(
        _result(
            _fv("origin", "Irun"),
            _fv("scene", "C86", "medium", ("mb",)),
            _fv("era", "1980s", "medium", ("mb",)),
            _fv("label", "Elefant", role="original", label_mbid="label-1"),
            # Edition facets are not artist facets.
            FacetValue("version", "remaster", "Remaster", "high", (), None, None),
        )
    )

    assert _keys(changes) == [
        ("add", "era", "1980s"),
        ("add", "label", "elefant"),
        ("add", "origin", "irun"),
    ]
    by_slug = {change["slug"]: change for change in changes}
    assert by_slug["irun"] == {
        "artist_id": ARTIST_ID,
        "dimension": "origin",
        "slug": "irun",
        "action": "add",
        "before": None,
        "after": {
            "name": "irun",
            "confidence": "high",
            "sources": ["discogs", "mb"],
            "role": None,
            "label_mbid": None,
        },
    }
    assert by_slug["elefant"]["after"]["role"] == "original"
    assert by_slug["elefant"]["after"]["label_mbid"] == "label-1"
    assert by_slug["1980s"]["after"]["sources"] == ["mb"]


def test_unchanged_value_plans_nothing_and_changed_value_is_an_update() -> None:
    current = [_row("origin", "irun"), _row("era", "1980s", "medium")]

    assert (
        _plan(_result(_fv("origin", "Irun"), _fv("era", "1980s", "medium")), current)
        == []
    )

    changes = _plan(
        _result(_fv("origin", "Irun", "low"), _fv("era", "1980s", "medium", ("mb",))),
        current,
    )

    assert _keys(changes) == [("update", "era", "1980s"), ("update", "origin", "irun")]
    irun = changes[1]
    assert irun["after"]["confidence"] == "low"
    # `before` is the stored row, so an undo can put it back.
    assert irun["before"]["confidence"] == "high"
    assert irun["before"]["active"] is True
    assert irun["before"]["batch_id"] == 3
    assert irun["before"]["catalog_version"] == "2026-11-01"
    assert changes[0]["after"]["sources"] == ["mb"]


def test_same_slug_twice_is_planned_once_with_the_best_confidence() -> None:
    changes = _plan(
        _result(
            _fv("origin", "Irun", "low"),
            _fv("origin", "IRUN", "high", ("discogs",)),
            _fv("origin", "irun", "medium"),
        )
    )

    assert _keys(changes) == [("add", "origin", "irun")]
    assert changes[0]["after"]["confidence"] == "high"
    assert changes[0]["after"]["sources"] == ["discogs"]


def test_curated_value_is_not_added_or_removed() -> None:
    curated = {("origin", "irun")}

    assert _plan(_result(_fv("origin", "Irun")), curated=curated) == []
    # A curated value the catalog no longer gives is not a catalog row: no change.
    assert _plan(_result(), curated=curated) == []
    # A catalog row that duplicates a value a person curated since is dropped.
    changes = _plan(
        _result(_fv("origin", "Irun")), [_row("origin", "irun")], curated=curated
    )
    assert _keys(changes) == [("remove", "origin", "irun")]


def test_rejected_value_is_never_added() -> None:
    rejected = {("era", "1980s")}

    changes = _plan(
        _result(_fv("origin", "Irun"), _fv("era", "1980s")), rejected=rejected
    )

    assert _keys(changes) == [("add", "origin", "irun")]
    changes = _plan(
        _result(_fv("era", "1980s")), [_row("era", "1980s")], rejected=rejected
    )
    assert _keys(changes) == [("remove", "era", "1980s")]


def test_value_no_longer_given_is_removed_only_if_catalog_origin() -> None:
    stored = _row("origin", "bilbao")
    curated = {("era", "1980s")}

    changes = _plan(_result(_fv("origin", "Irun")), [stored], curated=curated)

    assert _keys(changes) == [("remove", "origin", "bilbao"), ("add", "origin", "irun")]
    remove = changes[0]
    assert remove["after"] is None
    assert remove["before"]["name"] == "bilbao"
    assert remove["before"]["updated_at"] == stored["updated_at"]


@pytest.mark.parametrize(
    ("found", "name_match"),
    [(False, None), (True, False)],
    ids=["not_found", "mismatch"],
)
def test_not_found_or_name_mismatch_changes_nothing(
    found: bool, name_match: bool | None
) -> None:
    current = [_row("origin", "bilbao")]

    changes = _plan(
        _result(_fv("origin", "Irun"), found=found, name_match=name_match), current
    )

    assert changes == []


def test_found_without_facet_data_changes_nothing() -> None:
    """An answer without facet data says nothing about the facets: the stored
    rows stay, even though an empty answer would remove them."""
    current = [_row("origin", "bilbao")]
    result = ArtistResult(
        id="mbid",
        found=True,
        name_match=True,
        facet_values=(),
        has_facet_data=False,
    )

    assert _plan(result, current) == []
    # The same answer with facet data (an empty list) removes them.
    assert _keys(_plan(_result(), current)) == [("remove", "origin", "bilbao")]


def test_unknown_name_match_is_treated_as_a_match() -> None:
    changes = _plan(_result(_fv("origin", "Irun"), name_match=None))

    assert _keys(changes) == [("add", "origin", "irun")]


def test_cap_of_12_keeps_preferred_dimensions() -> None:
    values = [
        *(
            _fv("era", f"{decade}s", "high")
            for decade in (1960, 1970, 1980, 1990, 2000)
        ),
        *(_fv("origin", f"Origin{i}", "medium") for i in range(4)),
        *(_fv("label", f"Label{i}", "low") for i in range(3)),
        _fv("label", "Elefant", "high"),
    ]
    current = [_row("era", "2000s")]
    # Two curated values leave room for ten catalog values.
    curated = {("origin", "irun"), ("era", "1920s")}

    changes = _plan(_result(*values), current, curated=curated, room=10)

    adds = {(c["dimension"], c["slug"]) for c in changes if c["action"] == "add"}
    assert {slug for dim, slug in adds if dim == "origin"} == {
        f"origin{i}" for i in range(4)
    }
    assert {slug for dim, slug in adds if dim == "label" and slug != "elefant"} == {
        f"label{i}" for i in range(3)
    }
    assert ("label", "elefant") in adds
    # Origin and label come first; era gets what is left, by name.
    assert {slug for dim, slug in adds if dim == "era"} == {"1960s", "1970s"}
    assert len(adds) == 10
    assert ("remove", "era", "2000s") in _keys(changes)


def test_no_room_removes_every_catalog_row() -> None:
    changes = _plan(_result(_fv("origin", "Irun")), [_row("origin", "irun")], room=0)

    assert _keys(changes) == [("remove", "origin", "irun")]


def test_low_confidence_is_added_inactive_flag_in_after() -> None:
    """A low value is planned like any other; `active` is not the planner's call.

    `apply_batch` decides it from the policy (see
    `test_auto_mode_batch_is_undoable`, where it is stored inactive).
    """
    changes = _plan(_result(_fv("era", "1990s", "low")))

    assert _keys(changes) == [("add", "era", "1990s")]
    assert changes[0]["after"]["confidence"] == "low"
    assert "active" not in changes[0]["after"]


# --- sweep ------------------------------------------------------------------


class FakeCatalog:
    """A catalog service: facet values per MBID, a version, failing blocks.

    Like the real service it answers once per item, and `name_match` compares
    each item's own name with the catalog's name for that MBID (`names`; an
    MBID without one matches any name).
    """

    def __init__(
        self,
        facets: dict[str, list[dict[str, Any]]] | None = None,
        *,
        version: str = VERSION,
        not_found: Iterable[str] = (),
        names: dict[str, str] | None = None,
        fail_status: dict[int, int] | None = None,
        timeouts: Iterable[int] = (),
        versions: dict[int, str] | None = None,
        no_facet_data: Iterable[str] = (),
    ) -> None:
        self.facets = facets or {}
        # MBIDs answered without `meta.facet_values` (facet tables absent).
        self.no_facet_data = set(no_facet_data)
        self.version = version
        self.not_found = set(not_found)
        self.names = names or {}
        self.fail_status = fail_status or {}
        self.timeouts = set(timeouts)
        self.versions = versions or {}
        self.calls: list[list[dict[str, str]]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/artists/batch"
        items = json.loads(request.content)["items"]
        call = len(self.calls)
        self.calls.append(items)
        if call in self.timeouts:
            raise httpx.ReadTimeout("synthetic timeout", request=request)
        if call in self.fail_status:
            return httpx.Response(self.fail_status[call], text="synthetic failure")
        results = []
        for item in reversed(items):  # the service answers in any order
            mbid = item["id"]
            if mbid in self.not_found:
                results.append({"id": mbid, "status": "not_found", "name_match": None})
                continue
            meta: dict[str, Any] = {"id": mbid}
            if mbid not in self.no_facet_data:
                meta["facet_values"] = self.facets.get(mbid, [])
            results.append(
                {
                    "id": mbid,
                    "status": "found",
                    "name_match": item["name"] == self.names.get(mbid, item["name"]),
                    "profile": {"name": item["name"]},
                    "meta": meta,
                }
            )
        return httpx.Response(
            200,
            json={
                "catalog_version": self.versions.get(call, self.version),
                "results": results,
            },
        )

    def client(self) -> BrainClient:
        return BrainClient(
            "http://brain.test", transport=httpx.MockTransport(self.handler)
        )


def _facet(
    dimension: str, name: str, confidence: str = "high", **extra: Any
) -> dict[str, Any]:
    return {
        "dimension": dimension,
        "slug": name.lower(),
        "name": name,
        "confidence": confidence,
        "sources": ["discogs", "mb"],
        **extra,
    }


def _artists(count: int, *, prefix: str | None = None) -> list[dict[str, Any]]:
    """Insert `count` artists with MBIDs in one statement; return them by id."""
    tag = prefix or uuid4().hex[:8]
    with transaction_scope() as session:
        rows = session.execute(
            text("""
                INSERT INTO library_artists (name, slug, mbid)
                SELECT 'Engine Artist ' || :tag || ' ' || g,
                       'engine-' || :tag || '-' || g,
                       'mbid-' || :tag || '-' || lpad(g::text, 4, '0')
                FROM generate_series(1, :count) AS g
                RETURNING id, name, mbid
            """),
            {"tag": tag, "count": count},
        ).mappings()
        return sorted((dict(row) for row in rows), key=lambda row: row["id"])


def _artist(name: str, mbid: str | None) -> dict[str, Any]:
    with transaction_scope() as session:
        row = session.execute(
            text("""
                INSERT INTO library_artists (name, slug, mbid)
                VALUES (:name, :slug, :mbid)
                RETURNING id, name, mbid
            """),
            {"name": name, "slug": uuid4().hex[:12], "mbid": mbid},
        ).mappings()
        return dict(row.one())


def _curate(artist_id: int, dimension: str, slug: str) -> None:
    with transaction_scope() as session:
        session.execute(
            text("""
                INSERT INTO library_artist_facets
                    (artist_id, dimension, slug, name, confidence, provenance)
                VALUES (:artist_id, :dimension, :slug, :slug, 'high', 'manual')
            """),
            {"artist_id": artist_id, "dimension": dimension, "slug": slug},
        )


def _rows(artist_id: int) -> list[tuple[str, str, str, bool]]:
    from crate.db.queries.catalog_facets import catalog_rows

    return [
        (row["dimension"], row["slug"], row["confidence"], row["active"])
        for row in catalog_rows([artist_id]).get(artist_id, [])
    ]


def _state(artist_id: int) -> dict[str, Any] | None:
    with transaction_scope() as session:
        row = (
            session.execute(
                text("""
                    SELECT status, name_match, catalog_version, error_code
                    FROM library_artist_catalog_state WHERE artist_id = :id
                """),
                {"id": artist_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row is not None else None


def _batch_count() -> int:
    with transaction_scope() as session:
        return int(
            session.execute(
                text("SELECT COUNT(*) FROM catalog_facet_batches")
            ).scalar_one()
        )


@pg_only
def test_sweep_blocks_of_200(pg_db) -> None:
    from crate.db.queries.catalog_facets import batch

    artists = _artists(401)
    no_mbid = _artist("Engine Artist Without MBID", None)
    too_long_name = _artist("x" * 2001, "mbid-too-long-name")
    too_long_id = _artist("Engine Artist Long Id", "m" * 201)
    catalog = FakeCatalog(
        {artist["mbid"]: [_facet("origin", "Irun")] for artist in artists},
        not_found=[artists[1]["mbid"]],
        names={artists[2]["mbid"]: "Somebody Else"},
    )

    summary = run_sweep(
        [*artists, no_mbid, too_long_name, too_long_id],
        catalog.client(),
        kind="sweep",
        mode="auto",
    )

    assert [len(call) for call in catalog.calls] == [200, 200, 1]
    assert [item["id"] for call in catalog.calls for item in call] == [
        artist["mbid"] for artist in artists
    ]
    assert catalog.calls[0][0]["name"] == artists[0]["name"]
    assert summary["processed"] == 401
    # Without an MBID or over the service's limits: never asked about.
    assert summary["skipped"] == 3
    assert summary["no_mbid"] == 1
    assert summary["stopped"] is False
    assert summary["found"] == 399
    assert summary["not_found"] == 1
    assert summary["mismatch"] == 1
    assert summary["pending"] == summary["error"] == 0
    assert summary["changes"] == {"add": 399, "update": 0, "remove": 0}
    assert summary["catalog_version"] == VERSION
    assert summary["catalog_versions"] == [VERSION]

    stored = batch(summary["batch_id"])
    assert stored["status"] == "applied"
    assert stored["kind"] == "sweep"
    assert stored["catalog_version"] == VERSION
    assert _rows(artists[0]["id"]) == [("origin", "irun", "high", True)]
    assert _rows(artists[1]["id"]) == []
    assert _rows(artists[2]["id"]) == []
    assert _state(artists[0]["id"]) == {
        "status": "found",
        "name_match": True,
        "catalog_version": VERSION,
        "error_code": None,
    }
    assert _state(artists[1]["id"])["status"] == "not_found"
    assert _state(artists[2]["id"]) == {
        "status": "mismatch",
        "name_match": False,
        "catalog_version": VERSION,
        "error_code": None,
    }
    assert _state(no_mbid["id"]) is None
    assert _state(too_long_name["id"]) is None
    assert _state(too_long_id["id"]) is None


@pg_only
def test_error_in_one_block_leaves_applied_values_and_marks_pending(pg_db) -> None:
    artists = _artists(201)
    first, last = artists[0], artists[-1]
    run_sweep(
        artists,
        FakeCatalog(
            {
                first["mbid"]: [_facet("origin", "Irun")],
                last["mbid"]: [_facet("era", "1980s")],
            }
        ).client(),
        kind="sweep",
        mode="auto",
    )
    assert _rows(last["id"]) == [("era", "1980s", "high", True)]

    # The new catalog drops both values, but the second block fails.
    catalog = FakeCatalog({}, version="2026-12-20", fail_status={1: 503})
    summary = run_sweep(artists, catalog.client(), kind="refresh", mode="auto")

    assert [len(call) for call in catalog.calls] == [200, 1]
    assert summary["found"] == 200
    assert summary["pending"] == 1
    assert summary["changes"] == {"add": 0, "update": 0, "remove": 1}
    assert _rows(first["id"]) == []
    # Nothing is taken away from the artists the catalog could not answer for.
    assert _rows(last["id"]) == [("era", "1980s", "high", True)]
    assert _state(last["id"]) == {
        "status": "pending",
        "name_match": None,
        "catalog_version": None,
        "error_code": "http_status",
    }
    assert _state(first["id"])["catalog_version"] == "2026-12-20"


@pg_only
@pytest.mark.parametrize(
    ("failure", "expected", "code"),
    [
        (429, "pending", "http_status"),
        (500, "pending", "http_status"),
        ("timeout", "pending", "timeout"),
        (422, "error", "http_status"),
    ],
    ids=["429", "500", "timeout", "422"],
)
def test_failed_block_is_pending_only_when_transient(
    pg_db, failure: int | str, expected: str, code: str
) -> None:
    artist = _artists(1)[0]
    if failure == "timeout":
        catalog = FakeCatalog(timeouts=[0])
    else:
        assert isinstance(failure, int)
        catalog = FakeCatalog(fail_status={0: failure})

    summary = run_sweep([artist], catalog.client(), kind="sweep", mode="auto")

    assert summary[expected] == 1
    assert summary["batch_id"] is None
    assert summary["catalog_version"] is None
    assert _state(artist["id"]) == {
        "status": expected,
        "name_match": None,
        "catalog_version": None,
        "error_code": code,
    }


@pg_only
@pytest.mark.parametrize("answer", ["mismatch", "not_found"])
def test_rows_survive_a_mismatch_or_not_found_answer(pg_db, answer: str) -> None:
    artist = _artists(1)[0]
    run_sweep(
        [artist],
        FakeCatalog(
            {artist["mbid"]: [_facet("origin", "Irun"), _facet("era", "1990s", "low")]}
        ).client(),
        kind="sweep",
        mode="auto",
    )
    stored = [("era", "1990s", "low", False), ("origin", "irun", "high", True)]
    assert _rows(artist["id"]) == stored
    batches = _batch_count()

    # The catalog now gives other values, but under another name or none at all.
    catalog = FakeCatalog(
        {artist["mbid"]: [_facet("era", "1980s")]},
        version="2026-12-20",
        names={artist["mbid"]: "Somebody Else"} if answer == "mismatch" else None,
        not_found=[artist["mbid"]] if answer == "not_found" else (),
    )
    summary = run_sweep([artist], catalog.client(), kind="refresh", mode="auto")

    assert summary[answer] == 1
    assert summary["batch_id"] is None
    assert summary["changes"] == {"add": 0, "update": 0, "remove": 0}
    assert _rows(artist["id"]) == stored
    assert _batch_count() == batches
    assert _state(artist["id"])["status"] == answer


@pg_only
@pytest.mark.parametrize("mode", ["auto", "review"])
def test_answer_without_facet_data_is_an_error_and_removes_nothing(
    pg_db, mode: str
) -> None:
    artists = _artists(2)
    with_data, without_data = artists
    run_sweep(
        artists,
        FakeCatalog(
            {
                with_data["mbid"]: [_facet("origin", "Irun")],
                without_data["mbid"]: [_facet("origin", "Bilbao")],
            }
        ).client(),
        kind="sweep",
        mode="auto",
    )
    stored = [("origin", "bilbao", "high", True)]
    assert _rows(without_data["id"]) == stored

    # A catalog published without its facet tables for one of them.
    catalog = FakeCatalog(
        {with_data["mbid"]: [_facet("origin", "Irun"), _facet("era", "1980s")]},
        version="2026-12-20",
        no_facet_data=[without_data["mbid"]],
    )
    summary = run_sweep(artists, catalog.client(), kind="refresh", mode=mode)

    assert summary["no_facet_data"] == 1
    assert summary["error"] == 1
    assert summary["found"] == 1
    assert summary["changes"] == {"add": 1, "update": 0, "remove": 0}
    assert _rows(without_data["id"]) == stored
    assert _state(without_data["id"]) == {
        "status": "error",
        "name_match": True,
        "catalog_version": "2026-12-20",
        "error_code": "no_facet_data",
    }
    assert _state(with_data["id"])["status"] == "found"


@pg_only
@pytest.mark.parametrize("matching_last", [True, False], ids=["last", "first"])
def test_artists_sharing_an_mbid_are_asked_about_separately(
    pg_db, matching_last: bool
) -> None:
    mbid = f"mbid-shared-{uuid4().hex[:8]}"
    right = _artist("Right Name", mbid)
    wrong = _artist("Wrong Name", mbid)
    catalog = FakeCatalog(
        {mbid: [_facet("origin", "Irun")]}, names={mbid: "Right Name"}
    )
    order = [wrong, right] if matching_last else [right, wrong]

    summary = run_sweep(order, catalog.client(), kind="sweep", mode="auto")

    assert _rows(wrong["id"]) == []
    assert _state(wrong["id"]) == {
        "status": "mismatch",
        "name_match": False,
        "catalog_version": VERSION,
        "error_code": None,
    }
    assert _rows(right["id"]) == [("origin", "irun", "high", True)]
    assert _state(right["id"])["status"] == "found"
    assert summary["found"] == summary["mismatch"] == 1
    # The client keeps one answer per MBID, so the two never share a block.
    assert all(
        len({item["id"] for item in call}) == len(call) for call in catalog.calls
    )
    assert [item["name"] for call in catalog.calls for item in call] == [
        artist["name"] for artist in order
    ]


@pg_only
def test_repeated_artist_is_asked_about_and_counted_once(pg_db) -> None:
    first, second = _artists(2)
    catalog = FakeCatalog({first["mbid"]: [_facet("origin", "Irun")]})

    summary = run_sweep(
        [first, second, first], catalog.client(), kind="sweep", mode="auto"
    )

    assert [[item["id"] for item in call] for call in catalog.calls] == [
        [first["mbid"], second["mbid"]]
    ]
    assert summary["processed"] == 2
    assert summary["found"] == 2
    assert summary["changes"] == {"add": 1, "update": 0, "remove": 0}


@pg_only
def test_should_stop_ends_the_sweep_between_blocks(pg_db) -> None:
    from crate.db.queries.catalog_facets import batch

    artists = _artists(401)
    catalog = FakeCatalog(
        {artist["mbid"]: [_facet("origin", "Irun")] for artist in artists}
    )

    summary = run_sweep(
        artists,
        catalog.client(),
        kind="sweep",
        mode="auto",
        should_stop=lambda: len(catalog.calls) >= 1,
    )

    assert [len(call) for call in catalog.calls] == [200]
    assert summary["stopped"] is True
    assert summary["processed"] == summary["found"] == 200
    # What was answered before the stop is still batched and applied.
    assert summary["changes"] == {"add": 200, "update": 0, "remove": 0}
    assert batch(summary["batch_id"])["status"] == "applied"
    assert _rows(artists[199]["id"]) == [("origin", "irun", "high", True)]
    assert _state(artists[199]["id"])["status"] == "found"
    assert _rows(artists[200]["id"]) == []
    assert _state(artists[200]["id"]) is None


@pg_only
def test_review_mode_creates_previewed_batch_without_writing_values(pg_db) -> None:
    from crate.db.queries.catalog_facets import batch, batch_changes

    artist = _artists(1)[0]
    catalog = FakeCatalog({artist["mbid"]: [_facet("origin", "Irun")]})

    summary = run_sweep([artist], catalog.client(), kind="enrichment", mode="review")

    assert summary["changes"] == {"add": 1, "update": 0, "remove": 0}
    stored = batch(summary["batch_id"])
    assert stored["status"] == "previewed"
    assert stored["kind"] == "enrichment"
    assert stored["mode"] == "review"
    recorded = batch_changes(summary["batch_id"], 10, 0)
    assert [(c["dimension"], c["slug"], c["action"]) for c in recorded] == [
        ("origin", "irun", "add")
    ]
    assert _rows(artist["id"]) == []
    assert _state(artist["id"])["status"] == "found"


@pg_only
def test_auto_mode_batch_is_undoable(pg_db) -> None:
    from crate.db.queries.catalog_facets import batch
    from crate.db.repositories.catalog_facets import undo_batch

    artist = _artists(1)[0]
    _curate(artist["id"], "era", "1980s")
    catalog = FakeCatalog(
        {
            artist["mbid"]: [
                _facet("origin", "Irun"),
                _facet("era", "1980s"),
                _facet("era", "1990s", "low"),
                _facet("label", "Elefant", role="original", label_mbid="label-1"),
            ]
        }
    )

    summary = run_sweep([artist], catalog.client(), kind="sweep", mode="auto")

    assert summary["changes"] == {"add": 3, "update": 0, "remove": 0}
    # The curated era is not duplicated; the low era is kept but hidden.
    assert _rows(artist["id"]) == [
        ("era", "1990s", "low", False),
        ("label", "elefant", "high", True),
        ("origin", "irun", "high", True),
    ]
    assert batch(summary["batch_id"])["status"] == "applied"

    undo = undo_batch(summary["batch_id"])

    assert undo["deleted"] == 3
    assert _rows(artist["id"]) == []
    assert batch(summary["batch_id"])["status"] == "undone"


@pg_only
def test_second_sweep_with_same_version_is_empty(pg_db) -> None:
    artists = _artists(3)
    facets = {
        artists[0]["mbid"]: [_facet("origin", "Irun"), _facet("era", "1990s", "low")],
        artists[1]["mbid"]: [
            _facet("label", "Elefant", role="original", label_mbid="l-1")
        ],
    }
    first = run_sweep(artists, FakeCatalog(facets).client(), kind="sweep", mode="auto")
    assert first["changes"]["add"] == 3
    batches = _batch_count()

    second = run_sweep(artists, FakeCatalog(facets).client(), kind="sweep", mode="auto")

    assert second["batch_id"] is None
    assert second["changes"] == {"add": 0, "update": 0, "remove": 0}
    assert second["found"] == 3
    assert second["catalog_version"] == VERSION
    assert _batch_count() == batches


@pg_only
def test_blocks_with_different_versions_are_reported(pg_db) -> None:
    from crate.db.queries.catalog_facets import batch

    artists = _artists(201)
    catalog = FakeCatalog(
        {artists[0]["mbid"]: [_facet("origin", "Irun")]},
        versions={1: "2026-12-20"},
    )

    summary = run_sweep(artists, catalog.client(), kind="sweep", mode="auto")

    assert summary["catalog_versions"] == [VERSION, "2026-12-20"]
    assert summary["catalog_version"] == "2026-12-20"
    assert batch(summary["batch_id"])["catalog_version"] == "2026-12-20"
    assert _state(artists[0]["id"])["catalog_version"] == VERSION
    assert _state(artists[-1]["id"])["catalog_version"] == "2026-12-20"


def _previewed_changes(batch_id: int) -> list[tuple[int, str, str]]:
    from crate.db.queries.catalog_facets import batch_changes

    return [
        (row["artist_id"], row["dimension"], row["slug"])
        for row in batch_changes(batch_id, 100, 0)
    ]


@pg_only
def test_second_preview_of_the_same_version_supersedes_the_first(pg_db) -> None:
    from crate.db.queries.catalog_facets import batch

    artists = _artists(2)
    facets = {artist["mbid"]: [_facet("origin", "Irun")] for artist in artists}
    first = run_sweep(
        artists, FakeCatalog(facets).client(), kind="sweep", mode="review"
    )

    second = run_sweep(
        artists, FakeCatalog(facets).client(), kind="enrichment", mode="review"
    )

    assert batch(second["batch_id"])["status"] == "previewed"
    assert len(_previewed_changes(second["batch_id"])) == 2
    old = batch(first["batch_id"])
    assert old["status"] == "failed"
    assert old["summary"]["reason"] == "superseded"
    assert old["summary"]["superseded_by"] == second["batch_id"]
    assert _previewed_changes(first["batch_id"]) == []


@pg_only
def test_newer_preview_supersedes_only_the_artists_it_covered(pg_db) -> None:
    from crate.db.queries.catalog_facets import batch

    covered, left_out, no_change = _artists(3)
    old = run_sweep(
        [covered, left_out, no_change],
        FakeCatalog(
            {
                a["mbid"]: [_facet("origin", "Irun")]
                for a in (covered, left_out, no_change)
            }
        ).client(),
        kind="sweep",
        mode="review",
    )
    # A newer catalog: `covered` gets a new value; `no_change` lost its value,
    # which it never had stored, so nothing changes for it, but the old
    # preview's `add` is no longer what the catalog says.
    newer = run_sweep(
        [covered, no_change],
        FakeCatalog(
            {covered["mbid"]: [_facet("era", "1980s")]}, version="2026-12-20"
        ).client(),
        kind="refresh",
        mode="review",
    )

    assert _previewed_changes(newer["batch_id"]) == [(covered["id"], "era", "1980s")]
    assert batch(old["batch_id"])["status"] == "previewed"
    assert _previewed_changes(old["batch_id"]) == [(left_out["id"], "origin", "irun")]


@pg_only
def test_sweep_without_changes_supersedes_older_previews(pg_db) -> None:
    from crate.db.queries.catalog_facets import batch

    artist = _artists(1)[0]
    old = run_sweep(
        [artist],
        FakeCatalog({artist["mbid"]: [_facet("origin", "Irun")]}).client(),
        kind="sweep",
        mode="review",
    )

    # The catalog no longer gives the value: nothing to change, no batch.
    newer = run_sweep(
        [artist],
        FakeCatalog({}, version="2026-12-20").client(),
        kind="refresh",
        mode="review",
    )

    assert newer["batch_id"] is None
    closed = batch(old["batch_id"])
    assert closed["status"] == "failed"
    assert closed["summary"]["reason"] == "superseded"
    assert closed["summary"]["superseded_by"] is None


@pg_only
def test_auto_sweep_supersedes_previewed_changes_of_the_same_artists(pg_db) -> None:
    from crate.db.queries.catalog_facets import batch

    artist, other = _artists(2)
    old = run_sweep(
        [artist, other],
        FakeCatalog(
            {a["mbid"]: [_facet("origin", "Irun")] for a in (artist, other)}
        ).client(),
        kind="sweep",
        mode="review",
    )

    applied = run_sweep(
        [artist],
        FakeCatalog({artist["mbid"]: [_facet("era", "1980s")]}).client(),
        kind="enrichment",
        mode="auto",
    )

    assert batch(applied["batch_id"])["status"] == "applied"
    assert _rows(artist["id"]) == [("era", "1980s", "high", True)]
    assert batch(old["batch_id"])["status"] == "previewed"
    assert _previewed_changes(old["batch_id"]) == [(other["id"], "origin", "irun")]


@pg_only
def test_supersession_leaves_applied_undone_and_policy_batches_alone(pg_db) -> None:
    from crate.db.queries.catalog_facets import batch
    from crate.db.repositories import catalog_facets as repo

    artist = _artists(1)[0]
    facets = {artist["mbid"]: [_facet("origin", "Irun")]}
    applied = run_sweep(
        [artist], FakeCatalog(facets).client(), kind="sweep", mode="auto"
    )
    undone = run_sweep(
        [artist],
        FakeCatalog({artist["mbid"]: [_facet("era", "1980s")]}).client(),
        kind="sweep",
        mode="auto",
    )
    repo.undo_batch(undone["batch_id"])
    policy = repo.create_batch("policy", "review", VERSION)

    run_sweep(
        [artist],
        FakeCatalog({artist["mbid"]: [_facet("era", "1990s")]}).client(),
        kind="sweep",
        mode="review",
    )

    assert batch(applied["batch_id"])["status"] == "applied"
    assert len(_previewed_changes(applied["batch_id"])) == 1
    assert batch(undone["batch_id"])["status"] == "undone"
    assert batch(policy)["status"] == "previewed"


def test_sweep_rejects_unknown_kind_or_mode() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("no call expected")

    client = BrainClient("http://brain.test", transport=httpx.MockTransport(handler))
    with pytest.raises(ValueError):
        run_sweep([], client, kind="policy", mode="auto")
    with pytest.raises(ValueError):
        run_sweep([], client, kind="sweep", mode="later")
