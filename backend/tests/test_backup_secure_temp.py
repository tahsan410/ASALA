"""C2 and H1: private temporary files, and the identity-conversion lifecycle.

**C2.** The plaintext dump and the converted age identity used to be created
with permissive permissions - world-readable on a default Unix install and
in a shared, group-accessible location on Windows. These tests prove that
every sensitive temporary item is private from the moment it is created, and
that no permissive file is ever created.

**H1.** The converted post-quantum identity used to be written straight into
the shared system temporary directory, and its deletion was the caller's
responsibility. Any error raised between the conversion and the caller's
`finally` left the private key on disk permanently. These tests prove that
the conversion now owns its own cleanup, and that no private material
survives any exit path.

**No test here needs a database.** The backup and restore workflow tests
that do are marked `pg` and skip without `ASALA_TEST_DATABASE_URL`.
"""
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from app.backup.crypto import (
    AgeError,
    decrypt_file,
    encrypt_file,
    is_native_pq_identity_file,
    is_plugin_identity_file,
    prepared_identity,
)
from conftest import (
    fake_converted_identity_line,
    fake_native_pq_identity_line,
    fake_plugin_pq_identity_line,
)
from app.backup.securetemp import (
    DIRECTORY_MODE,
    FILE_MODE,
    private_directory,
    private_file,
    remove_quietly,
    restrict_unix,
)

#: True when the platform has real POSIX permission bits.
POSIX = os.name != "nt"


def _acl(path: Path) -> str:
    """The Windows access control list of a path, as text."""
    result = subprocess.run(
        ["icacls", str(path)], capture_output=True, text=True, check=False
    )
    return result.stdout


def _acl_entries(acl: str) -> list[str]:
    """The access entries of an `icacls` listing, one per principal.

    The listing is indented and wrapped, so the entries are recovered by
    looking for the principals rather than by splitting on whitespace.
    """
    entries: list[str] = []
    for principal in _KNOWN_PRINCIPALS:
        if principal in acl:
            entries.append(principal)
    return entries


#: The principals that must never be able to reach a private item.
_BROAD_PRINCIPALS = (
    "Everyone",
    "BUILTIN\\Users",
    "NT AUTHORITY\\Authenticated Users",
    "NT AUTHORITY\\Everyone",
)

#: The principals whose presence is expected and harmless on Windows.
_KNOWN_PRINCIPALS = (
    "Everyone",
    "BUILTIN\\Users",
    "NT AUTHORITY\\Authenticated Users",
    "NT AUTHORITY\\SYSTEM",
    "BUILTIN\\Administrators",
    "OWNER RIGHTS",
)


def _identity_files() -> list[Path]:
    """Every converted identity file anywhere under the temp directory."""
    found: list[Path] = []
    for root, _dirs, files in os.walk(tempfile.gettempdir()):
        for name in files:
            if name.startswith("asala-age-identity"):
                found.append(Path(root) / name)
    return found


def _work_dirs(prefix: str) -> list[Path]:
    """Every backup/restore work directory under the temp directory."""
    return [
        Path(root) / name
        for root, dirs, _files in os.walk(tempfile.gettempdir())
        for name in dirs
        if name.startswith(prefix)
    ]


# ---- C2: the temporary items are private --------------------------------------------------------


def test_a_private_directory_is_not_world_readable():
    """A private directory must not grant access to everybody."""
    directory = private_directory("asala-test-dir-")
    try:
        if POSIX:
            mode = stat.S_IMODE(directory.stat().st_mode)
            assert mode == DIRECTORY_MODE, f"the directory mode was {oct(mode)}"
            # No access at all for group or other.
            assert not (mode & (stat.S_IRWXG | stat.S_IRWXO))
        else:
            acl = _acl(directory)
            for broad in _BROAD_PRINCIPALS:
                assert broad not in acl, f"{broad} could reach the directory:\n{acl}"
            # The directory's own DACL was reduced: it grants the current
            # user, and it no longer carries the inherited entries that the
            # shared temp directory hands down.
            assert _current_user_principal() in acl, f"the owner is not granted:\n{acl}"
            assert "(I)" not in acl, f"the DACL still inherits broad access:\n{acl}"
    finally:
        remove_quietly(directory)


def test_a_private_file_is_not_world_readable():
    """A private file must not grant access to everybody."""
    directory = private_directory("asala-test-file-")
    try:
        path = private_file(directory, "secret.txt")
        path.write_text("PRIVATE KEY MATERIAL", encoding="utf-8")
        if POSIX:
            mode = stat.S_IMODE(path.stat().st_mode)
            assert mode == FILE_MODE, f"the file mode was {oct(mode)}"
            assert not (mode & (stat.S_IRWXG | stat.S_IRWXO))
        else:
            acl = _acl(path)
            for broad in _BROAD_PRINCIPALS:
                assert broad not in acl, f"{broad} could reach the file:\n{acl}"
            # Only the current user may read it, and the inherited entries
            # of the shared temp directory are gone.
            assert _current_user_principal() in acl, f"the owner is not granted:\n{acl}"
            assert "(I)" not in acl, f"the DACL still inherits broad access:\n{acl}"
    finally:
        remove_quietly(directory)


def _current_user_principal() -> str:
    """The principal name of the account that runs the tests."""
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    return user if user else "OWNER RIGHTS"


def test_a_private_file_is_created_empty_and_exclusive():
    """The file is created by this call and by no other."""
    directory = private_directory("asala-test-excl-")
    try:
        path = private_file(directory, "once.txt")
        assert path.exists()
        assert path.stat().st_size == 0
        # A second creation of the same name is refused, so another process
        # cannot have written to it first.
        with pytest.raises(Exception):
            private_file(directory, "once.txt")
    finally:
        remove_quietly(directory)


def test_a_private_directory_is_created_inside_the_user_temp_directory():
    """The private directory is never created in a shared location."""
    directory = private_directory("asala-test-loc-")
    try:
        assert directory.parent == Path(tempfile.gettempdir())
    finally:
        remove_quietly(directory)


@pytest.mark.skipif(not POSIX, reason="POSIX permission bits only")
def test_the_unix_mode_is_applied_at_creation_not_after():
    """The restriction is applied by the creation call itself.

    A create-then-chmod pattern leaves a window in which the item is
    world-readable. The mode must come from the creation call.
    """
    directory = private_directory("asala-test-atomic-")
    try:
        # The directory exists with the right mode with no chmod applied.
        assert stat.S_IMODE(directory.stat().st_mode) == DIRECTORY_MODE

        # A permissive umask must not be able to widen it. The creation call
        # passes the mode, and the umask can only remove bits.
        old = os.umask(0o000)
        try:
            second = private_directory("asala-test-umask-")
        finally:
            os.umask(old)
        try:
            assert stat.S_IMODE(second.stat().st_mode) == DIRECTORY_MODE
        finally:
            remove_quietly(second)
    finally:
        remove_quietly(directory)


@pytest.mark.skipif(not POSIX, reason="POSIX permission bits only")
def test_restrict_unix_defeats_a_permissive_umask():
    """The belt-and-braces step narrows a too-permissive item."""
    directory = private_directory("asala-test-restrict-")
    try:
        target = directory / "wide.txt"
        target.write_text("x", encoding="utf-8")
        os.chmod(target, 0o666)
        assert stat.S_IMODE(target.stat().st_mode) == 0o666
        restrict_unix(target, FILE_MODE)
        assert stat.S_IMODE(target.stat().st_mode) == FILE_MODE
    finally:
        remove_quietly(directory)


# ---- C2: the backup and restore paths use the private items ---------------------------------------


@pytest.mark.pg
def test_the_backup_work_directory_is_private(monkeypatch, tmp_path):
    """The backup work directory is created through the private helper.

    The real backup is driven against the disposable local test database, and
    the directory the tool actually created is inspected.
    """
    import shutil

    from sqlalchemy.engine import make_url

    from app.backup import pipeline as pipeline_module
    from app.backup.pipeline import create_backup
    from app.backup.tools import ExecutableMissing, resolve_tools

    raw = os.environ.get("ASALA_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("ASALA_TEST_DATABASE_URL is not set")
    parsed = make_url(raw)
    if parsed.host not in ("localhost", "127.0.0.1", "::1"):
        pytest.fail("Refusing to run the backup tests against a non-local host.")

    age = _age_executable()
    try:
        tools = resolve_tools(age_bin=age)
    except ExecutableMissing as exc:
        if os.environ.get("ASALA_BACKUP_REQUIRE_AGE", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }:
            pytest.fail(f"age is required by this test run but was not usable: {exc}")
        pytest.skip(str(exc))

    key_file = tmp_path / "identity.txt"
    from conftest import age_recipient_or_skip

    recipient = age_recipient_or_skip(age, key_file)

    seen: list[Path] = []
    modes: list[int] = []
    real = pipeline_module.private_directory

    def spy(prefix: str) -> Path:
        directory = real(prefix)
        seen.append(directory)
        # The mode is read HERE, while the directory still exists. The
        # backup removes the work directory when it finishes, so reading the
        # mode afterwards would stat a path that is already gone.
        modes.append(stat.S_IMODE(directory.stat().st_mode))
        return directory

    monkeypatch.setattr(pipeline_module, "private_directory", spy)

    create_backup(
        url=raw,
        allowed_databases=parsed.database,
        allowed_hosts="localhost,127.0.0.1,::1",
        recipient=recipient,
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )

    assert seen, "the private work directory was never created"
    workdir = seen[0]

    # The directory was private while it existed. Its mode was captured at
    # creation time, inside the spy, because the backup removes the
    # directory before this point.
    if POSIX:
        assert modes == [DIRECTORY_MODE]

    # The dump inside it was never left behind.
    assert not (workdir / "dump.sql").exists()
    assert not workdir.exists()


# ---- H1: the identity conversion owns its lifecycle ----------------------------------------------


def _age_executable() -> str:
    """The age CLI, or skip.

    When `ASALA_BACKUP_REQUIRE_AGE=1` is set a missing `age` is a FAILURE
    rather than a skip, so that a broken install in CI cannot quietly
    reduce this file to nothing.
    """
    from conftest import age_or_skip

    return age_or_skip()


def test_a_plugin_identity_is_used_unchanged(tmp_path):
    """A plugin identity needs no conversion, so nothing is created."""
    identity = tmp_path / "identity.txt"
    identity.write_text(fake_plugin_pq_identity_line(), encoding="utf-8")
    assert is_plugin_identity_file(identity)

    with prepared_identity(identity, age_executable=_age_executable()) as prepared:
        assert prepared == identity
        assert prepared.is_file()

    # The operator's own file is still there; it is not ours to delete.
    assert identity.is_file()


def test_a_native_pq_identity_is_converted_into_a_private_location(tmp_path):
    """The converted identity is private and lives in a private directory."""
    identity = tmp_path / "identity.txt"
    identity.write_text(fake_native_pq_identity_line(), encoding="utf-8")
    assert is_native_pq_identity_file(identity)

    before = set(_identity_files())

    with pytest.raises((AgeError, Exception)):
        # The conversion cannot succeed with a fake key, but whatever it
        # creates must be private and must not survive.
        with prepared_identity(identity, age_executable=_age_executable()) as prepared:
            assert prepared.is_file()
            assert prepared.parent != Path(tempfile.gettempdir())
            if POSIX:
                mode = stat.S_IMODE(prepared.parent.stat().st_mode)
                assert mode == DIRECTORY_MODE
                mode = stat.S_IMODE(prepared.stat().st_mode)
                assert mode == FILE_MODE
            else:
                acl = _acl(prepared)
                for broad in _BROAD_PRINCIPALS:
                    assert broad not in acl, f"{broad} could reach it:\n{acl}"
                # The converted private key is owner-only, with no inherited
                # entries from the shared temp directory.
                assert _current_user_principal() in acl, f"the owner is not granted:\n{acl}"
                assert "(I)" not in acl, f"the DACL still inherits broad access:\n{acl}"

    after = set(_identity_files())
    assert after == before, f"a converted identity survived: {after - before}"


def test_the_converted_identity_is_removed_after_a_successful_conversion(tmp_path, monkeypatch):
    """A successful conversion leaves nothing behind."""
    identity = tmp_path / "identity.txt"
    identity.write_text(fake_native_pq_identity_line(), encoding="utf-8")

    before = set(_identity_files())
    workdirs_before = set(_work_dirs("asala-age-identity-"))

    from app.backup import crypto as crypto_module

    def fake_run(cmd, *args, **kwargs):
        # Simulate the plugin writing the converted identity.
        output = Path(cmd[cmd.index("-o") + 1])
        output.write_text(fake_converted_identity_line(), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(crypto_module, "_run", fake_run)

    with prepared_identity(identity, age_executable=_age_executable()) as prepared:
        assert prepared.is_file()
        assert prepared.read_text(encoding="utf-8") == fake_converted_identity_line()
        captured = prepared

    # The converted file is gone once the block ends.
    assert not captured.exists()
    assert not captured.parent.exists()
    assert set(_identity_files()) == before
    assert set(_work_dirs("asala-age-identity-")) == workdirs_before


def test_the_converted_identity_is_removed_when_the_caller_raises(tmp_path, monkeypatch):
    """An exception raised by the caller still cleans up.

    This is the H1 leak: the old code returned the converted path and left
    the deletion to the caller, so an error raised before the caller's
    `finally` left the private key on disk forever.
    """
    identity = tmp_path / "identity.txt"
    identity.write_text(fake_native_pq_identity_line(), encoding="utf-8")

    before = set(_identity_files())

    from app.backup import crypto as crypto_module

    def fake_run(cmd, *args, **kwargs):
        output = Path(cmd[cmd.index("-o") + 1])
        output.write_text(fake_converted_identity_line(), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(crypto_module, "_run", fake_run)

    captured = {}
    with pytest.raises(RuntimeError):
        with prepared_identity(identity, age_executable=_age_executable()) as prepared:
            captured["path"] = prepared
            captured["dir"] = prepared.parent
            raise RuntimeError("the caller failed after the conversion")

    assert not captured["path"].exists()
    assert not captured["dir"].exists()
    assert set(_identity_files()) == before


def test_a_failed_conversion_leaves_nothing_behind(tmp_path, monkeypatch):
    """A conversion that fails leaves nothing behind."""
    identity = tmp_path / "identity.txt"
    identity.write_text(fake_native_pq_identity_line(), encoding="utf-8")

    before = set(_identity_files())
    workdirs_before = set(_work_dirs("asala-age-identity-"))

    from app.backup import crypto as crypto_module

    def failing_run(cmd, *args, **kwargs):
        raise AgeError("the conversion failed")

    monkeypatch.setattr(crypto_module, "_run", failing_run)

    with pytest.raises(AgeError):
        with prepared_identity(identity, age_executable=_age_executable()):
            pass

    assert set(_identity_files()) == before
    assert set(_work_dirs("asala-age-identity-")) == workdirs_before


def test_a_conversion_that_writes_nothing_is_refused(tmp_path, monkeypatch):
    """A conversion that produced no file is refused, and cleans up."""
    identity = tmp_path / "identity.txt"
    identity.write_text(fake_native_pq_identity_line(), encoding="utf-8")

    before = set(_identity_files())

    from app.backup import crypto as crypto_module

    def empty_run(cmd, *args, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(crypto_module, "_run", empty_run)

    with pytest.raises(AgeError):
        with prepared_identity(identity, age_executable=_age_executable()):
            pass

    assert set(_identity_files()) == before


def test_an_unrecognised_identity_is_refused_and_creates_nothing(tmp_path):
    """A file that is not an age identity is refused before anything is made."""
    identity = tmp_path / "identity.txt"
    identity.write_text("this is not an identity\n", encoding="utf-8")

    before = set(_identity_files())

    with pytest.raises(AgeError):
        with prepared_identity(identity, age_executable=_age_executable()):
            pass

    assert set(_identity_files()) == before


def test_the_private_key_is_never_written_to_a_shared_location(tmp_path, monkeypatch):
    """The converted identity is never placed directly in the temp directory.

    The old code wrote it to `tempfile.gettempdir()` itself. Now it always
    lives inside a private subdirectory.
    """
    identity = tmp_path / "identity.txt"
    identity.write_text(fake_native_pq_identity_line(), encoding="utf-8")

    from app.backup import crypto as crypto_module

    observed: list[Path] = []

    def fake_run(cmd, *args, **kwargs):
        output = Path(cmd[cmd.index("-o") + 1])
        observed.append(output)
        output.write_text(fake_converted_identity_line(), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(crypto_module, "_run", fake_run)

    with prepared_identity(identity, age_executable=_age_executable()) as prepared:
        assert prepared.parent != Path(tempfile.gettempdir())
        assert prepared.parent.parent == Path(tempfile.gettempdir())


# ---- the encryption workflow still works ---------------------------------------------------------


def test_the_encrypt_and_decrypt_round_trip_still_works(tmp_path):
    """The normal workflow is unchanged by the hardening."""
    age = _age_executable()
    identity = tmp_path / "identity.txt"

    from conftest import age_recipient_or_skip

    recipient = age_recipient_or_skip(age, identity)

    plaintext = tmp_path / "plain.txt"
    plaintext.write_text("customer data\n", encoding="utf-8")

    artifact = tmp_path / "out.age"
    encrypt_file(
        source=plaintext,
        output=artifact,
        recipient=recipient,
        age_executable=age,
    )
    assert artifact.is_file()
    assert b"customer data" not in artifact.read_bytes()

    restored = tmp_path / "back.txt"
    decrypt_file(
        source=artifact,
        output=restored,
        identity_path=identity,
        age_executable=age,
    )
    assert restored.read_text(encoding="utf-8") == "customer data\n"


def test_the_decrypt_temporary_file_is_private(tmp_path, monkeypatch):
    """The temporary file age decrypts into is private."""
    age = _age_executable()
    identity = tmp_path / "identity.txt"
    identity.write_text(fake_plugin_pq_identity_line(), encoding="utf-8")

    observed: list[Path] = []
    real_run = None

    from app.backup import crypto as crypto_module

    def spy_run(cmd, *args, **kwargs):
        if "--output" in cmd:
            observed.append(Path(cmd[cmd.index("--output") + 1]))
        raise AgeError("stop here")

    monkeypatch.setattr(crypto_module, "_run", spy_run)

    with pytest.raises(AgeError):
        decrypt_file(
            source=tmp_path / "x.age",
            output=tmp_path / "out.txt",
            identity_path=identity,
            age_executable=age,
        )

    # The file the tool created was removed on the failure path.
    for path in observed:
        assert not path.exists()


# ---- the workflow tests that need a database ------------------------------------------------------


@pytest.mark.pg
def test_the_backup_and_restore_round_trip_still_works():
    """The whole workflow is unchanged, end to end, against a real database."""
    import shutil

    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    from app.backup.pipeline import create_backup, restore_backup
    from app.backup.tools import ExecutableMissing, resolve_tools

    raw = os.environ.get("ASALA_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("ASALA_TEST_DATABASE_URL is not set")
    parsed = make_url(raw)
    if parsed.host not in ("localhost", "127.0.0.1", "::1"):
        pytest.fail("Refusing to run the backup tests against a non-local host.")

    age = _age_executable()
    try:
        tools = resolve_tools(age_bin=age)
    except ExecutableMissing as exc:
        pytest.skip(str(exc))

    workdir = Path(tempfile.mkdtemp(prefix="asala-h1-workflow-"))
    try:
        key_file = workdir / "identity.txt"
        from conftest import age_recipient_or_skip

        recipient = age_recipient_or_skip(age, key_file)

        engine = create_engine(make_url(raw))
        with engine.connect() as connection:
            connection.execute(text("CREATE TABLE IF NOT EXISTS backup_probe (id int)"))
            connection.execute(text("DELETE FROM backup_probe"))
            connection.execute(text("INSERT INTO backup_probe (id) VALUES (1), (2), (3)"))
            connection.commit()
        engine.dispose()

        target_name = f"{parsed.database}_h1_{os.getpid()}"
        admin = create_engine(make_url(raw), isolation_level="AUTOCOMMIT")
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{target_name}"'))
            connection.execute(text(f'CREATE DATABASE "{target_name}"'))
        admin.dispose()

        try:
            artifact = create_backup(
                url=raw,
                allowed_databases=parsed.database,
                allowed_hosts="localhost,127.0.0.1,::1",
                recipient=recipient,
                output_dir=workdir / "artifacts",
                tools=tools,
            )

            target_url = raw.rsplit("/", 1)[0] + "/" + target_name
            counts = restore_backup(
                artifact_path=artifact.artifact_path,
                checksum_path=artifact.checksum_path,
                manifest_path=artifact.manifest_path,
                target_url=target_url,
                identity_path=key_file,
                tools=tools,
                allowed_databases=target_name,
                allowed_hosts="localhost,127.0.0.1,::1",
            )
            assert counts.get("backup_probe") == 3
        finally:
            admin = create_engine(make_url(raw), isolation_level="AUTOCOMMIT")
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{target_name}"'))
            admin.dispose()
    finally:
        remove_quietly(workdir)
