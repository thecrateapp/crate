"""FED4: fenced per-peer lease writes on the catalog cursor."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.conftest import approve_federation_node

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


@pytest.fixture
def peer(pg_db):
    from crate.db.repositories.federation_catalog_fence import (
        begin_catalog_sync_session,
    )
    from crate.db.tx import transaction_scope

    del pg_db
    node_uid = str(uuid4())
    with transaction_scope() as session:
        approve_federation_node(session, node_uid)
        generation = begin_catalog_sync_session(node_uid, session=session)
    return node_uid, generation


def _row(node_uid):
    from crate.db.tx import read_scope

    with read_scope() as session:
        return (
            session.execute(
                text(
                    "SELECT lease_expires_at, lease_revoked_at, updated_at, "
                    "retry_after, consecutive_failures, last_error "
                    "FROM federation_catalog_cursors WHERE node_uid = CAST(:n AS uuid)"
                ),
                {"n": node_uid},
            )
            .mappings()
            .one()
        )


def test_renew_writes_only_when_due(peer):
    from crate.db.repositories.federation_catalog import renew_catalog_lease

    node_uid, generation = peer
    assert (
        renew_catalog_lease(node_uid, sync_generation=generation, now=NOW) == "renewed"
    )
    first = _row(node_uid)
    assert first["lease_expires_at"] == NOW + timedelta(hours=24)

    assert renew_catalog_lease(node_uid, sync_generation=generation, now=NOW) is None
    again = _row(node_uid)
    assert again["lease_expires_at"] == first["lease_expires_at"]
    assert again["updated_at"] == first["updated_at"]

    later = NOW + timedelta(hours=13)
    assert (
        renew_catalog_lease(node_uid, sync_generation=generation, now=later)
        == "renewed"
    )
    assert _row(node_uid)["lease_expires_at"] == later + timedelta(hours=24)


def test_renew_after_expiry_restores(peer):
    # G5: an expired lease hid the peer, so renewing it is a restore.
    from crate.db.repositories.federation_catalog import renew_catalog_lease

    node_uid, generation = peer
    renew_catalog_lease(node_uid, sync_generation=generation, now=NOW)
    expired = NOW + timedelta(hours=25)
    assert (
        renew_catalog_lease(node_uid, sync_generation=generation, now=expired)
        == "restored"
    )
    assert _row(node_uid)["lease_expires_at"] == expired + timedelta(hours=24)
    exactly = expired + timedelta(hours=24)
    assert (
        renew_catalog_lease(node_uid, sync_generation=generation, now=exactly)
        == "restored"
    )


def test_renew_stamps_updated_at_from_the_database_clock(peer):
    # M1: the caller's clock only sets the lease expiry.
    from crate.db.repositories.federation_catalog import renew_catalog_lease

    node_uid, generation = peer
    future = datetime.now(UTC) + timedelta(days=30)
    renew_catalog_lease(node_uid, sync_generation=generation, now=future)

    row = _row(node_uid)
    assert row["lease_expires_at"] == future + timedelta(hours=24)
    assert row["updated_at"] < datetime.now(UTC) + timedelta(minutes=1)


def test_revoke_then_renew_clears_revocation(peer):
    from crate.db.repositories.federation_catalog import (
        renew_catalog_lease,
        revoke_catalog_lease,
    )

    node_uid, generation = peer
    renew_catalog_lease(node_uid, sync_generation=generation, now=NOW)
    assert revoke_catalog_lease(node_uid, sync_generation=generation) is True
    first = _row(node_uid)
    assert first["lease_revoked_at"] is not None
    # F8: a revocation backs off the next poll without recording a failure.
    assert first["retry_after"] is not None
    assert first["consecutive_failures"] == 0
    assert first["last_error"] is None

    # Already revoked: not a new revocation, the first revocation time is kept,
    # and the backoff is set again.
    assert revoke_catalog_lease(node_uid, sync_generation=generation) is False
    again = _row(node_uid)
    assert again["lease_revoked_at"] == first["lease_revoked_at"]
    assert again["retry_after"] is not None
    assert again["consecutive_failures"] == 0

    # Fresh lease, but revoked: renewal still writes, clears the revocation
    # and its backoff, and says it restored access.
    assert (
        renew_catalog_lease(node_uid, sync_generation=generation, now=NOW) == "restored"
    )
    row = _row(node_uid)
    assert row["lease_revoked_at"] is None
    assert row["retry_after"] is None
    assert row["lease_expires_at"] == NOW + timedelta(hours=24)


def test_lease_writes_are_fenced(peer):
    from crate.db.repositories.federation_catalog import (
        renew_catalog_lease,
        revoke_catalog_lease,
    )
    from crate.db.repositories.federation_catalog_fence import (
        CatalogSyncFenced,
        begin_catalog_sync_session,
    )

    node_uid, stale = peer
    current = begin_catalog_sync_session(node_uid)
    assert current > stale
    before = _row(node_uid)

    with pytest.raises(CatalogSyncFenced):
        renew_catalog_lease(node_uid, sync_generation=stale, now=NOW)
    with pytest.raises(CatalogSyncFenced):
        revoke_catalog_lease(node_uid, sync_generation=stale)
    assert _row(node_uid) == before
