"""The backup pipeline against a REAL local PostgreSQL and the REAL age CLI.

Marker: pg. Needs `ASALA_TEST_DATABASE_URL` pointing at a LOCAL, disposable
database.

**Disposable age keys only.** The keypair used here is generated inside the
test, inside a temporary directory, and deleted with it. It is never printed,
never committed, never uploaded and never reused. It is a test key and has no
value outside this file.

What this file proves that a mock cannot:

* a real `pg_dump` in custom format produces an archive that `pg_restore`
  accepts;
* a real age encryption really encrypts, and the plaintext is really gone
  from the artifact;
* a real decryption really restores the data;
* a corrupted artifact is really refused;
* the wrong key really fails;
* the plaintext dump is really deleted after the backup.

No test here connects to a remote database.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.backup.crypto import AgeError, decrypt_file, encrypt_file, validate_recipient
from app.backup.guard import BackupTargetRefused
from app.backup.manifest import (
    BackupManifest,
    artifact_paths,
    read_checksum,
    sha256_file,
)
from app.backup.pipeline import (
    BackupError,
    RestoreTargetError,
    create_backup,
    restore_backup,
    target_is_empty,
    verify_artifact,
)
from app.backup.tools import ExecutableMissing, resolve_tools

pytestmark = pytest.mark.pg

# The local host allow-list used by the tests.
LOCAL_HOSTS = "localhost,127.0.0.1,::1"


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

    When `ASALA_BACKUP_REQUIRE_AGE=1` is set, a missing or unusable
    `age-keygen` is a FAILURE rather than a skip.
    """
    from conftest import age_recipient_or_skip

    directory = tmp_path_factory.mktemp("asala-age-keys")
    key_file = directory / "identity.txt"

    recipient = age_recipient_or_skip(age_executable, key_file)

    return {"key_file": key_file, "recipient": recipient, "directory": directory}


def _drop_and_create(admin_url: str, name: str) -> None:
    """Drop and recreate a disposable database.

    `DROP DATABASE` and `CREATE DATABASE` cannot run inside a transaction
    block, so the connection is opened with autocommit on.
    """
    engine = create_engine(make_url(admin_url), isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
            connection.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        engine.dispose()


def _drop(admin_url: str, name: str) -> None:
    """Drop a disposable database. Autocommit, for the same reason."""
    engine = create_engine(make_url(admin_url), isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
    finally:
        engine.dispose()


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


# ---- missing tools -----------------------------------------------------------------------------


def test_a_missing_pg_dump_is_refused():
    with pytest.raises(ExecutableMissing) as info:
        resolve_tools(pg_dump_bin="C:/definitely/not/here/pg_dump.exe")
    assert "does not exist" in str(info.value)


def test_a_missing_program_on_path_is_refused():
    """A program that is configured but is not there is refused."""
    with pytest.raises(ExecutableMissing) as info:
        resolve_tools(age_bin="asala-no-such-program-xyz")
    assert "does not exist" in str(info.value)


def test_a_program_that_is_not_on_path_at_all_is_refused(monkeypatch):
    """With nothing configured and nothing on PATH, the tool is refused."""
    from app.backup import tools as tools_module

    monkeypatch.setattr(tools_module.shutil, "which", lambda name: None)
    # The stub accepts the `version` keyword because `resolve_tools` now
    # calls the discoverer with a pin. The behaviour under test - nothing
    # configured and nothing on PATH - is unchanged.
    monkeypatch.setattr(
        tools_module, "find_postgres_tool", lambda name, **_kwargs: None
    )
    with pytest.raises(ExecutableMissing) as info:
        resolve_tools()
    assert "was not found" in str(info.value)


def test_a_configured_path_that_does_not_exist_is_refused():
    with pytest.raises(ExecutableMissing):
        resolve_tools(pg_restore_bin="C:/definitely/not/here/pg_restore.exe")


# ---- the recipient is checked before it reaches a command line ---------------------------------


def test_an_empty_recipient_is_refused():
    with pytest.raises(AgeError) as info:
        validate_recipient("")
    assert "no age recipient" in str(info.value)


def test_a_recipient_that_is_not_an_age_key_is_refused():
    with pytest.raises(AgeError) as info:
        validate_recipient("not-a-key")
    assert "not an age public key" in str(info.value)


def test_a_standard_age_recipient_is_accepted():
    key = "age1" + "q" * 58
    assert validate_recipient(key) == key


def test_a_post_quantum_age_recipient_is_accepted():
    key = "age1pq1" + "r" * 100
    assert validate_recipient(key) == key


# ---- the dump and the encryption ---------------------------------------------------------------


def test_a_backup_is_created_encrypted_and_checksummed(
    seeded_source, database_name, age_keypair, tools, tmp_path
):
    output = tmp_path / "artifacts"
    result = create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=output,
        tools=tools,
    )

    assert result.artifact_path.is_file()
    assert result.checksum_path.is_file()
    assert result.manifest_path.is_file()

    # The artifact is real age ciphertext, not the plaintext dump.
    head = result.artifact_path.read_bytes()[:32]
    assert head.startswith(b"age-encryption.org/")

    # The plaintext table name must not appear in the encrypted artifact.
    assert b"backup_probe" not in result.artifact_path.read_bytes()

    # The checksum matches the file.
    digest, name = read_checksum(result.checksum_path)
    assert name == result.artifact_path.name
    assert digest == sha256_file(result.artifact_path)
    assert digest == result.artifact_sha256

    # The manifest describes the artifact.
    manifest = BackupManifest.load(result.manifest_path)
    assert manifest.artifact_sha256 == digest
    assert manifest.artifact_size_bytes == result.artifact_path.stat().st_size
    assert manifest.dump_completed is True
    assert manifest.upload_verified is False


def test_the_plaintext_dump_is_deleted_after_the_backup(
    seeded_source, database_name, age_keypair, tools, tmp_path
):
    """The plaintext dump must not survive the run."""
    before = set(Path(os.environ.get("TEMP", "/tmp")).glob("asala-backup-*"))
    create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )
    after = set(Path(os.environ.get("TEMP", "/tmp")).glob("asala-backup-*"))
    assert after <= before


def test_a_backup_refuses_a_database_that_is_not_allow_listed(
    seeded_source, age_keypair, tools, tmp_path
):
    with pytest.raises(BackupTargetRefused):
        create_backup(
            url=seeded_source,
            allowed_databases="some_other_database",
            allowed_hosts=LOCAL_HOSTS,
            recipient=age_keypair["recipient"],
            output_dir=tmp_path / "artifacts",
            tools=tools,
        )


def test_a_backup_refuses_a_remote_host(age_keypair, tools, tmp_path):
    with pytest.raises(BackupTargetRefused) as info:
        create_backup(
            url="postgresql://u:p@ep-production-fixture0000.c-4.ap-southeast-1.aws.neon.tech:5432/db",
            allowed_databases="db",
            allowed_hosts=LOCAL_HOSTS,
            recipient=age_keypair["recipient"],
            output_dir=tmp_path / "artifacts",
            tools=tools,
        )
    assert "remote database host" in str(info.value)


# ---- verification -------------------------------------------------------------------------------


def test_a_good_artifact_verifies(seeded_source, database_name, age_keypair, tools, tmp_path):
    result = create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )
    verification = verify_artifact(artifact_path=result.artifact_path)
    assert verification.ok is True
    assert verification.actual_sha256 == result.artifact_sha256


def test_a_modified_artifact_is_rejected(seeded_source, database_name, age_keypair, tools, tmp_path):
    result = create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )
    # Flip a byte in the ciphertext.
    data = bytearray(result.artifact_path.read_bytes())
    data[len(data) // 2] ^= 0xFF
    result.artifact_path.write_bytes(bytes(data))

    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=result.artifact_path)
    assert "does not match" in str(info.value)


def test_a_truncated_artifact_is_rejected(seeded_source, database_name, age_keypair, tools, tmp_path):
    result = create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )
    data = result.artifact_path.read_bytes()
    result.artifact_path.write_bytes(data[: len(data) // 2])

    with pytest.raises(BackupError):
        verify_artifact(artifact_path=result.artifact_path)


def test_a_missing_checksum_is_refused(seeded_source, database_name, age_keypair, tools, tmp_path):
    result = create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )
    result.checksum_path.unlink()
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=result.artifact_path)
    assert "checksum file does not exist" in str(info.value)


def test_a_manifest_that_disagrees_with_the_artifact_is_refused(
    seeded_source, database_name, age_keypair, tools, tmp_path
):
    result = create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )
    data = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    data["artifact_sha256"] = "0" * 64
    result.manifest_path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=result.artifact_path)
    assert "does not match" in str(info.value)


# ---- the wrong key -----------------------------------------------------------------------------


def test_decrypting_with_the_wrong_key_fails(
    seeded_source, database_name, age_keypair, tools, tmp_path, age_executable
):
    result = create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )

    # A second, disposable keypair that did not encrypt the artifact.
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    other_key = other_dir / "identity.txt"
    keygen = Path(age_executable).parent / ("age-keygen.exe" if Path(age_executable).suffix.lower() == ".exe" else "age-keygen")
    subprocess.run([str(keygen), "-o", str(other_key)], capture_output=True, check=False)

    with pytest.raises(AgeError):
        decrypt_file(
            source=result.artifact_path,
            output=tmp_path / "out.dump",
            identity_path=other_key,
            age_executable=age_executable,
        )

    # The failed decryption must not leave a plaintext file behind.
    assert not (tmp_path / "out.dump").exists()


# ---- the restore --------------------------------------------------------------------------------


def test_a_restore_reproduces_the_schema_and_the_rows(
    seeded_source, database_name, age_keypair, tools, tmp_path, test_url
):
    """The real drill: dump, encrypt, decrypt, restore, compare."""
    result = create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )

    source_engine = create_engine(make_url(seeded_source))
    with source_engine.connect() as connection:
        source_tables = [
            str(row[0])
            for row in connection.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name"
                )
            ).all()
        ]
        source_counts = {}
        for name in source_tables:
            quoted = '"' + name.replace('"', '""') + '"'
            source_counts[name] = int(
                connection.execute(text(f"SELECT count(*) FROM {quoted}")).scalar() or 0
            )
    source_engine.dispose()

    # A fresh, empty, disposable target.
    target_name = f"{database_name}_restore_{os.getpid()}"
    _drop_and_create(test_url, target_name)

    target_url = test_url.rsplit("/", 1)[0] + "/" + target_name

    try:
        counts = restore_backup(
            artifact_path=result.artifact_path,
            checksum_path=result.checksum_path,
            manifest_path=result.manifest_path,
            target_url=target_url,
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases=target_name,
            allowed_hosts=LOCAL_HOSTS,
            expected_tables=source_tables,
            expected_row_counts=source_counts,
        )
        assert counts == source_counts
        assert counts.get("backup_probe") == 3
    finally:
        _drop(test_url, target_name)


def test_a_restore_into_a_non_empty_database_is_refused(
    seeded_source, database_name, age_keypair, tools, tmp_path, test_url
):
    result = create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )

    # The source database is NOT empty, so it must be refused as a target.
    with pytest.raises(RestoreTargetError) as info:
        restore_backup(
            artifact_path=result.artifact_path,
            checksum_path=result.checksum_path,
            manifest_path=result.manifest_path,
            target_url=seeded_source,
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases=database_name,
            allowed_hosts=LOCAL_HOSTS,
        )
    assert "already holds tables" in str(info.value)


def test_a_restore_into_a_missing_database_is_refused(
    seeded_source, database_name, age_keypair, tools, tmp_path, test_url
):
    result = create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )

    missing = test_url.rsplit("/", 1)[0] + "/asala_no_such_restore_target_xyz"
    with pytest.raises(RestoreTargetError):
        restore_backup(
            artifact_path=result.artifact_path,
            checksum_path=result.checksum_path,
            manifest_path=result.manifest_path,
            target_url=missing,
            identity_path=age_keypair["key_file"],
            tools=tools,
            allowed_databases="asala_no_such_restore_target_xyz",
            allowed_hosts=LOCAL_HOSTS,
        )


def test_a_restore_refuses_a_corrupted_artifact_before_touching_the_database(
    seeded_source, database_name, age_keypair, tools, tmp_path, test_url
):
    result = create_backup(
        url=seeded_source,
        allowed_databases=database_name,
        allowed_hosts=LOCAL_HOSTS,
        recipient=age_keypair["recipient"],
        output_dir=tmp_path / "artifacts",
        tools=tools,
    )

    data = bytearray(result.artifact_path.read_bytes())
    data[len(data) // 2] ^= 0xFF
    result.artifact_path.write_bytes(bytes(data))

    target_name = f"{database_name}_restore_bad_{os.getpid()}"
    _drop_and_create(test_url, target_name)
    target_url = test_url.rsplit("/", 1)[0] + "/" + target_name

    try:
        with pytest.raises(BackupError):
            restore_backup(
                artifact_path=result.artifact_path,
                checksum_path=result.checksum_path,
                manifest_path=result.manifest_path,
                target_url=target_url,
                identity_path=age_keypair["key_file"],
                tools=tools,
                allowed_databases=target_name,
                allowed_hosts=LOCAL_HOSTS,
            )

        # The target must still be empty: nothing was restored.
        target_engine = create_engine(make_url(target_url))
        assert target_is_empty(target_engine) is True
        target_engine.dispose()
    finally:
        _drop(test_url, target_name)


# ---- nothing private is in a log ----------------------------------------------------------------


def test_no_url_or_password_reaches_the_error_messages(
    seeded_source, database_name, age_keypair, tools, tmp_path
):
    """A failure must not print the connection string."""
    secret_url = seeded_source
    if "://" in secret_url and "@" in secret_url:
        credential = secret_url.split("://", 1)[1].split("@", 1)[0]
        if ":" in credential:
            password = credential.split(":", 1)[1]
            with pytest.raises(BackupTargetRefused) as info:
                create_backup(
                    url=secret_url,
                    allowed_databases="not_this_database",
                    allowed_hosts=LOCAL_HOSTS,
                    recipient=age_keypair["recipient"],
                    output_dir=tmp_path / "artifacts",
                    tools=tools,
                )
            message = str(info.value)
            assert password not in message
            assert "postgresql://" not in message
