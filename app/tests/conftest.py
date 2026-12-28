"""Shared test fixtures for the Crate backend test suite.

PostgreSQL strategy (cascading):
  1. If env vars point to an existing PG (e.g. the dev container), use it.
  2. If Docker is available, spin up a PG 15 container via Testcontainers.
  3. If neither works, tests that need PG are skipped.

This keeps "pytest just works" on CI (Docker available) AND on a laptop
where the dev stack is already running.
"""

import atexit
import os
import sys
import types

# Unit tests call AI handlers and the runtime directly, outside an AI-lane task;
# tests/test_ai_lane_guard.py enforces the production default itself.
os.environ.setdefault("CRATE_AI_LANE_GUARD", "off")
from contextlib import suppress
from unittest.mock import MagicMock

import pytest

# ── Mock psycopg2 if not installed ──────────────────────────────────

try:
    import psycopg2

    _HAS_PSYCOPG2 = True
except ImportError:
    _HAS_PSYCOPG2 = False
    _mock_psycopg2 = types.ModuleType("psycopg2")
    _mock_psycopg2.extras = types.ModuleType("psycopg2.extras")
    _mock_psycopg2.pool = types.ModuleType("psycopg2.pool")
    _mock_psycopg2.sql = types.ModuleType("psycopg2.sql")
    _mock_psycopg2.extras.RealDictCursor = MagicMock()
    _mock_psycopg2.pool.ThreadedConnectionPool = MagicMock()
    _mock_psycopg2.OperationalError = Exception
    sys.modules["psycopg2"] = _mock_psycopg2
    sys.modules["psycopg2.extras"] = _mock_psycopg2.extras
    sys.modules["psycopg2.pool"] = _mock_psycopg2.pool
    sys.modules["psycopg2.sql"] = _mock_psycopg2.sql

# Mock other optional deps that may not be installed locally
for mod_name in (
    "musicbrainzngs",
    "mutagen",
    "watchdog",
    "thefuzz",
    "thefuzz.fuzz",
    "rich",
    "jwt",
    "bcrypt",
):
    if mod_name not in sys.modules:
        try:
            __import__(mod_name)
        except ImportError:
            mock_mod = MagicMock()
            mock_mod.__version__ = "0.0.0"
            sys.modules[mod_name] = mock_mod

# ── PostgreSQL availability (cascading strategy) ───────────────────

PG_AVAILABLE = False
_test_dsn = None  # type: str | None
_tc_container = None  # Testcontainers instance, kept alive for session
TEST_DB_NAME = "crate_test"


def approve_federation_node(session, node_uid: str) -> None:
    from sqlalchemy import text

    session.execute(
        text(
            """
            INSERT INTO federation_nodes
                (node_uid, display_name, api_base_url, active_key_id, trust_state)
            VALUES
                (CAST(:node_uid AS uuid), 'Remote fixture', :api_base_url, 'key-1', 'approved')
            ON CONFLICT (node_uid) DO UPDATE
            SET trust_state = 'approved', disabled_at = NULL
            """
        ),
        {
            "node_uid": node_uid,
            "api_base_url": f"https://{node_uid}.example.test",
        },
    )


def _try_env_pg() -> bool:
    """Try connecting to a PG instance for testing.

    CRITICAL: always uses ``crate_test`` as database name, never the
    main application database. The pg_db fixture creates disposable
    clones from a migrated template and drops only names it owns.
    """
    global PG_AVAILABLE, _test_dsn
    if not _HAS_PSYCOPG2:
        return False
    try:
        user = os.environ.get("CRATE_POSTGRES_USER", "crate")
        password = os.environ.get("CRATE_POSTGRES_PASSWORD", "crate")
        host = os.environ.get("CRATE_POSTGRES_HOST", "localhost")
        port = os.environ.get("CRATE_POSTGRES_PORT", "5432")

        # ALWAYS use crate_test — NEVER read CRATE_POSTGRES_DB here.
        # The test fixture drops the entire public schema on every test.
        db = TEST_DB_NAME

        # Try to create the test database if it doesn't exist yet.
        try:
            admin_dsn = f"postgresql://{user}:{password}@{host}:{port}/{user}"
            admin_conn = psycopg2.connect(admin_dsn)
            admin_conn.autocommit = True
            with admin_conn.cursor() as c:
                c.execute(
                    "SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB_NAME,)
                )
                if not c.fetchone():
                    # TEST_DB_NAME is a constant ("crate_test") — safe to
                    # interpolate as an identifier. DDL params can't use %s.
                    from psycopg2 import sql as _sql

                    c.execute(
                        _sql.SQL("CREATE DATABASE {} OWNER {}").format(
                            _sql.Identifier(TEST_DB_NAME),
                            _sql.Identifier(user),
                        )
                    )
            admin_conn.close()
        except Exception:
            pass

        dsn = f"postgresql://{user}:{password}@{host}:{port}/{db}"
        conn = psycopg2.connect(dsn)
        conn.close()
        # Pin the pytest process to the test DB early so any accidental
        # import-time DB access cannot hit the local dev database.
        os.environ["CRATE_POSTGRES_DB"] = TEST_DB_NAME
        os.environ.setdefault("POSTGRES_SUPERUSER_USER", user)
        os.environ.setdefault("POSTGRES_SUPERUSER_PASSWORD", password)
        os.environ.setdefault("POSTGRES_SUPERUSER_DB", TEST_DB_NAME)
        _test_dsn = dsn
        PG_AVAILABLE = True
        return True
    except Exception:
        return False


def _try_testcontainers() -> bool:
    """Spin up a PG 15 container via testcontainers-python."""
    global PG_AVAILABLE, _test_dsn, _tc_container
    if not _HAS_PSYCOPG2:
        return False
    try:
        from testcontainers.postgres import PostgresContainer
    except ImportError:
        return False
    try:
        container = PostgresContainer(
            image="pgvector/pgvector:pg15",
            username="crate",
            password="crate",
            dbname=TEST_DB_NAME,
        )
        container.start()

        # Extract connection params and set env vars so init_db() picks
        # them up without any extra plumbing.
        host = container.get_container_host_ip()
        port = container.get_exposed_port(5432)
        os.environ["CRATE_POSTGRES_USER"] = "crate"
        os.environ["CRATE_POSTGRES_PASSWORD"] = "crate"
        os.environ["CRATE_POSTGRES_HOST"] = host
        os.environ["CRATE_POSTGRES_PORT"] = str(port)
        os.environ["CRATE_POSTGRES_DB"] = TEST_DB_NAME
        os.environ["POSTGRES_SUPERUSER_USER"] = "crate"
        os.environ["POSTGRES_SUPERUSER_PASSWORD"] = "crate"
        os.environ["POSTGRES_SUPERUSER_DB"] = TEST_DB_NAME

        dsn = f"postgresql://crate:crate@{host}:{port}/{TEST_DB_NAME}"

        # Verify connectivity
        conn = psycopg2.connect(dsn)
        conn.close()

        _test_dsn = dsn
        _tc_container = container
        PG_AVAILABLE = True
        return True
    except Exception as exc:
        print(f"[conftest] Testcontainers PG failed: {exc}")
        return False


# Run the cascade once at import time
if not _try_env_pg():
    _try_testcontainers()


def _shutdown_tc():
    global _tc_container
    if _tc_container is not None:
        with suppress(Exception):
            _tc_container.stop()
        _tc_container = None


atexit.register(_shutdown_tc)


# ── Fixtures ───────────────────────────────────────────────────────


@pytest.fixture(scope="session", autouse=True)
def test_runtime_data_dir(tmp_path_factory):
    previous = os.environ.get("DATA_DIR")
    os.environ["DATA_DIR"] = str(tmp_path_factory.mktemp("crate_runtime_data"))
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("DATA_DIR", None)
        else:
            os.environ["DATA_DIR"] = previous


@pytest.fixture(autouse=True)
def radio_without_facet_reads(request):
    """Radio unit tests that fake retrieval must not reach Postgres for facets.

    The engine reads facet neighbours and profiles through two functions; a test
    that uses `pg_db` exercises the real ones. Restored by hand for the same
    reason as `isolated_provider_cooldowns`.
    """
    if "pg_db" in request.fixturenames:
        yield None
        return
    from crate import radio_engine
    from crate.db import paths_path_builder, paths_scene

    previous = (radio_engine._facet_neighbour_keys, radio_engine._load_facet_rows)
    builder_previous = (
        paths_path_builder._facet_neighbour_keys,
        paths_path_builder._load_facet_rows,
    )
    radio_engine._facet_neighbour_keys = lambda *_args, **_kwargs: []
    radio_engine._load_facet_rows = lambda *_args, **_kwargs: {}
    paths_path_builder._facet_neighbour_keys = lambda *_args, **_kwargs: []
    paths_path_builder._load_facet_rows = lambda *_args, **_kwargs: {}
    scene_previous = paths_scene._load_facet_rows
    paths_scene._load_facet_rows = lambda *_args, **_kwargs: {}
    try:
        yield previous  # (the real neighbour lookup, the real facet reader)
    finally:
        radio_engine._facet_neighbour_keys, radio_engine._load_facet_rows = previous
        (
            paths_path_builder._facet_neighbour_keys,
            paths_path_builder._load_facet_rows,
        ) = builder_previous
        paths_scene._load_facet_rows = scene_previous


@pytest.fixture(autouse=True)
def isolated_provider_cooldowns():
    """A 429 in one test must not leave a provider in cooldown for the next.

    This restores by hand instead of requesting ``monkeypatch``: an autouse
    fixture that instantiates ``monkeypatch`` first changes the teardown order
    that ``test_auth_fixture_isolation`` guards.
    """
    from crate import provider_rate_limits

    previous = (
        provider_rate_limits._FALLBACK_COOLDOWN_UNTIL,
        provider_rate_limits.get_redis,
    )
    provider_rate_limits._FALLBACK_COOLDOWN_UNTIL = {}
    provider_rate_limits.get_redis = lambda: None
    try:
        yield
    finally:
        (
            provider_rate_limits._FALLBACK_COOLDOWN_UNTIL,
            provider_rate_limits.get_redis,
        ) = previous


@pytest.fixture
def pg_db(pg_database_factory):
    """Provide an isolated clone of the migrated and seeded test template."""
    if not PG_AVAILABLE or not _test_dsn:
        pytest.skip("PostgreSQL not available")

    if not _test_dsn.endswith(f"/{TEST_DB_NAME}"):
        raise RuntimeError(f"Refusing to run pg_db against non-test DSN: {_test_dsn!r}")
    original_admin_password = os.environ.get("DEFAULT_ADMIN_PASSWORD")
    if not original_admin_password:
        os.environ["DEFAULT_ADMIN_PASSWORD"] = "admin"
    original_database = os.environ.get("CRATE_POSTGRES_DB")
    database_name = pg_database_factory.create_clone()
    os.environ["CRATE_POSTGRES_DB"] = database_name

    import crate.db as db_mod

    from crate.db.engine import reset_engine
    from crate.genre_taxonomy import invalidate_runtime_taxonomy_cache

    reset_engine()
    invalidate_runtime_taxonomy_cache()
    try:
        yield db_mod
    finally:
        invalidate_runtime_taxonomy_cache()
        reset_engine()
        if original_database is None:
            os.environ.pop("CRATE_POSTGRES_DB", None)
        else:
            os.environ["CRATE_POSTGRES_DB"] = original_database
        pg_database_factory.drop_database(database_name)
        if original_admin_password is None:
            os.environ.pop("DEFAULT_ADMIN_PASSWORD", None)
        else:
            os.environ["DEFAULT_ADMIN_PASSWORD"] = original_admin_password


@pytest.fixture(scope="session")
def pg_database_factory():
    """Build the migrated/seeded PostgreSQL template once per pytest process."""
    if not PG_AVAILABLE or not _test_dsn:
        pytest.skip("PostgreSQL not available")
    if not _test_dsn.endswith(f"/{TEST_DB_NAME}"):
        raise RuntimeError(f"Refusing to template non-test DSN: {_test_dsn!r}")

    from tests.postgres_test_database import PostgresTestDatabaseFactory

    factory = PostgresTestDatabaseFactory(
        base_dsn=_test_dsn,
        database_prefix=TEST_DB_NAME,
    )
    original_database = os.environ.get("CRATE_POSTGRES_DB")
    original_admin_password = os.environ.get("DEFAULT_ADMIN_PASSWORD")
    if not original_admin_password:
        os.environ["DEFAULT_ADMIN_PASSWORD"] = "admin"
    original_dev_admin_seed = os.environ.get("CRATE_DEV_ADMIN_SEED")
    os.environ["CRATE_DEV_ADMIN_SEED"] = "true"

    def initialize(database_name: str) -> None:
        import crate.db as db_mod
        from crate.db.engine import reset_engine

        os.environ["CRATE_POSTGRES_DB"] = database_name
        reset_engine()
        try:
            db_mod.init_db()
        finally:
            reset_engine()

    try:
        factory.create_template_database(initialize)
        if original_database is None:
            os.environ.pop("CRATE_POSTGRES_DB", None)
        else:
            os.environ["CRATE_POSTGRES_DB"] = original_database
        yield factory
    finally:
        from crate.db.engine import reset_engine

        reset_engine()
        if original_database is None:
            os.environ.pop("CRATE_POSTGRES_DB", None)
        else:
            os.environ["CRATE_POSTGRES_DB"] = original_database
        if original_admin_password is None:
            os.environ.pop("DEFAULT_ADMIN_PASSWORD", None)
        else:
            os.environ["DEFAULT_ADMIN_PASSWORD"] = original_admin_password
        if original_dev_admin_seed is None:
            os.environ.pop("CRATE_DEV_ADMIN_SEED", None)
        else:
            os.environ["CRATE_DEV_ADMIN_SEED"] = original_dev_admin_seed
        factory.close()


@pytest.fixture
def test_app(monkeypatch):
    """Provide a FastAPI TestClient with mocked DB layer."""
    from unittest.mock import patch

    try:
        from fastapi.testclient import TestClient
    except ImportError:
        pytest.skip("FastAPI/httpx not installed")

    mock_config = {
        "library_path": "/tmp/test_crate_library",
        "audio_extensions": [".flac", ".mp3", ".m4a"],
        "exclude_dirs": [],
    }

    async def _fake_resolve_user(self, request):
        return {
            "id": 1,
            "email": "test@test.com",
            "role": "admin",
            "username": "testadmin",
            "name": "Test Admin",
        }

    monkeypatch.setattr(
        "crate.api.auth.AuthMiddleware.resolve_user", _fake_resolve_user
    )

    with (
        patch("crate.api._deps.load_config", return_value=mock_config),
        patch("crate.db.init_db"),
        patch("crate.api.cache_events.broadcast_invalidation"),
        patch(
            "crate.db.repositories.global_catalog_state.get_catalog_state",
            return_value={"status": "ready"},
        ),
        patch(
            "crate.api.catalog.get_catalog_state",
            return_value={"status": "ready"},
        ),
    ):
        from crate.api import create_app

        app = create_app()
        client = TestClient(app)
        yield client


@pytest.fixture
def pending_oauth_verifier(monkeypatch):
    from crate.api import auth

    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("CRATE_ENV", "test")
    auth._store_oauth_verifier("oauth-nonce", "provider-verifier")
    yield "provider-verifier"
    auth._take_oauth_verifier("oauth-nonce")


def pytest_addoption(parser):
    parser.addoption(
        "--benchmark",
        action="store_true",
        default=False,
        help="run tests marked benchmark (timing budgets, skipped by default)",
    )


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "slow: marks tests as slow (deselect with -m 'not slow')"
    )
    config.addinivalue_line(
        "markers", "benchmark: timing budget, runs only with --benchmark"
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--benchmark"):
        return
    skip_benchmark = pytest.mark.skip(reason="timing benchmark: run with --benchmark")
    for item in items:
        if item.get_closest_marker("benchmark") is not None:
            item.add_marker(skip_benchmark)
