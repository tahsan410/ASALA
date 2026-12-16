"""R-12: `pg_dump` really authenticates with the `.pgpass` file (marker: pg).

Needs `ASALA_TEST_DATABASE_URL` pointing at a LOCAL, disposable database.
Remote hosts (for example Neon) are refused on purpose - see `app.db`.

**Why this file exists.** Every other pgconn test is offline: it inspects
the URL and the credential file that `connection_arguments` produces. None
of them runs `pg_dump`. That is a real gap, because the defect this suite
guards against is only visible when libpq actually parses the connection
string: SQLAlchemy's password mask made the userinfo `user:***`, and libpq
read that as the user `user` with the password `***`. The URL looked
harmless to every offline assertion - no real secret, no obvious leak - and
the connection still failed, because the mask was treated as a password.

So this file runs the real client against a real local database, with the
password only in the credential file, and asserts that it succeeds.

What this file checks:

* `pg_dump` authenticates and dumps, using **only** `PGPASSFILE`;
* the argument vector carries no password and no password mask;
* the argument vector still names the connection, so the command is real;
* the credential file is removed after a successful dump and after a
  failed one.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from app.backup.pgconn import (
    PASSFILE_ENV_VAR,
    ConnectionPlanError,
    connection_arguments,
)
from app.backup.securetemp import private_directory, remove_quietly
from app.backup.tools import merged_environment
from app.db import LOCAL_HOSTS, normalize_database_url

pytestmark = pytest.mark.pg

#: The mask that the defect put on the command line.
STARS = "*" * 3


@pytest.fixture(scope="module")
def database_url():
    """The raw URL of the local, disposable test database.

    The RAW string is returned, never `str(url)`: SQLAlchemy's `str()` masks
    the password with `***`, and a URL whose password is the mask is exactly
    the defect this file exists to catch.
    """
    raw = os.environ.get("ASALA_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("ASALA_TEST_DATABASE_URL is not set")
    url = normalize_database_url(raw)
    if url.host not in LOCAL_HOSTS:
        pytest.fail(
            "Refusing to run PostgreSQL tests against a non-local host. "
            "Use a local database."
        )
    if not url.password:
        # No password means no credential file, and the credential file is
        # what this file exists to exercise. CI runs PostgreSQL with
        # `POSTGRES_HOST_AUTH_METHOD=trust`, so its URL carries no password
        # and there is nothing to test here. That is a skip, not a failure:
        # the behaviour under test is simply not present in that setup.
        pytest.skip(
            "The test database URL carries no password, so there is no "
            "credential file to exercise."
        )
    return raw.strip()


@pytest.fixture(scope="module")
def parts(database_url):
    """The pieces of the test database URL, taken from the RAW string.

    Because the raw string is parsed here, the password is the real one and
    not SQLAlchemy's mask.
    """
    url = make_url(database_url)
    return {
        "password": url.password,
        "username": url.username,
        "host": url.host,
        "database": url.database,
    }


@pytest.fixture
def workdir():
    """A private working directory, removed afterwards."""
    directory = private_directory("asala-test-pgconn-live-")
    try:
        yield directory
    finally:
        remove_quietly(directory)


@pytest.fixture(scope="module")
def pg_dump():
    """The `pg_dump` program, or a skip when it is not installed."""
    found = shutil.which("pg_dump")
    if not found:
        pytest.skip("pg_dump is not on PATH")
    return found


def _argv(pg_dump_bin, plan, output: Path) -> list[str]:
    """The argument vector the backup pipeline hands to `pg_dump`."""
    return [
        pg_dump_bin,
        "--no-owner",
        "--no-acl",
        "--dbname",
        plan.dbname,
        "--file",
        str(output),
    ]


def _child_environment(plan) -> dict[str, str]:
    """The environment for the client, with every competing source removed.

    libpq looks for a password in more than one place, in this order: the
    `PGPASSWORD` environment variable, then the file named by `PGPASSFILE`,
    then the connection string itself. An ambient `PGPASSWORD` would
    therefore supply the credential **instead of** the credential file, and
    the test would pass without the file ever being consulted - which is
    the opposite of what it is meant to prove.

    So the competing sources are removed here, and only `PGPASSFILE` is
    left. This is also what makes the "without the credential file" test
    meaningful: with no other source, removing the file removes the
    password.
    """
    env = merged_environment(extra=plan.env)
    env.pop("PGPASSWORD", None)
    return env


def _run(pg_dump_bin, plan, output: Path) -> subprocess.CompletedProcess:
    """Run `pg_dump` the way the backup pipeline runs it."""
    return subprocess.run(
        _argv(pg_dump_bin, plan, output),
        capture_output=True,
        text=True,
        check=False,
        env=_child_environment(plan),
        # A timeout, so a client that decides to prompt for a password
        # fails the test instead of hanging the suite.
        timeout=60,
    )


def test_the_connection_fails_without_the_credential_file(
    database_url, workdir, pg_dump
):
    """The credential file is genuinely the source of the credential.

    This is the sharpest of these tests. The child's environment carries no
    `PGPASSWORD` and the URL carries no password, so the credential file is
    the only place a password can come from. Remove it and there is nothing
    left to authenticate with, so the connection must fail.

    It is also the exact regression. With the defect, the URL carried the
    mask `***` as the password, so the client always had *a* password and
    this test would have passed even though the credential file was never
    consulted - the mask was doing the work. The password is absent from
    the URL, so nothing else can supply it.
    """
    output = workdir / "dump.sql"

    with connection_arguments(url=database_url, workdir=workdir) as plan:
        # The credential file is the only source of the password, and it is
        # gone for the length of this command.
        plan.passfile_path.unlink()
        assert not plan.passfile_path.exists()

        # `--no-password` makes libpq fail instead of prompting. Without it
        # the client opens a console prompt for the missing password, and
        # the test would hang rather than fail.
        result = subprocess.run(
            [
                pg_dump,
                "--no-password",
                "--dbname",
                plan.dbname,
                "--file",
                str(output),
            ],
            capture_output=True,
            text=True,
            check=False,
            env=_child_environment(plan),
            timeout=60,
        )

    assert result.returncode != 0, (
        "pg_dump connected without the credential file, so the password "
        "did not come from there"
    )
    assert "no password supplied" in result.stderr.lower()


def test_pg_dump_authenticates_with_the_credential_file(
    database_url, workdir, pg_dump
):
    """The real client connects, using only the password file.

    This is the end-to-end proof that the URL handed to `pg_dump` is one
    libpq can use: with the defect, the client tried to authenticate with
    the mask and the connection failed.
    """
    output = workdir / "dump.sql"

    with connection_arguments(url=database_url, workdir=workdir) as plan:
        result = _run(pg_dump, plan, output)

    assert result.returncode == 0, (
        f"pg_dump failed: {result.stderr}\n"
        f"dbname was: {plan.dbname}"
    )
    assert output.is_file()
    assert output.stat().st_size > 0


def test_the_argument_vector_carries_no_password(
    database_url, workdir, pg_dump, parts
):
    """Nothing in the argv is the password, and nothing is the mask."""
    output = workdir / "dump.sql"

    with connection_arguments(url=database_url, workdir=workdir) as plan:
        argv = _argv(pg_dump, plan, output)
        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            check=False,
            env=_child_environment(plan),
        )

    assert result.returncode == 0, result.stderr
    password = parts["password"]
    assert password
    assert password not in argv
    assert STARS not in argv
    assert password not in " ".join(argv)
    assert STARS not in " ".join(argv)


def test_the_argument_vector_still_names_the_connection(
    database_url, workdir, pg_dump, parts
):
    """The command is real: it names the user, the host and the database.

    A "passwordless" URL that dropped the connection details would also
    contain no password, and would connect to the wrong place.
    """
    with connection_arguments(url=database_url, workdir=workdir) as plan:
        dbname = plan.dbname

    assert parts["username"] in dbname
    assert parts["host"] in dbname
    assert parts["database"] in dbname


def test_the_environment_carries_only_the_credential_file_path(
    database_url, workdir, pg_dump, parts
):
    """The environment names the file, never the secret."""
    with connection_arguments(url=database_url, workdir=workdir) as plan:
        assert list(plan.env.keys()) == [PASSFILE_ENV_VAR]
        assert plan.env[PASSFILE_ENV_VAR] == str(plan.passfile_path)
        assert parts["password"] not in "".join(plan.env.values())

        # The credential file itself holds the password.
        content = plan.passfile_path.read_text(encoding="utf-8")
        assert parts["password"] in content


def test_the_credential_file_is_removed_after_a_successful_dump(
    database_url, workdir, pg_dump
):
    """The secret does not outlive the command."""
    captured = {}

    with connection_arguments(url=database_url, workdir=workdir) as plan:
        captured["path"] = plan.passfile_path
        result = _run(pg_dump, plan, workdir / "dump.sql")

    assert result.returncode == 0, result.stderr
    assert not captured["path"].exists()


def test_the_credential_file_is_removed_after_a_failed_dump(
    database_url, workdir, pg_dump, parts
):
    """A failed command still leaves no credential behind.

    The failure here is the tool's: the database name is wrong, so the
    connection is refused by the server. The credential must be gone all
    the same.
    """
    captured = {}
    wrong_url = database_url.replace(
        parts["database"], parts["database"] + "_does_not_exist"
    )

    with connection_arguments(url=wrong_url, workdir=workdir) as plan:
        captured["path"] = plan.passfile_path
        result = _run(pg_dump, plan, workdir / "dump.sql")

    assert result.returncode != 0, "the dump should have failed"
    assert not captured["path"].exists()


def test_no_credential_file_survives_the_work_directory(
    database_url, workdir, pg_dump
):
    """Nothing secret is left in the directory the command ran in."""
    with connection_arguments(url=database_url, workdir=workdir) as plan:
        result = _run(pg_dump, plan, workdir / "dump.sql")

    assert result.returncode == 0, result.stderr
    leftovers = [p for p in workdir.iterdir() if p.name.endswith(".pgpass")]
    assert leftovers == [], f"a credential file survived: {leftovers}"


def test_a_url_with_a_refused_form_never_reaches_the_client(
    database_url, workdir, pg_dump
):
    """An ambiguous URL is refused before any command is run."""
    url = "postgresql://asala_user:@127.0.0.1:5432/asala_backup"

    with pytest.raises(ConnectionPlanError):
        with connection_arguments(url=url, workdir=workdir):
            pass

    leftovers = [p for p in workdir.iterdir() if p.name.endswith(".pgpass")]
    assert leftovers == [], f"a credential file survived: {leftovers}"
