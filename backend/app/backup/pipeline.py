"""Create, verify and restore a backup artifact. LOCAL-ONLY.

This is the Phase 1 implementation of the pipeline described in
`docs/BACKUP_OPERATIONS.md`:

    pg_dump --format=custom -> age encryption -> SHA-256 + manifest

There is **no Dropbox upload and no GitHub Actions workflow** in this phase.
The artifact stays in a local directory.

**The plaintext dump never leaves the machine.** Between `pg_dump` and the
age encryption it exists as a plaintext file, so it is written to a
temporary directory, used once, and deleted in a `finally` block - including
when the encryption fails. A failed backup never leaves plaintext customer
data on disk.

**Every target is checked twice.** The guard refuses the target before a
connection is opened, and the live `current_database()` is verified again
before the dump starts. See `app.backup.guard`.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, text

from app.backup.crypto import AgeError, decrypt_file, encrypt_file
from app.backup.guard import (
    BackupTarget,
    BackupTargetRefused,
    resolve_backup_target,
    verify_connected_database,
)
from app.backup.manifest import (
    BackupManifest,
    DUMP_FORMAT,
    artifact_paths,
    sha256_file,
    utc_now,
    write_checksum,
)
from app.backup.pgconn import connection_arguments
from app.backup.securetemp import private_directory, remove_quietly
from app.backup.tools import ExecutableMissing, ToolPaths, merged_environment


class BackupError(RuntimeError):
    """The backup could not be created, verified or restored.

    The message never contains a URL, a password, a key or a customer detail.
    """


class RestoreTargetError(BackupError):
    """The restore target is not usable.

    Raised when the target database does not exist, or already exists and
    holds data. A restore replaces the contents of its target, so a target
    that is not empty is refused rather than overwritten.

    It is also raised when the target fails the same allow-list gate a backup
    source must pass. A restore WRITES to its target, so an unlisted, remote
    or pooled target is refused before anything is written.
    """


@dataclass(frozen=True)
class BackupResult:
    """What one backup produced.

    Every field is safe to print. The artifact path is a local path with no
    secret in it, and the recipient is a public key.
    """

    artifact_path: Path
    checksum_path: Path
    manifest_path: Path
    timestamp: datetime
    dump_size_bytes: int
    artifact_size_bytes: int
    artifact_sha256: str
    source_host: str
    source_database: str

    def summary(self) -> str:
        """One line, safe to print."""
        return (
            f"status=ok artifact={self.artifact_path.name} "
            f"dump_bytes={self.dump_size_bytes} artifact_bytes={self.artifact_size_bytes} "
            f"source={self.source_host}/{self.source_database}"
        )


def _run_pg_dump(
    *,
    tools: ToolPaths,
    dbname: str,
    env: dict[str, str] | None,
    output_path: Path,
) -> None:
    """Run pg_dump in custom format.

    `--no-owner` and `--no-acl` keep the dump free of role references, so it
    can be restored into a disposable database that does not have the
    original roles. The dump is written to a file, never to stdout, so it
    can never end up in a log.

    **`dbname` must not carry a password.** The connection string goes on the
    command line, and on Linux and macOS every local account can read the
    process table while the command runs. The password is moved into a
    `.pgpass` file and libpq reads it from there; `env` carries the path to
    that file. See `app.backup.pgconn`.
    """
    cmd = [
        tools.pg_dump,
        "--format=custom",
        "--no-owner",
        "--no-acl",
        "--file",
        str(output_path),
        "--dbname",
        dbname,
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            env=env if env is not None else merged_environment(extra=None),
        )
    except OSError as exc:
        raise BackupError("Refused: 'pg_dump' could not be started.") from exc

    if result.returncode != 0:
        # pg_dump's own message can contain the connection string, so it is
        # not included. The exit code is enough to act on.
        raise BackupError(
            f"'pg_dump' failed with exit code {result.returncode}. "
            "The tool's own message is not shown, because it can contain the connection string."
        )


def _pg_dump_version(tools: ToolPaths) -> str:
    """The `pg_dump --version` string, for the manifest."""
    try:
        result = subprocess.run(
            [tools.pg_dump, "--version"], capture_output=True, text=True, check=False
        )
    except OSError as exc:
        raise BackupError("Refused: 'pg_dump' could not be started.") from exc
    if result.returncode != 0:
        raise BackupError("Refused: 'pg_dump --version' failed.")
    return result.stdout.strip()


def _check_version_compatibility(manifest: BackupManifest, tools: ToolPaths) -> None:
    """Refuse a restore whose local `pg_restore` is too old for the dump.

    The documented policy is "the same version or newer". The manifest
    records the `pg_dump` that took the backup; this compares it with the
    `pg_restore` that will read it.

    The check is never skipped. If the local version cannot be obtained, or
    the manifest's recorded version cannot be parsed, the restore is refused
    rather than attempted on a guess.

    Raises `BackupError` with a message that names the two versions. A
    version is not a secret, and no URL, password or key is ever included.
    """
    from app.backup.pgversion import (
        VersionError,
        check_restore_compatible,
        parse_version,
        tool_version,
    )

    try:
        dump_version = parse_version(manifest.pg_dump_version)
    except VersionError as exc:
        raise BackupError(
            "Refused: the 'pg_dump' version recorded in the manifest could not be "
            f"read, so the restore cannot be checked for compatibility. {exc}"
        ) from exc

    try:
        restore_version = tool_version(tools.pg_restore)
    except VersionError as exc:
        raise BackupError(
            "Refused: the local 'pg_restore' version could not be determined, so "
            f"the restore cannot be checked for compatibility. {exc}"
        ) from exc

    try:
        check_restore_compatible(
            dump_version=dump_version, restore_version=restore_version
        )
    except VersionError as exc:
        raise BackupError(f"Refused: {exc}") from exc


def _connect_and_verify(target: BackupTarget):
    """Open a connection and prove the database is the configured one.

    The connection is opened only after the guard has already refused
    everything it should. This is the second check.
    """
    engine = create_engine(target.url)
    try:
        with engine.connect() as connection:
            verify_connected_database(connection, target.database)
    except BackupTargetRefused:
        engine.dispose()
        raise
    except Exception as exc:
        engine.dispose()
        raise BackupError(
            "Refused: the database could not be reached. "
            "The tool's own message is not shown, because it can contain the connection string."
        ) from exc
    return engine


def create_backup(
    *,
    url: str,
    allowed_databases: str,
    allowed_hosts: str,
    recipient: str,
    output_dir: Path,
    tools: ToolPaths,
    timestamp: datetime | None = None,
) -> BackupResult:
    """Create one encrypted, checksummed backup artifact in `output_dir`.

    The order is deliberate and it is the order of the pipeline in
    `docs/BACKUP_OPERATIONS.md`:

    1. The target is checked by the guard, before anything connects.
    2. The live database identity is verified.
    3. The dump is written to a temporary directory.
    4. The dump is encrypted to the recipient.
    5. The plaintext dump is deleted - always, even on failure.
    6. The checksum and the manifest are written.
    """
    from sqlalchemy.engine import make_url

    try:
        parsed = make_url(url)
    except Exception as exc:
        raise BackupTargetRefused("Refused: the backup URL could not be parsed.") from exc

    target = resolve_backup_target(
        url=parsed,
        allowed_databases=allowed_databases,
        allowed_hosts=allowed_hosts,
    )

    moment = timestamp or utc_now()
    paths = artifact_paths(output_dir, moment)

    engine = _connect_and_verify(target)
    try:
        # The plaintext dump lives here, and only here, until it is encrypted.
        # The directory is private to this user from the moment it exists, so
        # the dump is never readable by anyone else, not even for an instant.
        workdir = private_directory("asala-backup-")
        try:
            plain_dump = workdir / "dump.sql"
            # The password never reaches the command line. It is moved into a
            # credential file inside this private directory, and libpq reads
            # it from there. The file disappears with the directory.
            with connection_arguments(url=url, workdir=workdir) as plan:
                _run_pg_dump(
                    tools=tools,
                    dbname=plan.dbname,
                    env=merged_environment(extra=plan.env),
                    output_path=plain_dump,
                )

            if not plain_dump.is_file() or plain_dump.stat().st_size == 0:
                raise BackupError("Refused: the dump produced no file.")

            dump_size = plain_dump.stat().st_size

            encrypt_file(
                source=plain_dump,
                output=paths["artifact"],
                recipient=recipient,
                age_executable=tools.age,
            )
        finally:
            # The plaintext is deleted whether or not the encryption worked.
            remove_quietly(workdir)

        artifact_size = paths["artifact"].stat().st_size
        digest = sha256_file(paths["artifact"])

        write_checksum(paths["checksum"], paths["artifact"], digest)

        manifest = BackupManifest(
            schema_version=1,
            # The field says UTC, so it holds UTC. `astimezone(tz=None)`
            # would convert to the machine's local time, which would both
            # contradict the field name and stop matching the timestamp in
            # the artifact's name.
            created_at_utc=moment.astimezone(timezone.utc).isoformat(timespec="seconds"),
            source_host=target.host,
            source_database=target.database,
            pg_dump_version=_pg_dump_version(tools),
            dump_format=DUMP_FORMAT,
            dump_size_bytes=dump_size,
            artifact_size_bytes=artifact_size,
            artifact_sha256=digest,
            age_recipient=recipient.strip(),
            dump_completed=True,
            # There is no upload in this phase, so this is always False.
            upload_verified=False,
        )
        manifest.write(paths["manifest"])
    finally:
        engine.dispose()

    return BackupResult(
        artifact_path=paths["artifact"],
        checksum_path=paths["checksum"],
        manifest_path=paths["manifest"],
        timestamp=moment,
        dump_size_bytes=dump_size,
        artifact_size_bytes=artifact_size,
        artifact_sha256=digest,
        source_host=target.host,
        source_database=target.database,
    )


@dataclass(frozen=True)
class VerificationResult:
    """The outcome of verifying one artifact."""

    artifact_path: Path
    expected_sha256: str
    actual_sha256: str
    manifest: BackupManifest

    @property
    def ok(self) -> bool:
        return self.expected_sha256 == self.actual_sha256

    def summary(self) -> str:
        """One line, safe to print."""
        state = "ok" if self.ok else "failed"
        return (
            f"status={state} artifact={self.artifact_path.name} "
            f"sha256={self.actual_sha256}"
        )


def verify_artifact(
    *,
    artifact_path: Path,
    checksum_path: Path | None = None,
    manifest_path: Path | None = None,
) -> VerificationResult:
    """Verify an artifact against its checksum sidecar and its manifest.

    **The `.sha256` sidecar is the authoritative integrity record.** The
    sidecar's digest must be the SHA-256 of the artifact's exact bytes. The
    manifest's own copy of the digest is a second, independent check, and
    the two must agree with each other as well as with the file.

    The order matters. The sidecar is read and compared to the artifact
    **before** the manifest is trusted for anything, so a manifest that
    carries a digest copied from somewhere else cannot make a bad artifact
    look good: the sidecar is checked against the bytes on disk first, and
    the manifest is then required to agree.

    A missing, malformed, ambiguous or mismatched sidecar is a failure, not
    a skip. An artifact without a verifiable checksum is not a backup.

    Every failure raises `BackupError` with a message that names the problem
    but carries no URL, password, key or customer detail.
    """
    from app.backup.manifest import read_checksum

    if checksum_path is None:
        checksum_path = artifact_path.with_name(artifact_path.name + ".sha256")
    if manifest_path is None:
        manifest_path = artifact_path.with_name(artifact_path.name + ".meta.json")

    if not artifact_path.is_file():
        raise BackupError("Refused: the artifact file does not exist.")
    if not checksum_path.is_file():
        raise BackupError("Refused: the checksum file does not exist.")
    if not manifest_path.is_file():
        raise BackupError("Refused: the manifest file does not exist.")

    # ---- 1. the sidecar, strictly parsed -------------------------------------
    try:
        expected, named = read_checksum(checksum_path)
    except ValueError as exc:
        raise BackupError(f"Refused: the checksum file is not usable. {exc}") from exc

    # The sidecar must name this artifact, and only this artifact. A
    # sidecar that names another file is a path confusion, and a sidecar
    # that names a path is refused by `read_checksum` above.
    if named != artifact_path.name:
        raise BackupError(
            "Refused: the checksum file names a different artifact than the one given."
        )

    # ---- 2. the sidecar's digest against the artifact's exact bytes ----------
    actual = sha256_file(artifact_path)
    if expected != actual:
        raise BackupError(
            "Refused: the artifact does not match its checksum file. It is not verified."
        )

    # ---- 3. the manifest, and its agreement with the sidecar -----------------
    try:
        manifest = BackupManifest.load(manifest_path)
    except ValueError as exc:
        raise BackupError(f"Refused: the manifest is not usable. {exc}") from exc
    except OSError as exc:
        raise BackupError("Refused: the manifest could not be read.") from exc

    # The manifest's digest must be the same digest the sidecar recorded.
    # A manifest that disagrees with the sidecar is contradictory, and one
    # of the two is wrong; neither is trusted over the other.
    if manifest.artifact_sha256 != expected:
        raise BackupError(
            "Refused: the manifest records a digest that does not match the "
            "checksum file."
        )

    # And it must be the digest of the bytes on disk.
    if manifest.artifact_sha256 != actual:
        raise BackupError(
            "Refused: the manifest records a digest that does not match the artifact."
        )

    size = artifact_path.stat().st_size
    if manifest.artifact_size_bytes != size:
        raise BackupError(
            "Refused: the manifest records a size that does not match the artifact."
        )

    # ---- 4. the manifest must describe THIS artifact -------------------------
    _check_manifest_names_artifact(manifest, artifact_path)

    return VerificationResult(
        artifact_path=artifact_path,
        expected_sha256=expected,
        actual_sha256=actual,
        manifest=manifest,
    )


def _check_manifest_names_artifact(manifest: BackupManifest, artifact_path: Path) -> None:
    """Refuse a manifest that describes a different artifact.

    The artifact's name carries the moment the dump was taken, and the
    manifest records the same moment. The two must agree, and the manifest
    must name the artifact it sits beside. A manifest copied from another
    backup - or a manifest whose `created_at_utc` was edited - is refused
    rather than half-believed.

    The name is matched with the shared `ARTIFACT_NAME_PATTERN`, so the rule
    here and the rule in `manifest.is_artifact_name` are the same rule.
    """
    from app.backup.manifest import (
        TIMESTAMP_FORMAT,
        artifact_timestamp,
        parse_artifact_timestamp,
        parse_created_at,
    )

    name = artifact_path.name

    stamp = artifact_timestamp(name)
    if stamp is None:
        raise BackupError(
            "Refused: the artifact name is not one this tool produced, or does not "
            "carry a real UTC timestamp."
        )

    # The manifest's timestamp and the artifact's name must be the same
    # moment. The manifest records a full ISO-8601 moment and the name
    # records the same moment in a compact form:
    #   2026-12-15T10:24:29+00:00  ->  2026-12-15T102429Z
    #
    # Both sides are parsed into real moments first, so an impossible date
    # is refused here rather than compared as text.
    try:
        created = parse_created_at(manifest.created_at_utc)
        named = parse_artifact_timestamp(stamp)
    except ValueError as exc:
        raise BackupError(
            "Refused: the artifact name or the manifest timestamp is not a "
            "real UTC moment."
        ) from exc

    compact = named.strftime(TIMESTAMP_FORMAT)
    if compact != created.strftime(TIMESTAMP_FORMAT):
        raise BackupError(
            "Refused: the manifest records a timestamp that does not match "
            "the artifact name."
        )


def _table_names(connection) -> list[str]:
    """The public base tables of the connected database."""
    rows = connection.execute(
        text(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
            "ORDER BY table_name"
        )
    ).all()
    return [str(row[0]) for row in rows]


def _row_counts(connection) -> dict[str, int]:
    """The row count of every public base table.

    The table names come from the catalog and are quoted, so a name that
    needs quoting is quoted correctly.
    """
    counts: dict[str, int] = {}
    for name in _table_names(connection):
        quoted = '"' + name.replace('"', '""') + '"'
        value = connection.execute(text(f"SELECT count(*) FROM {quoted}")).scalar()
        counts[name] = int(value or 0)
    return counts


def target_is_empty(engine) -> bool:
    """True when the connected database holds no public base table.

    A restore target that already has tables is refused. This is the
    "restore into an existing, non-empty target is refused" rule.
    """
    with engine.connect() as connection:
        return not _table_names(connection)


def restore_backup(
    *,
    artifact_path: Path,
    checksum_path: Path | None,
    manifest_path: Path | None,
    target_url: str,
    identity_path: Path,
    tools: ToolPaths,
    allowed_databases: str = "",
    allowed_hosts: str = "",
    expected_tables: list[str] | None = None,
    expected_row_counts: dict[str, int] | None = None,
) -> dict[str, int]:
    """Restore an artifact into a disposable database and verify it.

    **The restore target is gated exactly like a backup source.** A restore
    WRITES to its target, so an unlisted, remote or pooled target is refused
    before a connection is opened, and the connected database's identity is
    checked again before the dump is written into it. The rules live in
    `app.backup.guard` and are not duplicated or weakened here.

    The order of the checks is deliberate:

    1. the target gate, which is a pure string check - no connection, no
       disk read - so an unsafe target is refused first;
    2. the artifact verification, so a corrupt artifact is caught before
       anything is decrypted or written;
    3. the connected database's identity, and then the emptiness check, both
       of which need a live connection and both of which run before the
       restore command is run.

    A restore replaces the contents of its target, so a target that already
    holds tables is refused.

    The plaintext dump is written to a temporary directory and deleted in a
    `finally` block, whether or not the restore worked.
    """
    from sqlalchemy.engine import make_url

    # ---- the target gate runs FIRST ------------------------------------------------------------
    #
    # It is a pure string check: no connection is opened and nothing is read
    # from disk. Running it first means an unsafe target is refused before
    # the tool touches the artifact at all, and before any write-capable
    # operation. A refused target is a restore-target error, not a generic
    # failure, because the target is what was refused.
    try:
        parsed = make_url(target_url)
    except Exception as exc:
        raise RestoreTargetError("Refused: the restore URL could not be parsed.") from exc

    if not parsed.database:
        raise RestoreTargetError("Refused: the restore target has no database name.")

    try:
        resolve_backup_target(
            url=parsed,
            allowed_databases=allowed_databases,
            allowed_hosts=allowed_hosts,
        )
    except BackupTargetRefused as exc:
        raise RestoreTargetError(str(exc)) from exc

    # ---- the artifact is verified before it is decrypted -------------------------------------------
    #
    # A corrupt artifact is caught before anything is written to a database.
    verification = verify_artifact(
        artifact_path=artifact_path,
        checksum_path=checksum_path,
        manifest_path=manifest_path,
    )
    if not verification.ok:
        raise BackupError(
            "Refused: the artifact does not match its checksum. It is not restored."
        )

    # ---- the dump and restore versions must be compatible ---------------------------
    #
    # A dump taken by one `pg_dump` can only be restored by a `pg_restore`
    # from the same version or newer. The check runs here, after the
    # artifact has been verified (so the manifest is known) and before the
    # target is touched, so an incompatible pair is refused before anything
    # is written and before the restore command is run.
    #
    # The check is never skipped: if the local version cannot be determined
    # or cannot be parsed, the restore is refused.
    _check_version_compatibility(verification.manifest, tools)

    engine = create_engine(parsed)
    try:
        try:
            with engine.connect() as connection:
                # The connected database must be the one that was configured.
                # A URL can silently point somewhere else, so the live
                # `current_database()` is checked before anything is written.
                try:
                    verify_connected_database(connection, parsed.database)
                except BackupTargetRefused as exc:
                    raise RestoreTargetError(str(exc)) from exc
                _table_names(connection)
        except RestoreTargetError:
            raise
        except Exception as exc:
            raise RestoreTargetError(
                "Refused: the restore target could not be reached. "
                "The tool's own message is not shown, because it can contain the "
                "connection string."
            ) from exc

        if not target_is_empty(engine):
            raise RestoreTargetError(
                "Refused: the restore target already holds tables. A restore replaces the "
                "contents of its target, so it must be an empty, disposable database."
            )

        # The decrypted plaintext dump lives here, and only here, until it is
        # restored. The directory is private to this user from the moment it
        # exists, so the plaintext is never readable by anyone else.
        workdir = private_directory("asala-restore-")
        try:
            plain_dump = workdir / "dump.sql"
            decrypt_file(
                source=artifact_path,
                output=plain_dump,
                identity_path=identity_path,
                age_executable=tools.age,
            )

            # The dump is checked before it is restored: an incomplete archive
            # is refused rather than half-restored.
            #
            # The password never reaches the command line here either. It is
            # moved into a credential file inside this private directory, and
            # libpq reads it from there. The file disappears with the
            # directory.
            with connection_arguments(url=target_url, workdir=workdir) as plan:
                restore_env = merged_environment(extra=plan.env)

                check = subprocess.run(
                    [tools.pg_restore, "--list", str(plain_dump)],
                    capture_output=True,
                    text=True,
                    check=False,
                    env=restore_env,
                )
                if check.returncode != 0:
                    raise BackupError(
                        "Refused: the decrypted dump is not a readable archive. "
                        "The tool's own message is not shown."
                    )

                cmd = [
                    tools.pg_restore,
                    "--no-owner",
                    "--no-acl",
                    "--dbname",
                    plan.dbname,
                    str(plain_dump),
                ]
                result = subprocess.run(
                    cmd, capture_output=True, text=True, check=False, env=restore_env
                )
                if result.returncode != 0:
                    raise BackupError(
                        f"'pg_restore' failed with exit code {result.returncode}. "
                        "The tool's own message is not shown, because it can contain the "
                        "connection string."
                    )
        finally:
            # The plaintext is deleted whether or not the restore worked.
            remove_quietly(workdir)

        with engine.connect() as connection:
            actual_tables = _table_names(connection)
            actual_counts = _row_counts(connection)

        if expected_tables is not None:
            missing = sorted(set(expected_tables) - set(actual_tables))
            if missing:
                raise BackupError(
                    f"Refused: the restored database is missing {len(missing)} expected table(s): "
                    f"{', '.join(missing[:5])}."
                )

        if expected_row_counts is not None:
            mismatched = []
            for name, expected in expected_row_counts.items():
                actual = actual_counts.get(name)
                if actual != expected:
                    mismatched.append(f"{name} (expected {expected}, got {actual})")
            if mismatched:
                raise BackupError(
                    "Refused: the restored database does not match the expected row counts: "
                    f"{'; '.join(mismatched[:5])}."
                )

        return actual_counts
    finally:
        engine.dispose()


__all__ = [
    "BackupError",
    "BackupResult",
    "RestoreTargetError",
    "VerificationResult",
    "AgeError",
    "ExecutableMissing",
    "create_backup",
    "restore_backup",
    "target_is_empty",
    "verify_artifact",
]
