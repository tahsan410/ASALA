"""The command line entry point for the local backup tooling.

Three commands:

    python -m app.backup.cli backup    --output-dir <dir>
    python -m app.backup.cli verify    --artifact <file>
    python -m app.backup.cli restore   --artifact <file> --target-url <url> \
                                       --identity <file>

**The exit code is the contract**, following the convention already used by
`app.tracking.retention_sweep`:

===== =========================================================
Code  Meaning
===== =========================================================
0     The command ran and succeeded.
1     The command could not run: the target was refused, a tool
      was missing, or the dump, encryption or restore failed.
2     The configuration was refused: a missing variable, a
      missing recipient, or a missing identity.
3     The restore target was not usable: it already holds
      tables, or it could not be reached.
===== =========================================================

**Nothing private is ever printed.** The output carries the artifact name, the
sizes, the digest and the target's host and database name. It never carries
a URL, a password, a key, a passphrase or a customer detail. Every message
that could carry one goes through `app.db.redact` first.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from app.backup.crypto import AgeError
from app.backup.guard import BackupTargetRefused
from app.backup.pipeline import (
    BackupError,
    RestoreTargetError,
    create_backup,
    restore_backup,
    verify_artifact,
)
from app.backup.tools import ExecutableMissing, resolve_tools

logger = logging.getLogger("asala.backup")

#: The exit code when the command ran and succeeded.
EXIT_OK = 0
#: The exit code when the command could not run.
EXIT_FAILED = 1
#: The exit code when the configuration was refused.
EXIT_BAD_CONFIG = 2
#: The exit code when the restore target was not usable.
EXIT_BAD_TARGET = 3


def _redact(message: str) -> str:
    """Remove a connection URL and password from a message before it is shown.

    This is the same helper the tracking sweep uses. It is applied to every
    message that is printed, so a URL that appears inside an exception can
    never reach the log.
    """
    from app.db import redact

    return redact(message)


def _print(message: str) -> None:
    """Print one line, redacted."""
    print(_redact(message))


def _settings():
    """The application settings, read once."""
    from app.config import get_settings

    return get_settings()


def _resolve_tools(settings) -> object:
    """Resolve the three external programs."""
    return resolve_tools(
        pg_dump_bin=settings.backup_pg_dump_bin,
        pg_restore_bin=settings.backup_pg_restore_bin,
        age_bin=settings.backup_age_bin,
        pg_client_version=settings.backup_pg_client_version,
    )


def cmd_backup(args: argparse.Namespace) -> int:
    """Create one backup artifact."""
    settings = _settings()

    url = settings.backup_database_url
    if url is None or not str(url.get_secret_value() if hasattr(url, "get_secret_value") else url).strip():
        print("status=refused reason=no_backup_database_url")
        logger.error(
            "status=refused reason=no_backup_database_url - "
            "ASALA_BACKUP_DATABASE_URL is not set. It is never taken from "
            "ASALA_DATABASE_URL."
        )
        return EXIT_BAD_CONFIG

    raw_url = str(url.get_secret_value() if hasattr(url, "get_secret_value") else url)

    recipient = (settings.backup_age_recipient or "").strip()
    if not recipient:
        print("status=refused reason=no_recipient")
        logger.error(
            "status=refused reason=no_recipient - "
            "ASALA_BACKUP_AGE_RECIPIENT is not set. It holds the PUBLIC key."
        )
        return EXIT_BAD_CONFIG

    try:
        tools = _resolve_tools(settings)
    except ExecutableMissing as exc:
        print("status=refused reason=missing_tool")
        logger.error("status=refused reason=missing_tool - %s", exc)
        return EXIT_BAD_CONFIG

    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        result = create_backup(
            url=raw_url,
            allowed_databases=settings.backup_allowed_database,
            allowed_hosts=settings.backup_allowed_hosts,
            recipient=recipient,
            output_dir=output_dir,
            tools=tools,
        )
    except BackupTargetRefused as exc:
        print("status=refused reason=target_refused")
        logger.error("status=refused reason=target_refused - %s", exc)
        return EXIT_FAILED
    except (BackupError, AgeError) as exc:
        print("status=failed")
        logger.error("status=failed - %s", _redact(str(exc)))
        return EXIT_FAILED
    except Exception as exc:  # noqa: BLE001 - one clear failure for the operator
        print("status=failed")
        logger.error("status=failed - %s", _redact(str(exc)))
        return EXIT_FAILED

    _print(result.summary())
    return EXIT_OK


def cmd_verify(args: argparse.Namespace) -> int:
    """Verify one artifact against its checksum and manifest."""
    artifact = Path(args.artifact)

    try:
        result = verify_artifact(
            artifact_path=artifact,
            checksum_path=Path(args.checksum) if args.checksum else None,
            manifest_path=Path(args.manifest) if args.manifest else None,
        )
    except BackupError as exc:
        print("status=failed")
        logger.error("status=failed - %s", _redact(str(exc)))
        return EXIT_FAILED
    except Exception as exc:  # noqa: BLE001
        print("status=failed")
        logger.error("status=failed - %s", _redact(str(exc)))
        return EXIT_FAILED

    if not result.ok:
        print("status=failed reason=checksum_mismatch")
        logger.error("status=failed reason=checksum_mismatch - the artifact does not match.")
        return EXIT_FAILED

    _print(result.summary())
    return EXIT_OK


def _restore_allow_lists(settings) -> tuple[str, str]:
    """The database names and hosts a restore may write to.

    A restore target is normally a different database from the backup source
    - a disposable one - so it has its own allow-list. When that list is not
    set, the backup allow-list is used, which keeps the existing disposable
    local workflow working unchanged.

    The fallback is to the BACKUP lists only. It is never to
    `ASALA_DATABASE_URL`, and it is never an implicit "allow everything".
    """
    databases = (settings.backup_restore_allowed_database or "").strip()
    if not databases:
        databases = (settings.backup_allowed_database or "").strip()
    hosts = (settings.backup_restore_allowed_hosts or "").strip()
    if not hosts:
        hosts = (settings.backup_allowed_hosts or "").strip()
    return databases, hosts


def cmd_restore(args: argparse.Namespace) -> int:
    """Restore one artifact into an empty, disposable database."""
    settings = _settings()

    identity = Path(args.identity)
    if not identity.is_file():
        print("status=refused reason=no_identity")
        logger.error(
            "status=refused reason=no_identity - the identity file does not exist."
        )
        return EXIT_BAD_CONFIG

    try:
        tools = _resolve_tools(settings)
    except ExecutableMissing as exc:
        print("status=refused reason=missing_tool")
        logger.error("status=refused reason=missing_tool - %s", exc)
        return EXIT_BAD_CONFIG

    allowed_databases, allowed_hosts = _restore_allow_lists(settings)

    try:
        counts = restore_backup(
            artifact_path=Path(args.artifact),
            checksum_path=Path(args.checksum) if args.checksum else None,
            manifest_path=Path(args.manifest) if args.manifest else None,
            target_url=args.target_url,
            identity_path=identity,
            tools=tools,
            allowed_databases=allowed_databases,
            allowed_hosts=allowed_hosts,
        )
    except RestoreTargetError as exc:
        print("status=refused reason=bad_target")
        logger.error("status=refused reason=bad_target - %s", _redact(str(exc)))
        return EXIT_BAD_TARGET
    except (BackupError, AgeError) as exc:
        print("status=failed")
        logger.error("status=failed - %s", _redact(str(exc)))
        return EXIT_FAILED
    except Exception as exc:  # noqa: BLE001
        print("status=failed")
        logger.error("status=failed - %s", _redact(str(exc)))
        return EXIT_FAILED

    total = sum(counts.values())
    print(f"status=ok restored_tables={len(counts)} restored_rows={total}")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    """The argument parser."""
    parser = argparse.ArgumentParser(
        prog="python -m app.backup.cli",
        description="Create, verify and restore a local, encrypted database backup.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    backup = sub.add_parser("backup", help="Create one backup artifact.")
    backup.add_argument(
        "--output-dir",
        required=True,
        help="The local directory the artifact is written to.",
    )
    backup.set_defaults(func=cmd_backup)

    verify = sub.add_parser("verify", help="Verify one artifact.")
    verify.add_argument("--artifact", required=True, help="The .age artifact.")
    verify.add_argument("--checksum", help="The .sha256 sidecar. Defaults to the artifact's.")
    verify.add_argument("--manifest", help="The .meta.json sidecar. Defaults to the artifact's.")
    verify.set_defaults(func=cmd_verify)

    restore = sub.add_parser("restore", help="Restore one artifact into an empty database.")
    restore.add_argument("--artifact", required=True, help="The .age artifact.")
    restore.add_argument("--target-url", required=True, help="The disposable target database.")
    restore.add_argument(
        "--identity",
        required=True,
        help="The age private identity file used to decrypt.",
    )
    restore.add_argument("--checksum", help="The .sha256 sidecar. Defaults to the artifact's.")
    restore.add_argument("--manifest", help="The .meta.json sidecar. Defaults to the artifact's.")
    restore.set_defaults(func=cmd_restore)

    return parser


def main(argv: list[str] | None = None) -> int:
    """The command line entry point. Returns the process exit code."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
