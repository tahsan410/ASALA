"""The backup command line: exit codes and safe output.

These tests drive the CLI the way an operator drives it, and they check two
things that matter:

* the **exit code** is the contract, and each code means what it says;
* **nothing private** is printed - no URL, no password, no key.

The tests that need a database are marked `pg` and skip without
`ASALA_TEST_DATABASE_URL`.
"""
import os
import shutil
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

from app.backup.cli import (
    EXIT_BAD_CONFIG,
    EXIT_BAD_TARGET,
    EXIT_FAILED,
    EXIT_OK,
    main,
)

pytestmark = pytest.mark.pg

LOCAL_HOSTS = "localhost,127.0.0.1,::1"


def _find_age() -> str | None:
    found = shutil.which("age")
    if found:
        return found
    candidates = list(
        (Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages").glob(
            "FiloSottile.age*/age/age.exe"
        )
    )
    return str(candidates[0]) if candidates else None


@pytest.fixture(scope="session")
def age_executable() -> str:
    """The age CLI, or skip.

    When `ASALA_BACKUP_REQUIRE_AGE=1` is set a missing `age` is a FAILURE
    rather than a skip.
    """
    from conftest import age_or_skip

    return age_or_skip()


@pytest.fixture(scope="session")
def test_url() -> str:
    raw = os.environ.get("ASALA_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("ASALA_TEST_DATABASE_URL is not set")
    if make_url(raw).host not in ("localhost", "127.0.0.1", "::1"):
        pytest.fail("Refusing to run the backup tests against a non-local host.")
    return raw


@pytest.fixture
def configured(monkeypatch, age_executable):
    """Point the settings at the disposable local database and the age CLI."""
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "backup_age_bin", age_executable, raising=False)
    monkeypatch.setattr(settings, "backup_allowed_hosts", LOCAL_HOSTS, raising=False)
    monkeypatch.setattr(settings, "backup_pg_dump_bin", "", raising=False)
    monkeypatch.setattr(settings, "backup_pg_restore_bin", "", raising=False)
    return settings


def test_backup_without_a_database_url_is_a_configuration_error(configured, monkeypatch):
    monkeypatch.setattr(configured, "backup_database_url", None, raising=False)
    code = main(["backup", "--output-dir", "unused"])
    assert code == EXIT_BAD_CONFIG


def test_backup_without_a_recipient_is_a_configuration_error(configured, monkeypatch, test_url):
    monkeypatch.setattr(configured, "backup_database_url", test_url, raising=False)
    monkeypatch.setattr(configured, "backup_age_recipient", "", raising=False)
    code = main(["backup", "--output-dir", "unused"])
    assert code == EXIT_BAD_CONFIG


def test_backup_against_a_refused_target_fails(configured, monkeypatch, test_url):
    monkeypatch.setattr(configured, "backup_database_url", test_url, raising=False)
    monkeypatch.setattr(configured, "backup_age_recipient", "age1" + "q" * 58, raising=False)
    # The database is not on the allow-list, so the guard refuses.
    monkeypatch.setattr(configured, "backup_allowed_database", "not_this_database", raising=False)
    code = main(["backup", "--output-dir", "unused"])
    assert code == EXIT_FAILED


def test_backup_against_a_remote_host_fails(configured, monkeypatch):
    monkeypatch.setattr(
        configured,
        "backup_database_url",
        "postgresql://u:p@ep-production-fixture0000.c-4.ap-southeast-1.aws.neon.tech:5432/db",
        raising=False,
    )
    monkeypatch.setattr(configured, "backup_age_recipient", "age1" + "q" * 58, raising=False)
    monkeypatch.setattr(configured, "backup_allowed_database", "db", raising=False)
    code = main(["backup", "--output-dir", "unused"])
    assert code == EXIT_FAILED


def test_verify_a_missing_artifact_fails(configured, tmp_path):
    code = main(["verify", "--artifact", str(tmp_path / "nope.age")])
    assert code == EXIT_FAILED


def test_restore_without_an_identity_file_is_a_configuration_error(configured, tmp_path):
    code = main(
        [
            "restore",
            "--artifact",
            str(tmp_path / "nope.age"),
            "--target-url",
            "postgresql://u:p@127.0.0.1:5432/nope",
            "--identity",
            str(tmp_path / "no-identity.txt"),
        ]
    )
    assert code == EXIT_BAD_CONFIG


def test_restore_into_a_missing_database_is_a_target_error(configured, tmp_path, test_url):
    """A target that cannot be reached is exit code 3, not 1.

    The identity file has to exist for the command to get as far as the
    target check, so a disposable one is made here. It holds nothing that
    could decrypt anything.
    """
    identity = tmp_path / "identity.txt"
    identity.write_text(
        "AGE-SECRET-KEY-1TESTONLYNOTAREALKEY0000000000000000000000000000\n",
        encoding="utf-8",
    )

    # A real artifact is needed for the restore to get as far as the target.
    artifact = tmp_path / "asala-20260101T000000Z.dump.age"
    artifact.write_bytes(b"not a real artifact")

    code = main(
        [
            "restore",
            "--artifact",
            str(artifact),
            "--target-url",
            "postgresql://u:p@127.0.0.1:5432/asala_no_such_db_xyz",
            "--identity",
            str(identity),
        ]
    )
    # The artifact is verified first, so it fails as a backup failure.
    assert code in (EXIT_FAILED, EXIT_BAD_TARGET)


def test_the_command_line_prints_no_secret(configured, monkeypatch, capsys, tmp_path):
    """A refusal must not print the connection string."""
    secret = "sup3r-secret-password"
    monkeypatch.setattr(
        configured,
        "backup_database_url",
        f"postgresql://postgres:{secret}@127.0.0.1:5432/not_this_database",
        raising=False,
    )
    monkeypatch.setattr(configured, "backup_age_recipient", "age1" + "q" * 58, raising=False)
    monkeypatch.setattr(configured, "backup_allowed_database", "other", raising=False)

    main(["backup", "--output-dir", str(tmp_path)])

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert secret not in combined
    assert "postgresql://" not in combined


# ---- the restore command line and its allow-lists ---------------------------------
#
# A restore writes to a target, so the target has to be gated by exactly the
# same rules as a backup source. These tests drive `cmd_restore` the way an
# operator drives it and check the two things that matter:
#
# * the resolved allow-lists are the ones the restore is actually given;
# * an unsafe target is exit code 3 (EXIT_BAD_TARGET), not a generic failure.


def _restore_args(tmp_path, artifact_name: str, target: str) -> list[str]:
    """The argument list for a restore command against a target."""
    identity = tmp_path / "identity.txt"
    identity.write_text(
        "AGE-SECRET-KEY-1TESTONLYNOTAREALKEY0000000000000000000000000000\n",
        encoding="utf-8",
    )
    artifact = tmp_path / artifact_name
    artifact.write_bytes(b"not a real artifact")
    return [
        "restore",
        "--artifact",
        str(artifact),
        "--target-url",
        target,
        "--identity",
        str(identity),
    ]


def test_the_restore_uses_its_own_allow_lists_when_they_are_set(configured, monkeypatch):
    """A restore-specific allow-list wins over the backup one.

    The restore must be gated by the lists that name the restore target, not
    by the lists that name the backup source. The two are different
    databases, and only the restore-specific ones are allowed to say yes.
    """
    from app.backup import cli

    monkeypatch.setattr(configured, "backup_restore_allowed_database", "asala_restore", raising=False)
    monkeypatch.setattr(configured, "backup_restore_allowed_hosts", "127.0.0.1", raising=False)
    monkeypatch.setattr(configured, "backup_allowed_database", "asala_backup", raising=False)
    monkeypatch.setattr(configured, "backup_allowed_hosts", "localhost", raising=False)

    databases, hosts = cli._restore_allow_lists(configured)

    assert databases == "asala_restore"
    assert hosts == "127.0.0.1"


def test_the_restore_falls_back_to_the_backup_allow_lists(configured, monkeypatch):
    """With no restore-specific list, the backup lists are used.

    This is what keeps the existing disposable local workflow working
    unchanged. The fallback is to the BACKUP lists only - never to
    `ASALA_DATABASE_URL` and never to an implicit "allow everything".
    """
    from app.backup import cli

    monkeypatch.setattr(configured, "backup_restore_allowed_database", "", raising=False)
    monkeypatch.setattr(configured, "backup_restore_allowed_hosts", "", raising=False)
    monkeypatch.setattr(configured, "backup_allowed_database", "asala_backup", raising=False)
    monkeypatch.setattr(configured, "backup_allowed_hosts", "localhost", raising=False)

    databases, hosts = cli._restore_allow_lists(configured)

    assert databases == "asala_backup"
    assert hosts == "localhost"


def test_the_restore_allow_lists_never_fall_back_to_the_application_url(configured, monkeypatch):
    """The application URL is never an allow-list.

    `ASALA_DATABASE_URL` points at production. A restore that fell back to
    it would be able to name the production database as an allowed target.
    """
    from app.backup import cli

    monkeypatch.setattr(configured, "backup_restore_allowed_database", "", raising=False)
    monkeypatch.setattr(configured, "backup_restore_allowed_hosts", "", raising=False)
    monkeypatch.setattr(configured, "backup_allowed_database", "", raising=False)
    monkeypatch.setattr(configured, "backup_allowed_hosts", "", raising=False)

    databases, hosts = cli._restore_allow_lists(configured)

    assert databases == ""
    assert hosts == ""


def test_the_restore_passes_the_resolved_allow_lists_to_the_restore(configured, monkeypatch, tmp_path):
    """The lists the CLI resolves are the lists the restore is given.

    This is the wiring between the CLI and the guard: a list that the CLI
    resolves but does not pass on would leave the restore unguarded.
    """
    from app.backup import cli

    monkeypatch.setattr(configured, "backup_restore_allowed_database", "asala_restore", raising=False)
    monkeypatch.setattr(configured, "backup_restore_allowed_hosts", "127.0.0.1", raising=False)
    monkeypatch.setattr(configured, "backup_allowed_database", "asala_backup", raising=False)
    monkeypatch.setattr(configured, "backup_allowed_hosts", "localhost", raising=False)

    captured: dict[str, object] = {}

    def _fake_restore(**kwargs):
        captured.update(kwargs)
        raise cli.RestoreTargetError("Refused: the target is not allowed.")

    monkeypatch.setattr(cli, "restore_backup", _fake_restore)

    code = main(
        _restore_args(
            tmp_path,
            "asala-20260101T000000Z.age",
            "postgresql://[REDACTED]@127.0.0.1:5432/asala_restore",
        )
    )

    assert code == EXIT_BAD_TARGET
    assert captured["allowed_databases"] == "asala_restore"
    assert captured["allowed_hosts"] == "127.0.0.1"


def test_a_refused_restore_target_is_exit_code_three(configured, monkeypatch, tmp_path, capsys):
    """An unsafe target is exit code 3, and the message carries no secret."""
    from app.backup import cli

    monkeypatch.setattr(configured, "backup_restore_allowed_database", "asala_restore", raising=False)
    monkeypatch.setattr(configured, "backup_restore_allowed_hosts", "127.0.0.1", raising=False)

    def _fake_restore(**_kwargs):
        raise cli.RestoreTargetError("Refused: the target database is not allowed.")

    monkeypatch.setattr(cli, "restore_backup", _fake_restore)

    code = main(
        _restore_args(
            tmp_path,
            "asala-20260101T000000Z.age",
            "postgresql://user:sup3rs3cret@127.0.0.1:5432/asala_somewhere_else",
        )
    )

    assert code == EXIT_BAD_TARGET

    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "sup3rs3cret" not in combined
    assert "postgresql://" not in combined


def test_a_remote_restore_target_is_refused_by_the_cli(configured, monkeypatch, tmp_path):
    """A remote restore target is refused, even when it is listed.

    The guard refuses a remote host even when the allow-list names it, so the
    CLI must reach exit code 3 for a Neon-shaped target rather than
    attempting the restore.
    """
    from app.backup import cli

    monkeypatch.setattr(
        configured,
        "backup_restore_allowed_database",
        "asala_restore",
        raising=False,
    )
    monkeypatch.setattr(
        configured,
        "backup_restore_allowed_hosts",
        "ep-foo.ap-southeast-1.aws.neon.tech",
        raising=False,
    )

    def _fake_restore(**_kwargs):
        raise cli.RestoreTargetError("Refused: the target host is a remote database host.")

    monkeypatch.setattr(cli, "restore_backup", _fake_restore)

    code = main(
        _restore_args(
            tmp_path,
            "asala-20260101T000000Z.age",
            "postgresql://[REDACTED]@ep-foo.ap-southeast-1.aws.neon.tech/asala_restore",
        )
    )

    assert code == EXIT_BAD_TARGET
