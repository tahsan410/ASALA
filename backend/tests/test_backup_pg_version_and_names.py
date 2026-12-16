"""The dump/restore version check, and the artifact filename pattern.

**H3.** A dump taken by one `pg_dump` can only be restored by a `pg_restore`
from the same version or newer. `docs/BACKUP_OPERATIONS.md` section 8 lists
that as a restore prerequisite, and section 6 says the manifest's
`pg_dump_version` is "the check that prevents a version mismatch at restore
time". These tests prove the check actually runs, and that it is never
silently skipped.

**M1.** The artifact name pattern must match the name the backup actually
produces: `asala-<timestamp>.age`. These tests prove the pattern accepts
the real names and refuses everything else.

These tests need no database.
"""
import hashlib
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.backup.manifest import (
    ARTIFACT_EXTENSION,
    ARTIFACT_NAME_PATTERN,
    TIMESTAMP_PATTERN,
    artifact_paths,
    artifact_stem,
    artifact_timestamp,
    is_artifact_name,
)
from app.backup.pgversion import (
    ClientVersion,
    VersionError,
    check_restore_compatible,
    parse_version,
    tool_version,
)
from app.backup.pipeline import BackupError, _check_version_compatibility
from app.backup.tools import ToolPaths

#: A moment, used to build the real artifact names.
MOMENT = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)


def _valid_manifest(**overrides):
    """A valid manifest, with the given fields replaced.

    The calendar tests need a manifest that is valid in every respect except
    the field they are changing, so the refusal they see is the one they are
    testing and not some other rule.
    """
    from app.backup.manifest import BackupManifest

    values = {
        "schema_version": 1,
        "created_at_utc": "2026-01-01T00:00:00+00:00",
        "source_host": "127.0.0.1",
        "source_database": "asala_backup_test",
        "pg_dump_version": "pg_dump (PostgreSQL) 18.4",
        "dump_format": "custom",
        "dump_size_bytes": 9,
        "artifact_size_bytes": 9,
        "artifact_sha256": hashlib.sha256(b"artifact").hexdigest(),
        "age_recipient": "age1" + "q" * 58,
        "dump_completed": True,
        "upload_verified": False,
    }
    values.update(overrides)
    return BackupManifest(**values)


# ---- the version parser ---------------------------------------------------------------------------


# ---- the version parser ---------------------------------------------------------------------------


def test_a_standard_version_string_is_parsed():
    version = parse_version("pg_restore (PostgreSQL) 18.4")
    assert version.numbers == (18, 4)
    assert version.text == "18.4"


def test_a_dump_version_string_is_parsed():
    version = parse_version("pg_dump (PostgreSQL) 18.4")
    assert version.numbers == (18, 4)


def test_a_two_part_version_is_parsed():
    assert parse_version("pg_dump (PostgreSQL) 16.2").numbers == (16, 2)


def test_a_three_part_version_is_parsed():
    assert parse_version("pg_dump (PostgreSQL) 9.6.24").numbers == (9, 6, 24)


def test_a_distribution_suffix_is_ignored():
    """The packaging is not the archive format."""
    version = parse_version("pg_dump (PostgreSQL) 16.2 (Debian 16.2-1.pgdg120+1)")
    assert version.numbers == (16, 2)


def test_a_trailing_newline_is_ignored():
    assert parse_version("pg_restore (PostgreSQL) 18.4\n").numbers == (18, 4)


def test_a_warning_after_the_version_is_ignored():
    """Only the first line is the version."""
    version = parse_version("pg_restore (PostgreSQL) 18.4\nsome warning\n")
    assert version.numbers == (18, 4)


@pytest.mark.parametrize(
    "output",
    [
        "",
        "   ",
        "\n",
        "not a version at all",
        "PostgreSQL 18.4",
        "pg_dump 18.4",
        "pg_dump (PostgreSQL)",
        "pg_dump (PostgreSQL) ",
        "mysql Ver 8.0",
        "pg_dump (PostgreSQL) abc",
    ],
)
def test_a_malformed_version_output_is_refused(output):
    """An unparseable version is a refusal, never a pass."""
    with pytest.raises(VersionError):
        parse_version(output)


def test_a_missing_tool_version_is_refused():
    """A tool that cannot be started has no version."""
    with pytest.raises(VersionError):
        tool_version("this-program-does-not-exist-xyz")


def test_the_real_pg_restore_reports_a_version():
    """The installed `pg_restore` parses. Skipped when it is absent."""
    from conftest import postgres_tool_or_skip

    executable = postgres_tool_or_skip("pg_restore")
    version = tool_version(executable)
    assert version.numbers


# ---- the compatibility rule -----------------------------------------------------------------------


def test_the_same_version_is_compatible():
    check_restore_compatible(
        dump_version=parse_version("pg_dump (PostgreSQL) 18.4"),
        restore_version=parse_version("pg_restore (PostgreSQL) 18.4"),
    )


def test_a_newer_restore_version_is_compatible():
    """The documented rule is "the same as or newer"."""
    check_restore_compatible(
        dump_version=parse_version("pg_dump (PostgreSQL) 18.4"),
        restore_version=parse_version("pg_restore (PostgreSQL) 19.0"),
    )


def test_a_newer_patch_version_is_compatible():
    check_restore_compatible(
        dump_version=parse_version("pg_dump (PostgreSQL) 18.4"),
        restore_version=parse_version("pg_restore (PostgreSQL) 18.5"),
    )


def test_an_older_restore_version_is_incompatible():
    with pytest.raises(VersionError) as info:
        check_restore_compatible(
            dump_version=parse_version("pg_dump (PostgreSQL) 18.4"),
            restore_version=parse_version("pg_restore (PostgreSQL) 18.3"),
        )
    assert "older than" in str(info.value)


def test_an_older_major_version_is_incompatible():
    with pytest.raises(VersionError):
        check_restore_compatible(
            dump_version=parse_version("pg_dump (PostgreSQL) 17.2"),
            restore_version=parse_version("pg_restore (PostgreSQL) 16.2"),
        )


def test_the_version_comparison_is_numeric_not_textual():
    """`18.10` is newer than `18.4`, even though it sorts earlier as text."""
    newer = ClientVersion(numbers=(18, 10), raw="pg_restore (PostgreSQL) 18.10")
    older = ClientVersion(numbers=(18, 4), raw="pg_restore (PostgreSQL) 18.4")
    assert newer.is_same_or_newer_than(older)
    assert not older.is_same_or_newer_than(newer)


def test_a_missing_component_counts_as_zero():
    """`18` and `18.0` are the same version."""
    bare = ClientVersion(numbers=(18,), raw="pg_restore (PostgreSQL) 18")
    padded = ClientVersion(numbers=(18, 0), raw="pg_restore (PostgreSQL) 18.0")
    assert bare.is_same_or_newer_than(padded)
    assert padded.is_same_or_newer_than(bare)


def test_the_refusal_names_both_versions():
    with pytest.raises(VersionError) as info:
        check_restore_compatible(
            dump_version=parse_version("pg_dump (PostgreSQL) 18.4"),
            restore_version=parse_version("pg_restore (PostgreSQL) 17.0"),
        )
    message = str(info.value)
    assert "18.4" in message
    assert "17.0" in message


# ---- the check inside the pipeline -----------------------------------------------------------------


class _FakeManifest:
    """A manifest stand-in that carries only the version."""

    def __init__(self, pg_dump_version: str):
        self.pg_dump_version = pg_dump_version


def _tools(pg_restore: str) -> ToolPaths:
    return ToolPaths(pg_dump="pg_dump", pg_restore=pg_restore, age="age")


def test_the_check_accepts_a_matching_version(tmp_path):
    """The installed `pg_restore` matches its own `pg_dump`."""
    from conftest import postgres_tool_or_skip

    executable = postgres_tool_or_skip("pg_restore")
    local = tool_version(executable)
    _check_version_compatibility(
        _FakeManifest(f"pg_dump (PostgreSQL) {local.text}"), _tools(executable)
    )


def test_the_check_refuses_an_incompatible_version(tmp_path):
    """An older `pg_restore` is refused."""
    from conftest import postgres_tool_or_skip

    executable = postgres_tool_or_skip("pg_restore")
    local = tool_version(executable)
    # Claim the dump was taken by a version far newer than the local tool.
    with pytest.raises(BackupError) as info:
        _check_version_compatibility(
            _FakeManifest(f"pg_dump (PostgreSQL) {local.numbers[0] + 5}.0"),
            _tools(executable),
        )
    assert "older than" in str(info.value)


def test_the_check_refuses_a_malformed_manifest_version(tmp_path):
    """A version that cannot be read is a refusal, not a pass."""
    from conftest import postgres_tool_or_skip

    executable = postgres_tool_or_skip("pg_restore")
    with pytest.raises(BackupError) as info:
        _check_version_compatibility(
            _FakeManifest("not a version at all"), _tools(executable)
        )
    assert "could not be read" in str(info.value)


def test_the_check_refuses_a_missing_pg_restore(tmp_path):
    """A `pg_restore` that cannot be started has no version."""
    with pytest.raises(BackupError) as info:
        _check_version_compatibility(
            _FakeManifest("pg_dump (PostgreSQL) 18.4"),
            _tools(str(tmp_path / "no-such-pg-restore")),
        )
    assert "could not be determined" in str(info.value)


def test_the_refusal_carries_no_secret(tmp_path):
    """A refusal names the versions, never a credential."""
    from conftest import postgres_tool_or_skip

    executable = postgres_tool_or_skip("pg_restore")
    local = tool_version(executable)
    with pytest.raises(BackupError) as info:
        _check_version_compatibility(
            _FakeManifest(f"pg_dump (PostgreSQL) {local.numbers[0] + 5}.0"),
            _tools(executable),
        )
    message = str(info.value)
    assert "postgresql://" not in message
    assert "password" not in message.lower()


# ---- M1: the artifact filename pattern ---------------------------------------------------------------


def test_the_pattern_matches_the_name_the_tool_produces():
    """The pattern must match the real name. This is the M1 defect."""
    name = artifact_paths(Path("out"), MOMENT)["artifact"].name
    assert name == "asala-2026-01-01T000000Z.age"
    assert is_artifact_name(name) is True


@pytest.mark.parametrize(
    "name",
    [
        "asala-2026-01-01T000000Z.age",
        "asala-1999-12-31T235959Z.age",
        "asala-2026-12-20T031500Z.age",
    ],
)
def test_valid_artifact_names_are_accepted(name):
    assert is_artifact_name(name) is True
    assert ARTIFACT_NAME_PATTERN.match(name) is not None


@pytest.mark.parametrize(
    "name",
    [
        # A wrong extension.
        "asala-2026-01-01T000000Z.dump.age",
        "asala-2026-01-01T000000Z",
        "asala-2026-01-01T000000Z.age.age",
        "asala-2026-01-01T000000Z.txt",
        "asala-2026-01-01T000000Z.age.gz",
        # A malformed timestamp.
        "asala-2026-01-01T00000Z.age",
        "asala-2026-01-01T0000000Z.age",
        "asala-2026-01-01 000000Z.age",
        "asala-2026-01-01T00:00:00Z.age",
        "asala-20260101T000000Z.age",
        "asala-not-a-timestamp.age",
        "asala-.age",
        # A malformed name.
        "asala.age",
        "something-2026-01-01T000000Z.age",
        "ASALA-2026-01-01T000000Z.age",
        "asala-2026-01-01T000000Z.age.txt",
        "asala-2026-01-01T000000Z.age.sha256",
        "asala-2026-01-01T000000Z.age.meta.json",
        "prefixasala-2026-01-01T000000Z.age",
        "asala-2026-01-01T000000Z.age ",
        "",
        # An impossible DATE. The shape is right; the calendar is not.
        "asala-2026-13-01T000000Z.age",
        "asala-2026-00-01T000000Z.age",
        "asala-2026-01-00T000000Z.age",
        "asala-2026-01-32T000000Z.age",
        "asala-2026-01-45T000000Z.age",
        "asala-2026-04-31T000000Z.age",
        "asala-2026-02-30T000000Z.age",
        # February 29th only exists in a leap year.
        "asala-2026-02-29T000000Z.age",
        "asala-2025-02-29T000000Z.age",
        # An impossible TIME.
        "asala-2026-01-01T250000Z.age",
        "asala-2026-01-01T990000Z.age",
        "asala-2026-01-01T006000Z.age",
        "asala-2026-01-01T000060Z.age",
        "asala-2026-01-01T0000000Z.age",
    ],
)
def test_invalid_artifact_names_are_refused(name):
    assert is_artifact_name(name) is False
    assert artifact_timestamp(name) is None


def test_the_timestamp_pattern_agrees_with_the_name_pattern():
    """The two must never drift apart."""
    for name in (
        "asala-2026-01-01T000000Z.age",
        "asala-1999-12-31T235959Z.age",
    ):
        stamp = artifact_timestamp(name)
        assert stamp is not None
        assert TIMESTAMP_PATTERN.match(stamp) is not None


def test_the_timestamp_helper_returns_the_stamp():
    assert artifact_timestamp("asala-2026-01-01T000000Z.age") == "2026-01-01T000000Z"


def test_the_stem_and_the_pattern_agree():
    """`artifact_stem` and the pattern are one contract."""
    stem = artifact_stem(MOMENT)
    assert stem == "asala-2026-01-01T000000Z"
    assert is_artifact_name(stem + ARTIFACT_EXTENSION) is True


def test_the_artifact_paths_use_the_extension_constant():
    paths = artifact_paths(Path("out"), MOMENT)
    assert paths["artifact"].name == "asala-2026-01-01T000000Z" + ARTIFACT_EXTENSION
    assert paths["checksum"].name == paths["artifact"].name + ".sha256"
    assert paths["manifest"].name == paths["artifact"].name + ".meta.json"


def test_a_sidecar_is_not_an_artifact():
    """The sidecars live beside the artifact, and are not artifacts."""
    paths = artifact_paths(Path("out"), MOMENT)
    assert is_artifact_name(paths["artifact"].name) is True
    assert is_artifact_name(paths["checksum"].name) is False
    assert is_artifact_name(paths["manifest"].name) is False


# ---- the calendar, not just the shape --------------------------------------------------------------
#
# A regex can say that `2026-13-45T999999Z` looks like a timestamp. The
# calendar says otherwise. These tests prove that the timestamp is a REAL
# moment, in the artifact name and in the manifest alike, and that the two
# use the same rule.


@pytest.mark.parametrize(
    "stamp",
    [
        # A real moment.
        "2026-01-01T000000Z",
        "2024-02-29T120000Z",
        "2000-02-29T235959Z",
        "2026-12-31T235959Z",
        "2026-06-30T120000Z",
    ],
)
def test_a_real_moment_is_accepted(stamp):
    """A real UTC moment is a valid artifact timestamp."""
    assert is_artifact_name(f"asala-{stamp}.age") is True
    assert artifact_timestamp(f"asala-{stamp}.age") == stamp


@pytest.mark.parametrize(
    "stamp",
    [
        # A month that does not exist.
        "2026-13-01T000000Z",
        "2026-00-01T000000Z",
        # A day that does not exist.
        "2026-01-00T000000Z",
        "2026-01-32T000000Z",
        "2026-01-45T000000Z",
        "2026-04-31T000000Z",
        "2026-02-30T000000Z",
        # February 29th only exists in a leap year.
        "2026-02-29T000000Z",
        "2025-02-29T000000Z",
        "1900-02-29T000000Z",
        # An hour, minute or second that does not exist.
        "2026-01-01T250000Z",
        "2026-01-01T990000Z",
        "2026-01-01T006000Z",
        "2026-01-01T000060Z",
    ],
)
def test_an_impossible_moment_is_refused(stamp):
    """A well-shaped but impossible moment is not an artifact timestamp."""
    assert is_artifact_name(f"asala-{stamp}.age") is False
    assert artifact_timestamp(f"asala-{stamp}.age") is None


def test_the_timestamp_parser_refuses_an_impossible_moment():
    """The parser itself refuses, rather than returning something."""
    from app.backup.manifest import parse_artifact_timestamp

    with pytest.raises(ValueError):
        parse_artifact_timestamp("2026-13-45T999999Z")


def test_the_timestamp_parser_returns_the_real_moment():
    """The parser returns the moment the stamp names."""
    from datetime import timezone

    from app.backup.manifest import parse_artifact_timestamp

    moment = parse_artifact_timestamp("2026-12-20T031500Z")
    assert moment.year == 2026
    assert moment.month == 12
    assert moment.day == 20
    assert moment.hour == 3
    assert moment.minute == 15
    assert moment.second == 0
    assert moment.tzinfo == timezone.utc


def test_the_created_at_parser_refuses_an_impossible_moment():
    """The manifest's timestamp is held to the same calendar rule."""
    from app.backup.manifest import parse_created_at

    with pytest.raises(ValueError):
        parse_created_at("2026-13-45T99:99:99+00:00")
    with pytest.raises(ValueError):
        parse_created_at("2026-02-30T00:00:00+00:00")


def test_the_created_at_parser_accepts_a_real_moment():
    """A real moment in the documented format is accepted."""
    from app.backup.manifest import parse_created_at

    moment = parse_created_at("2026-12-20T03:15:00+00:00")
    assert (moment.year, moment.month, moment.day) == (2026, 12, 20)
    assert (moment.hour, moment.minute, moment.second) == (3, 15, 0)


def test_the_manifest_refuses_an_impossible_created_at():
    """A manifest carrying an impossible moment is refused."""
    from dataclasses import replace

    from app.backup.manifest import BackupManifest

    manifest = replace(_valid_manifest(), created_at_utc="2026-13-45T99:99:99+00:00")

    with pytest.raises(ValueError) as info:
        manifest.validate()

    assert "created_at_utc" in str(info.value)


def test_the_pipeline_refuses_an_impossible_artifact_timestamp(tmp_path):
    """The pipeline's name check refuses an impossible moment."""
    from app.backup.pipeline import _check_manifest_names_artifact

    with pytest.raises(BackupError) as info:
        _check_manifest_names_artifact(
            _valid_manifest(),
            tmp_path / "asala-2026-13-45T999999Z.age",
        )
    assert "not one this tool produced" in str(info.value)


def test_the_artifact_name_and_the_manifest_use_the_same_calendar_rule():
    """The two sides cannot disagree about what a real moment is.

    The artifact name and the manifest's `created_at_utc` describe the same
    moment in two formats. Both are parsed by the same rule, so a name that
    is refused is refused for the same reason in both places.
    """
    from app.backup.manifest import parse_artifact_timestamp, parse_created_at

    # A real moment, in both formats, is accepted by both parsers.
    parse_artifact_timestamp("2026-12-20T031500Z")
    parse_created_at("2026-12-20T03:15:00+00:00")

    # An impossible moment is refused by both.
    with pytest.raises(ValueError):
        parse_artifact_timestamp("2026-02-30T031500Z")
    with pytest.raises(ValueError):
        parse_created_at("2026-02-30T03:15:00+00:00")


# ---- the pipeline uses the shared pattern -------------------------------------------------------------


def test_the_pipeline_refuses_a_foreign_artifact_name(tmp_path):
    """The pipeline's name check uses the shared pattern."""
    from app.backup.pipeline import _check_manifest_names_artifact

    with pytest.raises(BackupError) as info:
        _check_manifest_names_artifact(
            _FakeManifest("pg_dump (PostgreSQL) 18.4"),
            tmp_path / "something-else.age",
        )
    assert "not one this tool produced" in str(info.value)


def test_the_pipeline_refuses_a_dump_age_name(tmp_path):
    """The old `.dump.age` form is not what this tool produces."""
    from app.backup.pipeline import _check_manifest_names_artifact

    with pytest.raises(BackupError):
        _check_manifest_names_artifact(
            _FakeManifest("pg_dump (PostgreSQL) 18.4"),
            tmp_path / "asala-2026-01-01T000000Z.dump.age",
        )


# ---- end to end: the check really blocks a restore -----------------------------------------------


@pytest.mark.pg
def test_an_incompatible_version_blocks_the_restore_before_pg_restore_runs(
    monkeypatch, tmp_path
):
    """The version check runs before the restore command, and refuses.

    The manifest is rewritten to claim a `pg_dump` version far newer than
    the local `pg_restore`. The restore must be refused, and `pg_restore`
    must never be run.
    """
    import json

    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    from app.backup.pipeline import create_backup, restore_backup
    from app.backup.pgversion import tool_version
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

    workdir = Path(tempfile.mkdtemp(prefix="asala-version-workflow-"))
    try:
        key_file = workdir / "identity.txt"
        recipient = age_recipient_or_skip(age, key_file)

        engine = create_engine(make_url(raw))
        with engine.connect() as connection:
            connection.execute(text("CREATE TABLE IF NOT EXISTS backup_probe (id int)"))
            connection.execute(text("DELETE FROM backup_probe"))
            connection.execute(text("INSERT INTO backup_probe (id) VALUES (1)"))
            connection.commit()
        engine.dispose()

        artifact = create_backup(
            url=raw,
            allowed_databases=parsed.database,
            allowed_hosts="localhost,127.0.0.1,::1",
            recipient=recipient,
            output_dir=workdir / "artifacts",
            tools=tools,
        )

        # Claim the dump was taken by a much newer pg_dump.
        local = tool_version(tools.pg_restore)
        manifest_path = artifact.manifest_path
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        data["pg_dump_version"] = f"pg_dump (PostgreSQL) {local.numbers[0] + 5}.0"
        manifest_path.write_text(
            json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

        # Any real pg_restore invocation is a loud failure.
        from app.backup import pipeline as pipeline_module

        real_run = pipeline_module.subprocess.run
        ran: list[list[str]] = []

        def spy(cmd, *args, **kwargs):
            if isinstance(cmd, (list, tuple)) and cmd and "pg_restore" in str(cmd[0]):
                if "--version" not in [str(part) for part in cmd[1:]]:
                    ran.append(list(cmd))
                    raise AssertionError(
                        "pg_restore was run even though the versions are incompatible."
                    )
            return real_run(cmd, *args, **kwargs)

        monkeypatch.setattr(pipeline_module.subprocess, "run", spy)

        target_name = f"{parsed.database}_ver_{os.getpid()}"
        admin = create_engine(make_url(raw), isolation_level="AUTOCOMMIT")
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{target_name}"'))
            connection.execute(text(f'CREATE DATABASE "{target_name}"'))
        admin.dispose()

        try:
            with pytest.raises(BackupError) as info:
                restore_backup(
                    artifact_path=artifact.artifact_path,
                    checksum_path=artifact.checksum_path,
                    manifest_path=artifact.manifest_path,
                    target_url=raw.rsplit("/", 1)[0] + "/" + target_name,
                    identity_path=key_file,
                    tools=tools,
                    allowed_databases=target_name,
                    allowed_hosts="localhost,127.0.0.1,::1",
                )
            assert "older than" in str(info.value)
            assert ran == [], "pg_restore was run despite the version mismatch"
        finally:
            admin = create_engine(make_url(raw), isolation_level="AUTOCOMMIT")
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{target_name}"'))
            admin.dispose()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)



def test_a_manifest_sidecar_with_an_impossible_moment_is_refused():
    """The sidecar is refused on the way in, not only by `validate`.

    A manifest read from disk goes through `from_json`, which is the path a
    restore actually takes. The calendar rule must apply there too, or a
    hand-edited sidecar would slip past.
    """
    import json

    from app.backup.manifest import BackupManifest

    payload = json.loads(_valid_manifest().to_json())
    payload["created_at_utc"] = "2026-02-30T03:15:00+00:00"

    with pytest.raises(ValueError) as info:
        BackupManifest.from_json(json.dumps(payload))

    assert "created_at_utc" in str(info.value)
