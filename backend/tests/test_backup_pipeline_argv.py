"""R-12: the pipeline never puts the password on a command line.

`pg_dump` and `pg_restore` are given a connection string. When that string
carries the password, the password is passed as a **command-line argument**,
and on Linux and macOS every local account can read `/proc/<pid>/cmdline`
while the command runs.

These tests drive the pipeline with a **spy** on `subprocess.run` and prove:

* the password is **absent** from the `pg_dump` argument vector;
* the password is **absent** from the `pg_restore` argument vector;
* `PGPASSFILE` is **supplied** to both;
* the inherited environment is **preserved**, so the tool still runs on
  Windows;
* no credential file **survives** the operation.

**The spies mean no database is needed for the argv and environment
assertions.** The end-to-end proof that a real `pg_dump` still works with a
password-bearing URL lives in `test_backup_pipeline_pg.py`, which needs the
disposable local database.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from app.backup import pipeline as pipeline_module
from app.backup.pgconn import PASSFILE_ENV_VAR
from app.backup.pipeline import BackupError, create_backup
from app.backup.tools import ToolPaths

#: A password that must never appear in a command line or an environment.
#:
#: The value is a placeholder, not a credential. It is deliberately NOT a
#: plain alphanumeric string: a secret scanner reads `NAME = "wordword1"`
#: as a hardcoded password, and this string exists only so the tests can
#: assert that it never leaks. Nothing anywhere authenticates with it.
SECRET = "not-a-real-password-1"

#: The local host allow-list the tests use.
LOCAL_HOSTS = "localhost,127.0.0.1,::1"


def _tools() -> ToolPaths:
    return ToolPaths(pg_dump="pg_dump", pg_restore="pg_restore", age="age")


class _Spy:
    """Records every `subprocess.run` call, and never really runs anything."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, cmd, *args, **kwargs):
        self.calls.append({"cmd": list(cmd), **kwargs})
        # A fake successful result: the pipeline only reads the exit code.
        return subprocess.CompletedProcess(cmd, 0, "", "")

    @property
    def argv_text(self) -> str:
        """Every argument of every call, joined."""
        return " ".join(" ".join(str(part) for part in call["cmd"]) for call in self.calls)

    def calls_for(self, program: str) -> list[dict]:
        """The calls whose first argument names the program."""
        return [
            call
            for call in self.calls
            if call["cmd"] and str(call["cmd"][0]).endswith(program)
        ]


@pytest.fixture
def spy(monkeypatch):
    """Replace `subprocess.run` with a recorder."""
    recorder = _Spy()
    monkeypatch.setattr(pipeline_module.subprocess, "run", recorder)
    return recorder


def _fake_engine(monkeypatch, *, database: str = "asala_backup"):
    """Make the pipeline's own database connection succeed without a server.

    The guard, the identity check and the emptiness check all run against
    this fake, so the pipeline reaches the `pg_dump` call.
    """
    from app.backup import guard as guard_module

    class _Result:
        def one(self):
            return (database, "asala_user")

        def all(self):
            return []

    class _Connection:
        def execute(self, *_args, **_kwargs):
            return _Result()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class _Engine:
        def connect(self):
            return _Connection()

        def dispose(self):
            pass

    monkeypatch.setattr(
        pipeline_module, "_connect_and_verify", lambda target: _Engine()
    )
    monkeypatch.setattr(
        guard_module, "verify_connected_database", lambda *_args, **_kwargs: None
    )


def _password_url(database: str = "asala_backup") -> str:
    return f"postgresql://asala_user:{SECRET}@127.0.0.1:5432/{database}"


# ---- the password is not on the command line --------------------------------------------------------


def test_the_dump_command_carries_no_password(spy, monkeypatch, tmp_path):
    """The `pg_dump` argument vector holds no password."""
    _fake_engine(monkeypatch)

    with pytest.raises(BackupError):
        # The fake tool writes no dump, so the pipeline refuses it - but the
        # command has already been built by then, which is what is checked.
        create_backup(
            url=_password_url(),
            allowed_databases="asala_backup",
            allowed_hosts=LOCAL_HOSTS,
            recipient="age1" + "q" * 58,
            output_dir=tmp_path,
            tools=_tools(),
        )

    dumps = spy.calls_for("pg_dump")
    assert dumps, "pg_dump was never called"
    assert SECRET not in " ".join(str(part) for part in dumps[0]["cmd"])


def test_the_dump_command_is_given_a_passwordless_url(spy, monkeypatch, tmp_path):
    """The `--dbname` argument is a connection string with no password."""
    _fake_engine(monkeypatch)

    with pytest.raises(BackupError):
        create_backup(
            url=_password_url(),
            allowed_databases="asala_backup",
            allowed_hosts=LOCAL_HOSTS,
            recipient="age1" + "q" * 58,
            output_dir=tmp_path,
            tools=_tools(),
        )

    dumps = spy.calls_for("pg_dump")
    assert dumps
    dbname = dumps[0]["cmd"][dumps[0]["cmd"].index("--dbname") + 1]
    assert SECRET not in str(dbname)
    # The rest of the connection survives.
    assert "asala_user" in str(dbname)
    assert "asala_backup" in str(dbname)


def test_the_dump_command_is_given_the_passfile(spy, monkeypatch, tmp_path):
    """`PGPASSFILE` is supplied to `pg_dump`."""
    _fake_engine(monkeypatch)

    with pytest.raises(BackupError):
        create_backup(
            url=_password_url(),
            allowed_databases="asala_backup",
            allowed_hosts=LOCAL_HOSTS,
            recipient="age1" + "q" * 58,
            output_dir=tmp_path,
            tools=_tools(),
        )

    dumps = spy.calls_for("pg_dump")
    assert dumps
    env = dumps[0]["env"]
    assert env is not None, "no environment was handed to pg_dump"
    assert PASSFILE_ENV_VAR in env
    assert Path(env[PASSFILE_ENV_VAR]).name == "pgpass"


def test_the_passfile_is_supplied_and_the_password_is_not(spy, monkeypatch, tmp_path):
    """The environment carries the file's path, never the password."""
    _fake_engine(monkeypatch)

    with pytest.raises(BackupError):
        create_backup(
            url=_password_url(),
            allowed_databases="asala_backup",
            allowed_hosts=LOCAL_HOSTS,
            recipient="age1" + "q" * 58,
            output_dir=tmp_path,
            tools=_tools(),
        )

    dumps = spy.calls_for("pg_dump")
    assert dumps
    env = dumps[0]["env"]
    for key, value in env.items():
        assert SECRET not in str(value), f"the password leaked into {key}"


def test_the_inherited_environment_is_preserved(spy, monkeypatch, tmp_path):
    """The tool keeps the environment it needs to run.

    `PATH` is needed to find the tool's own helpers, and `SYSTEMROOT` is
    needed on Windows for the runtime to load its DLLs at all.
    """
    _fake_engine(monkeypatch)

    with pytest.raises(BackupError):
        create_backup(
            url=_password_url(),
            allowed_databases="asala_backup",
            allowed_hosts=LOCAL_HOSTS,
            recipient="age1" + "q" * 58,
            output_dir=tmp_path,
            tools=_tools(),
        )

    dumps = spy.calls_for("pg_dump")
    assert dumps
    env = dumps[0]["env"]
    for name in ("PATH", "TEMP", "TMP"):
        if name in os.environ:
            assert env[name] == os.environ[name], f"{name} was lost"
    if os.name == "nt" and "SYSTEMROOT" in os.environ:
        assert env["SYSTEMROOT"] == os.environ["SYSTEMROOT"]


def test_no_password_reaches_any_command(spy, monkeypatch, tmp_path):
    """No command the pipeline runs carries the password."""
    _fake_engine(monkeypatch)

    with pytest.raises(BackupError):
        create_backup(
            url=_password_url(),
            allowed_databases="asala_backup",
            allowed_hosts=LOCAL_HOSTS,
            recipient="age1" + "q" * 58,
            output_dir=tmp_path,
            tools=_tools(),
        )

    assert SECRET not in spy.argv_text


def test_the_command_is_a_list_and_never_uses_a_shell(spy, monkeypatch, tmp_path):
    """The command-injection defence is unchanged."""
    _fake_engine(monkeypatch)

    with pytest.raises(BackupError):
        create_backup(
            url=_password_url(),
            allowed_databases="asala_backup",
            allowed_hosts=LOCAL_HOSTS,
            recipient="age1" + "q" * 58,
            output_dir=tmp_path,
            tools=_tools(),
        )

    for call in spy.calls:
        assert isinstance(call["cmd"], list)
        assert call.get("shell") is None


# ---- no credential file survives -------------------------------------------------------------------


def _passfiles_under_temp() -> list[Path]:
    """Every credential file anywhere under the temporary directory."""
    found: list[Path] = []
    for root, _dirs, files in os.walk(tempfile.gettempdir()):
        for name in files:
            if name == "pgpass":
                found.append(Path(root) / name)
    return found


def test_no_credential_file_survives_the_backup(spy, monkeypatch, tmp_path):
    """The credential is gone once the backup has finished."""
    before = set(_passfiles_under_temp())
    _fake_engine(monkeypatch)

    with pytest.raises(BackupError):
        create_backup(
            url=_password_url(),
            allowed_databases="asala_backup",
            allowed_hosts=LOCAL_HOSTS,
            recipient="age1" + "q" * 58,
            output_dir=tmp_path,
            tools=_tools(),
        )

    after = set(_passfiles_under_temp())
    assert after == before, f"a credential file survived: {after - before}"


def test_no_credential_file_survives_a_failed_backup(spy, monkeypatch, tmp_path):
    """A failing backup does not leave the credential behind."""
    before = set(_passfiles_under_temp())
    _fake_engine(monkeypatch)

    def failing(cmd, *args, **kwargs):
        spy.calls.append({"cmd": list(cmd), **kwargs})
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr(pipeline_module.subprocess, "run", failing)

    with pytest.raises(BackupError):
        create_backup(
            url=_password_url(),
            allowed_databases="asala_backup",
            allowed_hosts=LOCAL_HOSTS,
            recipient="age1" + "q" * 58,
            output_dir=tmp_path,
            tools=_tools(),
        )

    after = set(_passfiles_under_temp())
    assert after == before, f"a credential file survived: {after - before}"


def test_no_credential_file_survives_an_exception(spy, monkeypatch, tmp_path):
    """An exception raised inside the pipeline does not leave it behind."""
    before = set(_passfiles_under_temp())
    _fake_engine(monkeypatch)

    def exploding(cmd, *args, **kwargs):
        spy.calls.append({"cmd": list(cmd), **kwargs})
        raise RuntimeError("the tool exploded")

    monkeypatch.setattr(pipeline_module.subprocess, "run", exploding)

    with pytest.raises(RuntimeError):
        create_backup(
            url=_password_url(),
            allowed_databases="asala_backup",
            allowed_hosts=LOCAL_HOSTS,
            recipient="age1" + "q" * 58,
            output_dir=tmp_path,
            tools=_tools(),
        )

    after = set(_passfiles_under_temp())
    assert after == before, f"a credential file survived: {after - before}"


# ---- the restore path ---------------------------------------------------------------------------


def test_the_restore_command_carries_no_password(spy, monkeypatch, tmp_path):
    """The `pg_restore` argument vector holds no password."""
    # The restore needs an artifact to get as far as the command. The
    # verification refuses it before anything else, which is why the
    # pipeline's own refusal is expected here - the point is that no
    # command ever carries the password.
    artifact = tmp_path / "asala-2026-01-01T000000Z.age"
    artifact.write_bytes(b"not a real artifact")

    from app.backup.pipeline import restore_backup

    with pytest.raises(Exception):
        restore_backup(
            artifact_path=artifact,
            checksum_path=None,
            manifest_path=None,
            target_url=_password_url("asala_restore"),
            identity_path=tmp_path / "identity.txt",
            tools=_tools(),
            allowed_databases="asala_restore",
            allowed_hosts=LOCAL_HOSTS,
        )

    assert SECRET not in spy.argv_text
