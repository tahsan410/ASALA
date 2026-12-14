"""The migration safety gate against a REAL PostgreSQL (marker: pg).

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database. Remote
hosts (for example Neon) are refused on purpose, and so is every target the
guard refuses.

What this file proves that the unit tests cannot, because those never open a
connection:

* a real local disposable database IS accepted by the gate;
* the connected database's identity is really checked against the configured
  name, and a mismatch is refused;
* a migration run against the real database still works, through the gate;
* the gate refuses the production-style targets against a live server too,
  without ever connecting to them.

No test here connects to Neon. The Neon hosts appear only as strings that
the gate refuses BEFORE it opens a connection.
"""
import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db import LOCAL_HOSTS, normalize_database_url
from migrations.guard import (
    MigrationTargetRefused,
    resolve_target,
    verify_connected_database,
)

pytestmark = pytest.mark.pg

# A synthetic host name. The real production host must never appear in the
# repository. These tests never connect to Neon.
PRODUCTION_HOST = "ep-production-fixture0000.c-4.ap-southeast-1.aws.neon.tech"
POOLED_HOST = "ep-production-fixture0000-pooler.c-4.ap-southeast-1.aws.neon.tech"


@pytest.fixture(scope="module")
def engine():
    raw = os.environ.get("ASALA_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("ASALA_TEST_DATABASE_URL is not set")
    url = normalize_database_url(raw)
    if url.host not in LOCAL_HOSTS:
        pytest.fail("Refusing to run PostgreSQL tests against a non-local host. Use a local database.")
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def local_url(engine):
    return engine.url


# ---- a real local disposable database is accepted ------------------------------------------------


def test_a_real_local_database_is_accepted(local_url):
    """The live target the CI workflow and the test suite use."""
    target = resolve_target(
        url=local_url,
        allowed_databases=local_url.database,
        scratch_authorization="",
        production_authorization="",
    )
    assert target.database == local_url.database
    assert target.is_production is False
    assert target.is_scratch is False


def test_the_real_local_database_is_refused_when_it_is_not_allow_listed(local_url):
    with pytest.raises(MigrationTargetRefused) as info:
        resolve_target(
            url=local_url,
            allowed_databases="a_different_database",
            scratch_authorization="",
            production_authorization="",
        )
    assert "not listed" in str(info.value)


# ---- the connected database's identity is really checked -----------------------------------------


def test_the_connected_database_identity_is_confirmed(engine, local_url):
    """The live check passes when the connected database is the configured one."""
    with engine.connect() as connection:
        verify_connected_database(connection, local_url.database)


def test_a_mismatched_identity_is_refused(engine, local_url):
    """A URL that points somewhere else is caught before any DDL."""
    with engine.connect() as connection:
        with pytest.raises(MigrationTargetRefused) as info:
            verify_connected_database(connection, "some_other_database")
    message = str(info.value)
    assert "some_other_database" in message
    assert local_url.database in message


def test_the_identity_check_leaks_no_password(engine, local_url):
    with engine.connect() as connection:
        with pytest.raises(MigrationTargetRefused) as info:
            verify_connected_database(connection, "some_other_database")
    message = str(info.value)
    password = local_url.password
    if password:
        assert password not in message
    assert "://" not in message


# ---- the production-style targets are refused against a live server too ---------------------------


@pytest.mark.parametrize(
    "host",
    [PRODUCTION_HOST, POOLED_HOST],
)
def test_the_production_targets_are_refused_without_connecting(host):
    """The refusal happens before a connection is opened.

    These hosts are never contacted: the gate refuses on the URL alone.
    """
    with pytest.raises(MigrationTargetRefused):
        resolve_target(
            url=make_url(f"postgresql://user:supersecret@{host}:5432/neondb"),
            allowed_databases="neondb",
            scratch_authorization="",
            production_authorization="",
            production_host_setting=PRODUCTION_HOST,
        )


def test_a_production_target_is_refused_even_with_a_scratch_key():
    """A scratch key never opens the declared production host."""
    with pytest.raises(MigrationTargetRefused) as info:
        resolve_target(
            url=make_url(f"postgresql://user:supersecret@{PRODUCTION_HOST}:5432/neondb"),
            allowed_databases="neondb",
            scratch_authorization=f"{PRODUCTION_HOST}=neondb",
            production_authorization="",
            production_host_setting=PRODUCTION_HOST,
        )
    assert "production" in str(info.value).lower()


# ---- a migration run still works through the gate -------------------------------------------------


def test_the_gate_admits_the_database_the_migrations_already_ran_against(local_url):
    """The database in this test run was migrated through the gate.

    If the gate had refused it, the schema would not exist. The tables below
    are the ones migration `0001_initial_schema` creates.
    """
    engine = create_engine(local_url)
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
            ).one()
            assert row[0] > 0
    finally:
        engine.dispose()


def test_a_session_still_works_against_the_accepted_database(engine):
    """The gate does not break ordinary use of the database."""
    with Session(engine) as session:
        assert session.execute(text("SELECT 1")).scalar_one() == 1


def test_a_migration_run_through_the_gate_really_commits_its_ddl(local_url, monkeypatch):
    """A real Alembic run against a real disposable database must commit.

    This is the regression test for a bug that made every guarded migration a
    silent no-op. `verify_connected_database()` reads the live identity, and
    SQLAlchemy 2 opens an implicit transaction for that read. While a
    transaction was already open, Alembic's `context.begin_transaction()`
    became a no-op, so the migration was never committed: Alembic reported
    success, the exit code was 0, and the database was still empty.

    The guard is only worth having if the migration it admits actually
    happens, so this test runs the whole path -- the real `migrations/env.py`
    and the real gate -- against a fresh database, and checks that the tables
    and the version row are really there afterwards.
    """
    from alembic import command
    from alembic.config import Config

    database = "asala_guard_commit_probe"
    url = local_url.set(database=database)

    admin_url = local_url.set(database="postgres")
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
            connection.execute(text(f'CREATE DATABASE "{database}"'))
    finally:
        admin_engine.dispose()

    try:
        # The environment `migrations/env.py` reads. The gate resolves the
        # target from these, so this is the real online path.
        monkeypatch.setenv("ASALA_MIGRATION_DATABASE_URL", url.render_as_string(hide_password=False))
        monkeypatch.setenv("ASALA_MIGRATION_ALLOWED_DATABASE", database)
        monkeypatch.setenv("ASALA_MIGRATION_SCRATCH_AUTHORIZATION", "")
        monkeypatch.setenv("ASALA_MIGRATION_PRODUCTION_AUTHORIZATION", "")
        monkeypatch.setenv("ASALA_MIGRATION_PRODUCTION_HOST", "")

        backend = Path(__file__).resolve().parents[1]
        monkeypatch.chdir(backend)
        command.upgrade(Config(str(backend / "alembic.ini")), "head")

        engine = create_engine(url)
        try:
            with engine.connect() as connection:
                tables = connection.execute(
                    text(
                        "SELECT count(*) FROM information_schema.tables "
                        "WHERE table_schema = 'public'"
                    )
                ).scalar_one()
                assert tables > 0, "the migration did not create any table"

                version = connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
                assert version == "0005_tracking_rate_limit"
        finally:
            engine.dispose()
    finally:
        admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            with admin_engine.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
        finally:
            admin_engine.dispose()
