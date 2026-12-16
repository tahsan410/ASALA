"""H2 and H3: the checksum sidecar is authoritative, and the manifest is enforced.

**H2.** The `.sha256` sidecar is the authoritative integrity record for an
artifact. Its digest must be the SHA-256 of the artifact's exact bytes. A
missing, malformed, ambiguous or mismatched sidecar is refused, never
skipped. A manifest cannot make a bad artifact look good.

**H3.** Every manifest field documented in `docs/BACKUP_OPERATIONS.md`
section 6 is enforced: the right type, the right format, the right value.
A missing, malformed, unknown or contradictory field is refused.

These tests need no database. The end-to-end round trip that proves the
workflow still works is marked `pg`.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from app.backup.manifest import (
    MANIFEST_VERSION,
    BackupManifest,
    read_checksum,
    write_checksum,
)
from app.backup.pipeline import BackupError, verify_artifact

#: The name of the artifact every test builds. The timestamp matches the
#: manifest's `created_at_utc`, which the verifier requires.
ARTIFACT_NAME = "asala-2026-01-01T000000Z.age"
CREATED_AT = "2026-01-01T00:00:00+00:00"

#: The plaintext the artifact stands for.
PAYLOAD = b"ciphertext-bytes"


def _digest(data: bytes = PAYLOAD) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest(**overrides) -> BackupManifest:
    """A valid manifest, with the given fields replaced."""
    values = {
        "schema_version": MANIFEST_VERSION,
        "created_at_utc": CREATED_AT,
        "source_host": "127.0.0.1",
        "source_database": "asala_backup_test",
        "pg_dump_version": "pg_dump (PostgreSQL) 18.4",
        "dump_format": "custom",
        "dump_size_bytes": 9,
        "artifact_size_bytes": len(PAYLOAD),
        "artifact_sha256": _digest(),
        "age_recipient": "age1" + "q" * 58,
        "dump_completed": True,
        "upload_verified": False,
    }
    values.update(overrides)
    return BackupManifest(**values)


@pytest.fixture
def artifact(tmp_path):
    """A valid artifact set: the file, its sidecar and its manifest."""
    directory = tmp_path / "artifacts"
    directory.mkdir()
    path = directory / ARTIFACT_NAME
    path.write_bytes(PAYLOAD)
    write_checksum(directory / (ARTIFACT_NAME + ".sha256"), path, _digest())
    _manifest().write(directory / (ARTIFACT_NAME + ".meta.json"))
    return path


def _rewrite_manifest(path: Path, **overrides) -> None:
    """Replace the manifest with one that has the given fields changed."""
    data = json.loads((path.parent / (ARTIFACT_NAME + ".meta.json")).read_text("utf-8"))
    data.update(overrides)
    for key in [k for k, v in overrides.items() if v is _MISSING]:
        data.pop(key, None)
    (path.parent / (ARTIFACT_NAME + ".meta.json")).write_text(
        json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


class _Missing:
    """A marker for "remove this field"."""

    def __repr__(self) -> str:
        return "<missing>"


_MISSING = _Missing()


# ---- the happy path ------------------------------------------------------------------------------


def test_a_valid_artifact_verifies(artifact):
    """A complete, self-consistent artifact set verifies."""
    result = verify_artifact(artifact_path=artifact)
    assert result.ok is True
    assert result.expected_sha256 == result.actual_sha256 == _digest()
    assert result.manifest.source_database == "asala_backup_test"


def test_the_verification_result_reports_the_sidecar_digest(artifact):
    """The result's expected digest is the sidecar's digest."""
    result = verify_artifact(artifact_path=artifact)
    sidecar_digest, _name = read_checksum(
        artifact.parent / (ARTIFACT_NAME + ".sha256")
    )
    assert result.expected_sha256 == sidecar_digest


# ---- H2: the sidecar ----------------------------------------------------------------------------


def test_a_missing_sidecar_is_refused(artifact):
    """An artifact with no checksum file is not a backup."""
    (artifact.parent / (ARTIFACT_NAME + ".sha256")).unlink()
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "checksum file does not exist" in str(info.value)


def test_an_empty_sidecar_is_refused(artifact):
    sidecar = artifact.parent / (ARTIFACT_NAME + ".sha256")
    sidecar.write_text("", encoding="utf-8")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "checksum file is not usable" in str(info.value)


def test_a_malformed_sidecar_is_refused(artifact):
    """A sidecar that is not '<digest>  <name>' is refused."""
    sidecar = artifact.parent / (ARTIFACT_NAME + ".sha256")
    sidecar.write_text("not a checksum at all\n", encoding="utf-8")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "checksum file is not usable" in str(info.value)


def test_a_sidecar_with_a_short_digest_is_refused(artifact):
    sidecar = artifact.parent / (ARTIFACT_NAME + ".sha256")
    sidecar.write_text("abc123  " + ARTIFACT_NAME + "\n", encoding="utf-8")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "SHA-256 digest" in str(info.value)


def test_a_sidecar_with_a_non_hex_digest_is_refused(artifact):
    sidecar = artifact.parent / (ARTIFACT_NAME + ".sha256")
    sidecar.write_text("z" * 64 + "  " + ARTIFACT_NAME + "\n", encoding="utf-8")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "SHA-256 digest" in str(info.value)


def test_a_sidecar_with_two_lines_is_refused(artifact):
    """Two lines are ambiguous, so the sidecar is refused."""
    sidecar = artifact.parent / (ARTIFACT_NAME + ".sha256")
    sidecar.write_text(
        _digest() + "  " + ARTIFACT_NAME + "\n" + _digest() + "  other.age\n",
        encoding="utf-8",
    )
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "exactly one line" in str(info.value)


def test_a_sidecar_naming_another_artifact_is_refused(artifact):
    """A sidecar that names a different file is refused."""
    sidecar = artifact.parent / (ARTIFACT_NAME + ".sha256")
    sidecar.write_text(_digest() + "  some-other-file.age\n", encoding="utf-8")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "names a different artifact" in str(info.value)


def test_a_sidecar_naming_a_path_is_refused(artifact):
    """A sidecar that names a path is refused, not resolved."""
    sidecar = artifact.parent / (ARTIFACT_NAME + ".sha256")
    sidecar.write_text(_digest() + "  ../../etc/passwd\n", encoding="utf-8")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "names a path" in str(info.value)


def test_a_sidecar_naming_a_windows_path_is_refused(artifact):
    sidecar = artifact.parent / (ARTIFACT_NAME + ".sha256")
    sidecar.write_text(
        _digest() + "  C:\\Windows\\System32\\drivers\\etc\\hosts\n", encoding="utf-8"
    )
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "names a path" in str(info.value)


def test_a_sidecar_naming_a_parent_directory_is_refused(artifact):
    sidecar = artifact.parent / (ARTIFACT_NAME + ".sha256")
    sidecar.write_text(_digest() + "  ..\n", encoding="utf-8")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "does not name a file" in str(info.value)


def test_an_incorrect_checksum_is_refused(artifact):
    """The sidecar's digest must be the digest of the artifact's bytes."""
    sidecar = artifact.parent / (ARTIFACT_NAME + ".sha256")
    sidecar.write_text("b" * 64 + "  " + ARTIFACT_NAME + "\n", encoding="utf-8")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "does not match its checksum file" in str(info.value)


def test_a_modified_artifact_is_refused_even_when_the_manifest_agrees(artifact):
    """The sidecar is authoritative, so a manifest cannot excuse a change.

    The manifest still records the original digest, and it matches the
    sidecar. But the bytes on disk changed, so the sidecar's digest no
    longer matches the file and the artifact is refused.
    """
    artifact.write_bytes(PAYLOAD + b"tampered")

    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "does not match its checksum file" in str(info.value)


def test_a_manifest_cannot_launder_a_bad_artifact(artifact):
    """A manifest whose digest matches the tampered file is still refused.

    This is the important case: an attacker who can edit the manifest but
    not the sidecar still cannot make a tampered artifact verify. The
    sidecar is checked against the bytes first.
    """
    tampered = PAYLOAD + b"tampered"
    artifact.write_bytes(tampered)

    # The manifest is rewritten to agree with the tampered bytes.
    _rewrite_manifest(artifact, artifact_sha256=hashlib.sha256(tampered).hexdigest())
    # But the sidecar still holds the digest of the original bytes.
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "does not match its checksum file" in str(info.value)


def test_a_manifest_that_disagrees_with_the_sidecar_is_refused(artifact):
    """The manifest's digest and the sidecar's digest must agree."""
    _rewrite_manifest(artifact, artifact_sha256="c" * 64)
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "does not match the" in str(info.value)


def test_a_missing_manifest_is_refused(artifact):
    (artifact.parent / (ARTIFACT_NAME + ".meta.json")).unlink()
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "manifest file does not exist" in str(info.value)


# ---- H3: the manifest fields ----------------------------------------------------------------------


def test_a_missing_required_field_is_refused(artifact):
    """Every documented field is required."""
    _rewrite_manifest(artifact, source_database=_MISSING)
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "missing the field" in str(info.value)


@pytest.mark.parametrize(
    "field",
    [
        "created_at_utc",
        "source_host",
        "source_database",
        "pg_dump_version",
        "dump_format",
        "dump_size_bytes",
        "artifact_size_bytes",
        "artifact_sha256",
        "age_recipient",
        "dump_completed",
        "upload_verified",
    ],
)
def test_every_documented_field_is_required(artifact, field):
    """Each documented field, on its own, is required."""
    _rewrite_manifest(artifact, **{field: _MISSING})
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "missing the field" in str(info.value)


def test_the_schema_version_is_required(artifact):
    """A manifest with no version is refused.

    The version is checked before the other fields, because a manifest with
    no version does not say which rules apply to it.
    """
    _rewrite_manifest(artifact, schema_version=_MISSING)
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not the supported version" in str(info.value)


def test_an_unknown_field_is_refused(artifact):
    """An unknown field could be a required field under a newer schema."""
    _rewrite_manifest(artifact, some_future_field="something")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "unknown field" in str(info.value)


def test_an_unsupported_manifest_version_is_refused(artifact):
    _rewrite_manifest(artifact, schema_version=99)
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not the supported version" in str(info.value)


def test_a_manifest_that_is_not_json_is_refused(artifact):
    (artifact.parent / (ARTIFACT_NAME + ".meta.json")).write_text(
        "not json at all", encoding="utf-8"
    )
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not valid JSON" in str(info.value)


def test_a_manifest_that_is_not_an_object_is_refused(artifact):
    (artifact.parent / (ARTIFACT_NAME + ".meta.json")).write_text(
        "[1, 2, 3]", encoding="utf-8"
    )
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not a JSON object" in str(info.value)


def test_a_non_integer_schema_version_is_refused(artifact):
    _rewrite_manifest(artifact, schema_version="1")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not the supported version" in str(info.value)


def test_a_string_where_an_integer_belongs_is_refused(artifact):
    _rewrite_manifest(artifact, artifact_size_bytes="100")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not an integer" in str(info.value)


def test_a_boolean_where_an_integer_belongs_is_refused(artifact):
    """A boolean is not an integer here, even though Python says otherwise."""
    _rewrite_manifest(artifact, dump_size_bytes=True)
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not an integer" in str(info.value)


def test_a_negative_size_is_refused(artifact):
    _rewrite_manifest(artifact, artifact_size_bytes=-1)
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "negative" in str(info.value)


def test_an_integer_where_a_string_belongs_is_refused(artifact):
    _rewrite_manifest(artifact, source_database=42)
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not a string" in str(info.value)


def test_a_non_boolean_flag_is_refused(artifact):
    _rewrite_manifest(artifact, dump_completed="yes")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not a boolean" in str(info.value)


def test_a_malformed_timestamp_is_refused(artifact):
    _rewrite_manifest(artifact, created_at_utc="the first of January")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not a UTC timestamp" in str(info.value)


def test_a_local_timestamp_is_refused(artifact):
    """The field says UTC, so a local offset is refused."""
    _rewrite_manifest(artifact, created_at_utc="2026-01-01T00:00:00+06:00")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not a UTC timestamp" in str(info.value)


def test_an_empty_source_host_is_refused(artifact):
    _rewrite_manifest(artifact, source_host="   ")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "'source_host' is empty" in str(info.value)


def test_an_empty_source_database_is_refused(artifact):
    _rewrite_manifest(artifact, source_database="")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "'source_database' is empty" in str(info.value)


def test_an_empty_pg_dump_version_is_refused(artifact):
    _rewrite_manifest(artifact, pg_dump_version="")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "'pg_dump_version' is empty" in str(info.value)


def test_a_wrong_dump_format_is_refused(artifact):
    """The documentation says `dump_format` is asserted at restore."""
    _rewrite_manifest(artifact, dump_format="plain")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "Only 'custom' can be restored" in str(info.value)


def test_a_malformed_artifact_digest_is_refused(artifact):
    _rewrite_manifest(artifact, artifact_sha256="not-a-digest")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not a lower case SHA-256 digest" in str(info.value)


def test_an_upper_case_artifact_digest_is_refused(artifact):
    _rewrite_manifest(artifact, artifact_sha256=_digest().upper())
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "not a lower case SHA-256 digest" in str(info.value)


def test_an_empty_age_recipient_is_refused(artifact):
    _rewrite_manifest(artifact, age_recipient="")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "'age_recipient' is empty" in str(info.value)


def test_an_incomplete_dump_is_refused(artifact):
    """`dump_completed` false means a truncated dump, which is never usable."""
    _rewrite_manifest(artifact, dump_completed=False)
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "did not complete" in str(info.value)


def test_a_wrong_artifact_size_is_refused(artifact):
    _rewrite_manifest(artifact, artifact_size_bytes=999999)
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "does not match the artifact" in str(info.value)


def test_a_manifest_with_a_different_timestamp_is_refused(artifact):
    """The manifest must describe the artifact it sits beside."""
    _rewrite_manifest(artifact, created_at_utc="2026-05-05T05:05:05+00:00")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    assert "does not match" in str(info.value)


def test_an_artifact_with_a_name_this_tool_did_not_produce_is_refused(tmp_path):
    """A file that is not an `asala-...age` artifact is refused."""
    directory = tmp_path / "artifacts"
    directory.mkdir()
    path = directory / "something-else.age"
    path.write_bytes(PAYLOAD)
    write_checksum(directory / "something-else.age.sha256", path, _digest())
    _manifest().write(directory / "something-else.age.meta.json")

    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=path)
    assert "not one this tool produced" in str(info.value)


def test_an_artifact_with_a_malformed_timestamp_in_its_name_is_refused(tmp_path):
    directory = tmp_path / "artifacts"
    directory.mkdir()
    path = directory / "asala-not-a-timestamp.age"
    path.write_bytes(PAYLOAD)
    write_checksum(directory / "asala-not-a-timestamp.age.sha256", path, _digest())
    _manifest().write(directory / "asala-not-a-timestamp.age.meta.json")

    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=path)
    assert "UTC timestamp" in str(info.value)


# ---- no secret leaks ----------------------------------------------------------------------------


def test_no_refusal_message_carries_a_secret(artifact):
    """A refusal names the problem, not the contents."""
    sidecar = artifact.parent / (ARTIFACT_NAME + ".sha256")
    sidecar.write_text("b" * 64 + "  " + ARTIFACT_NAME + "\n", encoding="utf-8")
    with pytest.raises(BackupError) as info:
        verify_artifact(artifact_path=artifact)
    message = str(info.value)
    assert "postgresql://" not in message
    assert "password" not in message.lower()


# ---- the manifest object on its own ---------------------------------------------------------------


def test_the_manifest_validates_itself():
    """A valid manifest passes its own validation."""
    _manifest().validate()


@pytest.mark.parametrize(
    "overrides",
    [
        {"dump_format": "plain"},
        {"dump_completed": False},
        {"artifact_sha256": "nope"},
        {"created_at_utc": "not a time"},
        {"source_host": ""},
        {"artifact_size_bytes": -5},
        {"artifact_size_bytes": "x"},
        {"dump_completed": "x"},
    ],
)
def test_the_manifest_refuses_bad_values(overrides):
    with pytest.raises(ValueError):
        _manifest(**overrides).validate()


def test_from_json_refuses_an_unknown_field():
    data = json.loads(_manifest().to_json())
    data["future_field"] = 1
    with pytest.raises(ValueError) as info:
        BackupManifest.from_json(json.dumps(data))
    assert "unknown field" in str(info.value)


def test_from_json_refuses_a_missing_field():
    data = json.loads(_manifest().to_json())
    data.pop("age_recipient")
    with pytest.raises(ValueError) as info:
        BackupManifest.from_json(json.dumps(data))
    assert "missing the field" in str(info.value)


# ---- the workflow still works ---------------------------------------------------------------------


@pytest.mark.pg
def test_the_backup_verify_restore_round_trip_still_works():
    """The whole workflow is unchanged, end to end, against a real database."""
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

    from conftest import age_or_skip, age_recipient_or_skip

    age = age_or_skip()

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

    workdir = Path(tempfile.mkdtemp(prefix="asala-h2h3-workflow-"))
    try:
        key_file = workdir / "identity.txt"
        recipient = age_recipient_or_skip(age, key_file)

        engine = create_engine(make_url(raw))
        with engine.connect() as connection:
            connection.execute(text("CREATE TABLE IF NOT EXISTS backup_probe (id int)"))
            connection.execute(text("DELETE FROM backup_probe"))
            connection.execute(text("INSERT INTO backup_probe (id) VALUES (1), (2), (3)"))
            connection.commit()
        engine.dispose()

        target_name = f"{parsed.database}_h2h3_{os.getpid()}"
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

            # The artifact verifies.
            verification = verify_artifact(artifact_path=artifact.artifact_path)
            assert verification.ok is True

            # And it restores into a disposable target.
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
        shutil.rmtree(workdir, ignore_errors=True)
