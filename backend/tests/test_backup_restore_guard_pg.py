"""The restore target is gated exactly like a backup source.

**C1.** A restore *writes* to its target, so restoring into the wrong
database destroys the wrong database. These tests prove that:

* an unsafe restore target - remote, Neon-shaped, pooled, unlisted, or with
  missing configuration - is refused **before** any connection is opened and
  **before** `pg_restore` is ever run;
* the refusal message never carries a URL, a username or a password;
* an allow-listed, LOCAL, disposable target still restores successfully;
* the connected database's identity is checked, not just the URL string.

No test here connects to a remote database. The remote hosts appear only as
strings that the gate refuses BEFORE it opens a connection.

Marker: pg. Needs `ASALA_TEST_DATABASE_URL` pointing at a LOCAL, disposable
database.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.backup.crypto import encrypt_file
from app.backup.guard import BackupTargetRefused
from app.backup.pipeline import (
    BackupError,
    RestoreTargetError,
    create_backup,
    restore_backup,
    target_is_empty,
)
from app.backup.tools import ExecutableMissing, resolve_tools

pytestmark = pytest.mark.pg

# The local host allow-list used by the tests.
LOCAL_HOSTS = "localhost,127.0.0.1,::1"

# A synthetic host name. The real production host must never appear in the
# repository, and these tests never connect to it.
NEON_HOST = "ep-production-fixture0000.c-4.ap-southeast-1.aws.neon.tech"
POOLED_HOST = "ep-production-fixture0000-pooler.c-4.ap-southeast-1.aws.neon.tech"
RENDER_HOST = "asala-api.onrender.com"

# A password that must never appear in a refusal message.
SECRET = "[REDACTED]"


def _find_age() -> str:
    """The age executable, or skip.

    On Windows the WinGet install is per user and may not be on the PATH of
    the test process, so the known location is tried too.

    When `ASALA_BACKUP_REQUIRE_AGE=1` is set a missing `age` is a FAILURE
    rather than a skip, so that a broken install in CI cannot quietly
    reduce this file to nothing.
    """
    from conftest import age_or_skip

    return age_or_skip()


@pytest.fixture(scope="session")
def age_executable() -> str:
    return _find_age()


@pytest.fixture(scope="session")
def tools(age_executable):
    """The three external programs."""
    try:
        return resolve_tools(age_bin=age_executable)
    except ExecutableMissing as exc:
        if os.environ.get("ASALA_BACKUP_REQUIRE_AGE", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }:
            pytest.fail(f"age is required by this test run but was not usable: {exc}")
        pytest.skip(str(exc))


@pytest.fixture(scope="session")
def test_url() -> str:
    """The disposable local database these tests read and restore into."""
    raw = os.environ.get("ASALA_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("ASALA_TEST_DATABASE_URL is not set")
    parsed = make_url(raw)
    if parsed.host not in ("localhost", "127.0.0.1", "::1"):
        pytest.fail("Refusing to run the backup tests against a non-local host.")
    return raw


@pytest.fixture(scope="session")
def database_name(test_url) -> str:
    return make_url(test_url).database


@pytest.fixture(scope="session")
def age_keypair(tmp_path_factory, age_executable):
    """A DISPOSABLE age keypair, generated inside a temporary directory.

    The private key is never printed and never leaves this directory. It is
    deleted with the directory when the session ends.
    """
    directory = tmp_path_factory.mktemp("asala-age-keys")
    key_file = directory / "identity.txt"

    from conftest import age_recipient_or_skip

    recipient = age_recipient_or_skip(age_executable, key_file)

    return {"key_file": key_file, "recipient": recipient, "directory": directory}


@pytest.fixture(scope="session")
def seeded_source(test_url, database_name):
    """Make sure the source database holds some rows to back up."""
    engine = create_engine(make_url(test_url))
    try:
        with engine.connect() as connection:
            connection.execute(text("CREATE TABLE IF NOT EXISTS backup_probe (id int)"))
            connection.execute(text("DELETE FROM backup_probe"))
            connection.execute(text("INSERT INTO backup_probe (id) VALUES (1), (2), (3)"))
            connection.commit()
    finally:
        engine.dispose()
    return test_url


def _drop_and_create(admin_url: str, name: str) -> None:
    """Drop and recreate a disposable database."""
    engine = create_engine(make_url(admin_url), isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
            connection.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        engine.dispose()


def _drop(admin_url: str, name: str) -> None:
    """Drop a disposable database."""
    engine = create_engine(make_url(admin_url), isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
    finally:
        engine.dispose()


@pytest.fixture
def artifact(seeded_source, database_name, age_keypair, tools, tmp_path):
    """One real, encrypted artifact to restore."""
    return create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )


@pytest.fixture
def no_restore_command(monkeypatch):
    """Make any `pg_restore` *restore* invocation a loud failure.

    This proves that a refused target is refused BEFORE the restore command
    is ever run, and not merely that the command failed.

    Only a real restore is caught. `pg_restore --version` is a harmless
    query that the tool makes to check version compatibility, so it is
    allowed through.
    """
    from app.backup import pipeline as pipeline_module

    calls: list[list[str]] = []
    real_run = pipeline_module.subprocess.run

    def spy(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and cmd and "pg_restore" in str(cmd[0]):
            arguments = [str(part) for part in cmd[1:]]
            if "--version" not in arguments:
                calls.append(list(cmd))
                raise AssertionError(
                    "pg_restore was run even though the target should have been refused."
                )
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(pipeline_module.subprocess, "run", spy)
    return calls


# ---- an unsafe target is refused --------------------------------------------------------------


def test_a_remote_target_is_refused_before_any_connection(
    artifact, age_keypair, tools, no_restore_command
):
    """A Neon-shaped target must never be reached.

    The target is refused by the gate, which runs before a connection is
    opened, so no server is contacted at all.
    """
    with pytest.raises(RestoreTargetError) as info:
        restore_backup(
            artifact_path=artifact.artifact_path,
            checksum_path=artifact.checksum_path,
            manifest_path=artifact.manifest_path,
            target_url=f"postgresql://backupuser:{SECRET}@{NEON_HOST}:5432/prod",
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases="prod",
            allowed_hosts=LOCAL_HOSTS,
        )
    assert "remote database host" in str(info.value)
    assert no_restore_command == []


def test_a_render_target_is_refused_before_any_connection(
    artifact, age_keypair, tools, no_restore_command
):
    with pytest.raises(RestoreTargetError) as info:
        restore_backup(
            artifact_path=artifact.artifact_path,
            checksum_path=artifact.checksum_path,
            manifest_path=artifact.manifest_path,
            target_url=f"postgresql://backupuser:{SECRET}@{RENDER_HOST}:5432/prod",
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases="prod",
            allowed_hosts=LOCAL_HOSTS,
        )
    assert "remote database host" in str(info.value)
    assert no_restore_command == []


def test_a_pooled_target_is_refused_before_any_connection(
    artifact, age_keypair, tools, no_restore_command
):
    with pytest.raises(RestoreTargetError) as info:
        restore_backup(
            artifact_path=artifact.artifact_path,
            checksum_path=artifact.checksum_path,
            manifest_path=artifact.manifest_path,
            target_url=f"postgresql://backupuser:{SECRET}@{POOLED_HOST}:5432/prod",
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases="prod",
            allowed_hosts=LOCAL_HOSTS,
        )
    assert "pooled" in str(info.value)
    assert no_restore_command == []


def test_a_remote_target_that_is_allow_listed_is_still_refused(
    artifact, age_keypair, tools, no_restore_command
):
    """The forbidden-host rule wins over the allow-list.

    A mistyped allow-list must not be able to open a remote database for a
    restore.
    """
    with pytest.raises(RestoreTargetError) as info:
        restore_backup(
            artifact_path=artifact.artifact_path,
            checksum_path=artifact.checksum_path,
            manifest_path=artifact.manifest_path,
            target_url=f"postgresql://backupuser:{SECRET}@{NEON_HOST}:5432/prod",
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases="prod",
            allowed_hosts=f"{LOCAL_HOSTS},{NEON_HOST}",
        )
    assert "remote database host" in str(info.value)
    assert no_restore_command == []


def test_a_target_database_that_is_not_allow_listed_is_refused(
    artifact, age_keypair, tools, no_restore_command
):
    with pytest.raises(RestoreTargetError) as info:
        restore_backup(
            artifact_path=artifact.artifact_path,
            checksum_path=artifact.checksum_path,
            manifest_path=artifact.manifest_path,
            target_url=f"postgresql://backupuser:{SECRET}@127.0.0.1:5432/some_other_database",
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases="the_only_allowed_one",
            allowed_hosts=LOCAL_HOSTS,
        )
    assert "not listed" in str(info.value)
    assert no_restore_command == []


def test_a_target_host_that_is_not_allow_listed_is_refused(
    artifact, age_keypair, tools, no_restore_command
):
    with pytest.raises(RestoreTargetError) as info:
        restore_backup(
            artifact_path=artifact.artifact_path,
            checksum_path=artifact.checksum_path,
            manifest_path=artifact.manifest_path,
            target_url=f"postgresql://backupuser:{SECRET}@127.0.0.1:5432/some_db",
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases="some_db",
            allowed_hosts="localhost",
        )
    assert "not listed in ASALA_BACKUP_ALLOWED_HOSTS" in str(info.value)
    assert no_restore_command == []


def test_a_missing_database_allow_list_refuses_every_target(
    artifact, age_keypair, tools, no_restore_command
):
    """Fail closed: with no configuration, no target is writable."""
    with pytest.raises(RestoreTargetError) as info:
        restore_backup(
            artifact_path=artifact.artifact_path,
            checksum_path=artifact.checksum_path,
            manifest_path=artifact.manifest_path,
            target_url=f"postgresql://backupuser:{SECRET}@127.0.0.1:5432/some_db",
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases="",
            allowed_hosts=LOCAL_HOSTS,
        )
    assert "is not set" in str(info.value)
    assert no_restore_command == []


def test_a_missing_host_allow_list_refuses_every_target(
    artifact, age_keypair, tools, no_restore_command
):
    with pytest.raises(RestoreTargetError) as info:
        restore_backup(
            artifact_path=artifact.artifact_path,
            checksum_path=artifact.checksum_path,
            manifest_path=artifact.manifest_path,
            target_url=f"postgresql://backupuser:{SECRET}@127.0.0.1:5432/some_db",
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases="some_db",
            allowed_hosts="",
        )
    assert "is not set" in str(info.value)
    assert no_restore_command == []


def test_a_target_without_a_database_name_is_refused(
    artifact, age_keypair, tools, no_restore_command
):
    with pytest.raises(RestoreTargetError) as info:
        restore_backup(
            artifact_path=artifact.artifact_path,
            checksum_path=artifact.checksum_path,
            manifest_path=artifact.manifest_path,
            target_url=f"postgresql://backupuser:{SECRET}@127.0.0.1:5432/",
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases="some_db",
            allowed_hosts=LOCAL_HOSTS,
        )
    assert "no database name" in str(info.value)
    assert no_restore_command == []


def test_a_malformed_target_url_is_refused(
    artifact, age_keypair, tools, no_restore_command
):
    with pytest.raises(RestoreTargetError) as info:
        restore_backup(
            artifact_path=artifact.artifact_path,
            checksum_path=artifact.checksum_path,
            manifest_path=artifact.manifest_path,
            target_url="not-a-url-at-all",
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases="some_db",
            allowed_hosts=LOCAL_HOSTS,
        )
    assert "could not be parsed" in str(info.value)
    assert no_restore_command == []


# ---- the refusal never leaks -------------------------------------------------------------------


def test_no_restore_refusal_leaks_the_url_or_the_password(
    artifact, age_keypair, tools, no_restore_command
):
    """Every refusal path must not leak the connection string."""
    cases = [
        (f"postgresql://backupuser:{SECRET}@{NEON_HOST}:5432/prod", "prod", LOCAL_HOSTS),
        (f"postgresql://backupuser:{SECRET}@{POOLED_HOST}:5432/prod", "prod", LOCAL_HOSTS),
        (f"postgresql://backupuser:{SECRET}@127.0.0.1:5432/other_db", "allowed", LOCAL_HOSTS),
        (f"postgresql://backupuser:{SECRET}@127.0.0.1:5432/other_db", "allowed", ""),
        (f"postgresql://backupuser:{SECRET}@127.0.0.1:5432/other_db", "", LOCAL_HOSTS),
    ]
    for target_url, databases, hosts in cases:
        with pytest.raises(RestoreTargetError) as info:
            restore_backup(
                artifact_path=artifact.artifact_path,
                checksum_path=artifact.checksum_path,
                manifest_path=artifact.manifest_path,
                target_url=target_url,
                identity_path=age_keypair["key_file"],
                tools=tools,
                allowed_databases=databases,
                allowed_hosts=hosts,
            )
        message = str(info.value)
        assert SECRET not in message, f"The password leaked in: {message}"
        assert "postgresql://" not in message, f"The URL leaked in: {message}"
        assert "backupuser" not in message, f"The username leaked in: {message}"


# ---- the allowed local target still works --------------------------------------------------------


def test_an_allow_listed_local_target_restores_successfully(
    artifact, age_keypair, tools, test_url, database_name
):
    """The existing disposable local workflow still works.

    The target is a fresh, empty, LOCAL, disposable database that is on the
    allow-list, and the restore succeeds.
    """
    target_name = f"{database_name}_guard_ok_{os.getpid()}"
    _drop_and_create(test_url, target_name)
    target_url = test_url.rsplit("/", 1)[0] + "/" + target_name

    try:
        counts = restore_backup(
            artifact_path=artifact.artifact_path,
            checksum_path=artifact.checksum_path,
            manifest_path=artifact.manifest_path,
            target_url=target_url,
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases=target_name,
            allowed_hosts=LOCAL_HOSTS,
        )
        assert counts.get("backup_probe") == 3

        # The restore really landed in the target database.
        target_engine = create_engine(make_url(target_url))
        try:
            with target_engine.connect() as connection:
                live = int(
                    connection.execute(text("SELECT count(*) FROM backup_probe")).scalar() or 0
                )
            assert live == 3
        finally:
            target_engine.dispose()
    finally:
        _drop(test_url, target_name)


def test_a_target_that_is_allow_listed_but_not_empty_is_still_refused(
    artifact, age_keypair, tools, test_url, database_name
):
    """The emptiness rule still applies to an allow-listed target."""
    target_name = f"{database_name}_guard_full_{os.getpid()}"
    _drop_and_create(test_url, target_name)
    target_url = test_url.rsplit("/", 1)[0] + "/" + target_name

    try:
        target_engine = create_engine(make_url(target_url))
        try:
            with target_engine.connect() as connection:
                connection.execute(text("CREATE TABLE already_here (id int)"))
                connection.commit()
            assert target_is_empty(target_engine) is False
        finally:
            target_engine.dispose()

        with pytest.raises(RestoreTargetError) as info:
            restore_backup(
                artifact_path=artifact.artifact_path,
                checksum_path=artifact.checksum_path,
                manifest_path=artifact.manifest_path,
                target_url=target_url,
                identity_path=age_keypair["key_file"],
                tools=tools,
                allowed_databases=target_name,
                allowed_hosts=LOCAL_HOSTS,
            )
        assert "already holds tables" in str(info.value)
    finally:
        _drop(test_url, target_name)


# ---- the connected identity is checked, not just the URL -----------------------------------------


def test_the_connected_database_identity_is_checked(
    artifact, age_keypair, tools, test_url, database_name, monkeypatch
):
    """A URL that points at one database but connects to another is refused.

    The gate checks the live `current_database()`, so a URL that silently
    resolves to a different database cannot be written to.
    """
    from app.backup import pipeline as pipeline_module

    target_name = f"{database_name}_identity_{os.getpid()}"
    _drop_and_create(test_url, target_name)
    target_url = test_url.rsplit("/", 1)[0] + "/" + target_name

    try:
        # Pretend the server reports a different database than the URL names.
        def wrong_identity(connection, expected_database: str) -> None:
            raise BackupTargetRefused(
                "Refused: the connected database is not the expected one."
            )

        monkeypatch.setattr(pipeline_module, "verify_connected_database", wrong_identity)

        with pytest.raises(RestoreTargetError) as info:
            restore_backup(
                artifact_path=artifact.artifact_path,
                checksum_path=artifact.checksum_path,
                manifest_path=artifact.manifest_path,
                target_url=target_url,
                identity_path=age_keypair["key_file"],
                tools=tools,
                allowed_databases=target_name,
                allowed_hosts=LOCAL_HOSTS,
            )
        assert "connected database" in str(info.value)
    finally:
        _drop(test_url, target_name)


def test_the_identity_check_runs_before_the_restore_command(
    artifact, age_keypair, tools, test_url, database_name, monkeypatch, no_restore_command
):
    """A wrong connected identity is caught before `pg_restore` runs."""
    from app.backup import pipeline as pipeline_module

    target_name = f"{database_name}_identity2_{os.getpid()}"
    _drop_and_create(test_url, target_name)
    target_url = test_url.rsplit("/", 1)[0] + "/" + target_name

    def wrong_identity(connection, expected_database: str) -> None:
        raise BackupTargetRefused(
            "Refused: the connected database is not the expected one."
        )

    monkeypatch.setattr(pipeline_module, "verify_connected_database", wrong_identity)

    try:
        with pytest.raises(RestoreTargetError):
            restore_backup(
                artifact_path=artifact.artifact_path,
                checksum_path=artifact.checksum_path,
                manifest_path=artifact.manifest_path,
                target_url=target_url,
                identity_path=age_keypair["key_file"],
                tools=tools,
                allowed_databases=target_name,
                allowed_hosts=LOCAL_HOSTS,
            )
        assert no_restore_command == []
    finally:
        _drop(test_url, target_name)


# ---- the CLI wires the allow-lists through --------------------------------------------------------


def test_the_cli_restore_falls_back_to_the_backup_allow_lists(configured, monkeypatch, tmp_path):
    """With no restore-specific lists, the backup lists are used."""
    from app.backup.cli import _restore_allow_lists

    settings = configured
    monkeypatch.setattr(settings, "backup_restore_allowed_database", "", raising=False)
    monkeypatch.setattr(settings, "backup_restore_allowed_hosts", "", raising=False)
    monkeypatch.setattr(settings, "backup_allowed_database", "db_a", raising=False)
    monkeypatch.setattr(settings, "backup_allowed_hosts", "127.0.0.1", raising=False)

    assert _restore_allow_lists(settings) == ("db_a", "127.0.0.1")


def test_the_cli_restore_prefers_the_restore_allow_lists(configured, monkeypatch):
    """A restore-specific list wins over the backup list."""
    from app.backup.cli import _restore_allow_lists

    settings = configured
    monkeypatch.setattr(settings, "backup_restore_allowed_database", "db_b", raising=False)
    monkeypatch.setattr(settings, "backup_restore_allowed_hosts", "localhost", raising=False)
    monkeypatch.setattr(settings, "backup_allowed_database", "db_a", raising=False)
    monkeypatch.setattr(settings, "backup_allowed_hosts", "127.0.0.1", raising=False)

    assert _restore_allow_lists(settings) == ("db_b", "localhost")


def test_the_cli_restore_never_falls_back_to_the_application_url(configured, monkeypatch):
    """The application URL is never used as a restore target."""
    from app.backup.cli import _restore_allow_lists

    settings = configured
    monkeypatch.setattr(settings, "backup_restore_allowed_database", "", raising=False)
    monkeypatch.setattr(settings, "backup_restore_allowed_hosts", "", raising=False)
    monkeypatch.setattr(settings, "backup_allowed_database", "", raising=False)
    monkeypatch.setattr(settings, "backup_allowed_hosts", "", raising=False)

    databases, hosts = _restore_allow_lists(settings)
    assert databases == ""
    assert hosts == ""


# ---- the CLI refuses an unsafe target ------------------------------------------------------------


def test_the_cli_restore_refuses_a_remote_target_with_the_target_exit_code(
    configured, monkeypatch, tmp_path
):
    """A remote target is refused by the CLI as a bad target (exit 3).

    The artifact is deliberately bogus: the guard refuses the target before
    the artifact is even looked at, so this proves the target gate, not the
    artifact check.
    """
    from app.backup.cli import EXIT_BAD_TARGET, main

    identity = tmp_path / "identity.txt"
    identity.write_text(
        "AGE-SECRET-KEY-1TESTONLYNOTAREALKEY0000000000000000000000000000\n",
        encoding="utf-8",
    )
    artifact = tmp_path / "asala-20260101T000000Z.age"
    artifact.write_bytes(b"not a real artifact")

    monkeypatch.setattr(configured, "backup_allowed_database", "prod", raising=False)
    monkeypatch.setattr(configured, "backup_restore_allowed_database", "prod", raising=False)
    monkeypatch.setattr(configured, "backup_restore_allowed_hosts", LOCAL_HOSTS, raising=False)

    code = main(
        [
            "restore",
            "--artifact",
            str(artifact),
            "--target-url",
            "postgresql://backupuser:secret@ep-production-fixture0000.c-4.ap-southeast-1.aws.neon.tech:5432/prod",
            "--identity",
            str(identity),
        ]
    )
    assert code == EXIT_BAD_TARGET


def test_the_cli_restore_refuses_an_unlisted_local_target(
    configured, monkeypatch, tmp_path
):
    """A local target that is not on the allow-list is refused."""
    from app.backup.cli import EXIT_BAD_TARGET, main

    identity = tmp_path / "identity.txt"
    identity.write_text(
        "AGE-SECRET-KEY-1TESTONLYNOTAREALKEY0000000000000000000000000000\n",
        encoding="utf-8",
    )
    artifact = tmp_path / "asala-20260101T000000Z.age"
    artifact.write_bytes(b"not a real artifact")

    monkeypatch.setattr(configured, "backup_allowed_database", "some_other_db", raising=False)
    monkeypatch.setattr(configured, "backup_restore_allowed_database", "some_other_db", raising=False)
    monkeypatch.setattr(configured, "backup_restore_allowed_hosts", LOCAL_HOSTS, raising=False)

    code = main(
        [
            "restore",
            "--artifact",
            str(artifact),
            "--target-url",
            "postgresql://backupuser:secret@127.0.0.1:5432/not_allowed_db",
            "--identity",
            str(identity),
        ]
    )
    assert code == EXIT_BAD_TARGET


def test_the_cli_restore_prints_no_secret_for_a_refused_target(
    configured, monkeypatch, tmp_path, capsys
):
    """A refused target must not print the connection string."""
    from app.backup.cli import main

    identity = tmp_path / "identity.txt"
    identity.write_text(
        "AGE-SECRET-KEY-1TESTONLYNOTAREALKEY0000000000000000000000000000\n",
        encoding="utf-8",
    )
    artifact = tmp_path / "asala-20260101T000000Z.age"
    artifact.write_bytes(b"not a real artifact")

    monkeypatch.setattr(configured, "backup_allowed_database", "prod", raising=False)
    monkeypatch.setattr(configured, "backup_restore_allowed_database", "prod", raising=False)
    monkeypatch.setattr(configured, "backup_restore_allowed_hosts", LOCAL_HOSTS, raising=False)

    main(
        [
            "restore",
            "--artifact",
            str(artifact),
            "--target-url",
            "postgresql://backupuser:secret@ep-production-fixture0000.c-4.ap-southeast-1.aws.neon.tech:5432/prod",
            "--identity",
            str(identity),
        ]
    )

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "secret" not in combined
    assert "postgresql://" not in combined
    assert "backupuser" not in combined


@pytest.fixture
def configured(monkeypatch, age_executable):
    """Point the settings at the disposable local database and the age CLI."""
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "backup_age_bin", age_executable, raising=False)
    monkeypatch.setattr(settings, "backup_allowed_hosts", LOCAL_HOSTS, raising=False)
    monkeypatch.setattr(settings, "backup_pg_dump_bin", "", raising=False)
    monkeypatch.setattr(settings, "backup_pg_restore_bin", "", raising=False)
    monkeypatch.setattr(settings, "backup_restore_allowed_database", "", raising=False)
    monkeypatch.setattr(settings, "backup_restore_allowed_hosts", "", raising=False)
    return settings
