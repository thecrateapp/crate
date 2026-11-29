from datetime import UTC, datetime, timedelta

import pytest

from crate.federation.integrity import (
    DigestCollector,
    bucket_id,
    bucket_uid_bounds,
    choose_prefix_len,
    fingerprint_line,
    parse_bucket_id,
)

_NONE = dict(
    title=None, artist=None, album=None, year=None, track_number=None, disc_number=None
)


def _row(**over):
    return {**_NONE, **over}


def test_fingerprint_normalises_none_and_numbers():
    expected = "track\x1fa\x1f\x1f\x1fX\x1f\x1f3\x1f".encode()
    kwargs = dict(
        entity_type="track",
        uid="a",
        title=None,
        artist=None,
        album="X",
        year=None,
        disc_number=None,
    )
    assert fingerprint_line(track_number=3, **kwargs) == expected
    assert fingerprint_line(track_number=3.0, **kwargs) == expected


def test_choose_prefix_len():
    cases = {0: 1, 2048: 1, 2049: 2, 140000: 3, 11000: 2, 1050: 1, 10**8: 4}
    for count, expected in cases.items():
        assert choose_prefix_len(count) == expected


def test_bucket_id():
    assert bucket_id("track", "3fa12345", 3) == "track:3fa"


def test_bucket_uid_bounds():
    assert bucket_uid_bounds("3fa") == (
        "3fa00000-0000-0000-0000-000000000000",
        "3fb00000-0000-0000-0000-000000000000",
    )
    assert bucket_uid_bounds("fff")[1] is None
    assert bucket_uid_bounds("0") == (
        "00000000-0000-0000-0000-000000000000",
        "10000000-0000-0000-0000-000000000000",
    )


def test_parse_bucket_id_accepts_and_rejects():
    assert parse_bucket_id("track:3fa") == ("track", "3fa")
    for bad in ("genre:00", "track:", "track:3FA", "track:12345"):
        with pytest.raises(ValueError):
            parse_bucket_id(bad)


def _rows():
    return [
        ("track", f"{p}0000000-0000-0000-0000-000000000001", _row(title=f"t{p}"))
        for p in "0123456789abcdef"
    ] + [
        ("track", f"{p}1000000-0000-0000-0000-000000000002", _row(title=f"u{p}"))
        for p in "0123456789abcdef"
    ]


def _collect(rows):
    c = DigestCollector()
    for et, uid, f in sorted(rows, key=lambda r: (r[0], r[1])):
        c.add(et, uid, **f)
    return c


def test_collector_is_order_and_bucket_stable():
    rows = _rows()
    lens_a, a = _collect(rows).finish()
    lens_b, b = _collect(list(reversed(rows))).finish()
    assert (lens_a, a) == (lens_b, b)
    assert lens_a == {"track": 1}
    assert len(a) == 16

    changed = [
        (et, uid, _row(title="CHANGED") if i == 3 else f)
        for i, (et, uid, f) in enumerate(rows)
    ]
    _, c = _collect(changed).finish()
    assert sum(1 for k in a if a[k] != c[k]) == 1

    removed = rows[:-1]
    _, d = _collect(removed).finish()
    assert [k for k in a if d.get(k) != a[k]] == ["track:f"]

    only = [r for r in rows if r[1].startswith("f")]
    _, e = _collect(only[:1]).finish()
    assert list(e) == ["track:f"]
    assert _collect(rows).counts() == {"track": 32}

    lens_f, f = _collect(rows).finish({"track": 2})
    assert lens_f == {"track": 2}
    assert len(f) == 32


def test_collector_rejects_out_of_order():
    c = DigestCollector()
    c.add("track", "b0000000", **_NONE)
    with pytest.raises(ValueError):
        c.add("track", "a0000000", **_NONE)
    with pytest.raises(ValueError):
        c.add("track", "b0000000", **_NONE)


def test_first_check_offset_is_deterministic_and_bounded():
    from crate.federation.integrity import first_check_offset

    peer = "11111111-1111-1111-1111-111111111111"
    local = "22222222-2222-2222-2222-222222222222"
    assert first_check_offset(peer, local) == first_check_offset(peer, local)
    offsets = {
        first_check_offset(f"{i:08x}-0000-4000-8000-000000000000", local)
        for i in range(64)
    }
    assert len(offsets) > 32  # spread, not one shared instant
    assert all(timedelta(0) <= o < timedelta(hours=24) for o in offsets)
    assert first_check_offset(peer, local) != first_check_offset(peer, "other")


def test_first_check_due_before_and_after_offset():
    from crate.federation.integrity import (
        FIRST_CHECK_WINDOW,
        first_check_due,
        first_check_offset,
    )

    day = datetime(2026, 11, 30, tzinfo=UTC)
    for peer in (f"{i:08x}-0000-4000-8000-000000000000" for i in range(32)):
        opens = day + first_check_offset(peer)
        assert first_check_due(peer, opens)
        assert first_check_due(peer, opens + FIRST_CHECK_WINDOW - timedelta(seconds=1))
        assert not first_check_due(peer, opens - timedelta(seconds=1))
        assert not first_check_due(peer, opens + FIRST_CHECK_WINDOW)
        # Naive datetimes are read as UTC.
        assert first_check_due(peer, opens.replace(tzinfo=None))
