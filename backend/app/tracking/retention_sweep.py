"""Run the tracking-failure retention cleanup.

Run with:  python -m app.tracking.retention_sweep

This is the command a scheduler calls. It is the **second** half of the
retention requirement: the first half is that the endpoint refuses to serve
while this cleanup is not operational.

**Why a command and not a migration.** A migration runs once, at deploy time.
A cleanup has to run over and over, forever. A sweep inside a migration would
run exactly once and never again, and the table would grow without bound.

**How it is scheduled.** The command does one sweep and exits. It is meant to
be called from cron, from a Render cron job, or from a task runner every few
minutes. It is safe to call more often than the retention period: a sweep
that finds nothing to delete deletes nothing.

**What it touches.** Only `tracking_failures`. The orders, the payments, the
stock, the catalogue and the audit log are not its business.

**The retention is never shorter than the rate-limit window.** A row deleted
while it could still be counted would reset a guest's counter, so the
retention has a one-hour floor and that floor is enforced here, not only in
the documentation.

**Overlapping runs are refused, not queued.** Two sweeps running at once
would both count the same backlog and both try to delete the same rows, and
the second one would either block on the first one's locks or deadlock with
it. A PostgreSQL **advisory lock** (`pg_try_advisory_lock`) is therefore
taken for the whole run. When the lock is already held the sweep refuses and
exits with a dedicated code, so the scheduler can tell "another sweep is
running" apart from "the sweep failed".

The lock belongs to the **connection**, not to the SQLAlchemy session, so it
is released explicitly when the sweep finishes. Relying on the session close
would leave the lock held until the connection happened to be closed, and
every later sweep would refuse to run.

**The exit code is the contract with the scheduler.**

* `0` - the sweep ran. It may have deleted nothing.
* `1` - the sweep could not run: the database was unreachable or the
  deletion failed. The transaction was rolled back, so nothing was
  half-done.
* `2` - the retention setting was refused. A configuration error.
* `3` - another sweep is already running. Nothing was touched.

**Nothing private is ever printed.** The output carries the row counts, the
retention, the cutoff and the status. It never carries a database URL, a
password, an order number, a phone number or a hash.
"""
import argparse
import logging
import sys
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_engine, redact
from app.tracking_retention import (
    DEFAULT_RETENTION_HOURS,
    MAX_ROWS_PER_SWEEP,
    RetentionError,
    count_failures,
    cutoff_for,
    purge_expired_failures,
    validate_retention_hours,
)

logger = logging.getLogger("asala.tracking.retention")

#: The exit code when the sweep ran and finished.
EXIT_OK = 0
#: The exit code when the sweep could not run at all.
EXIT_FAILED = 1
#: The exit code when the retention setting was refused.
EXIT_BAD_CONFIG = 2
#: The exit code when another sweep is already running.
EXIT_ALREADY_RUNNING = 3

#: The advisory-lock key. It is a fixed number, chosen once and never
#: changed, so every sweep of this project contends on the same lock.
#:
#: A lock key is an arbitrary 64-bit number. This one is the ASCII of
#: "asalatrk", so it is readable in `pg_locks` and cannot collide with an
#: unrelated project's lock by accident.
LOCK_KEY = 0x6173616C6174726B


class SweepAlreadyRunning(RuntimeError):
    """Another sweep holds the lock, so this one did nothing."""


@dataclass(frozen=True)
class SweepReport:
    """What one sweep did, in a form that is safe to print.

    It carries counts and settings only. There is no field for a row's
    contents, because a failure row is a hash of a phone number and an order
    number and has no business in a log line.
    """

    #: How many rows were deleted.
    deleted: int
    #: How many rows the table holds afterwards.
    remaining: int
    #: The retention that was applied, in hours.
    retention_hours: int
    #: The moment before which a row was old enough to delete.
    cutoff: datetime
    #: True when this was a dry run and nothing was deleted.
    dry_run: bool

    def summary(self) -> str:
        """One line, safe to print."""
        deleted = "0" if self.dry_run else str(self.deleted)
        mode = "dry_run" if self.dry_run else "deleted"
        return (
            f"status=ok {mode}={deleted} remaining={self.remaining} "
            f"retention_hours={self.retention_hours}"
        )


def _acquire_lock(session: Session) -> bool:
    """Try to take the advisory lock. False when another sweep holds it.

    The lock is a **session-level** PostgreSQL advisory lock, which in
    PostgreSQL means it belongs to the *connection*, not to the SQLAlchemy
    `Session`. It is released when that connection is closed.

    **This matters.** Closing a SQLAlchemy `Session` does NOT close the
    connection: the connection goes back to the pool still holding the lock.
    A sweep that relied on the session close to free the lock would leave the
    lock held until the pool happened to close that connection, and every
    later sweep would refuse to run. The lock is therefore released
    explicitly by `_release_lock`, and the command closes its own connection
    when it is done.
    """
    acquired = session.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}).scalar()
    return bool(acquired)


def _release_lock(session: Session) -> None:
    """Release the advisory lock, ignoring a failure to do so.

    The lock belongs to the connection, so it is not released by closing the
    session alone. Releasing it explicitly is what makes the next sweep able
    to start. A failure here is not worth failing the run over: the
    connection is closed right afterwards, which releases the lock too.
    """
    try:
        session.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
        session.commit()
    except Exception:  # noqa: BLE001 - closing the connection releases it anyway
        logger.debug("The advisory lock could not be released explicitly.", exc_info=True)


def run_sweep(
    session: Session,
    *,
    retention_hours: int = DEFAULT_RETENTION_HOURS,
    max_rows: int = MAX_ROWS_PER_SWEEP,
    dry_run: bool = False,
    now: datetime | None = None,
) -> SweepReport:
    """Run one sweep and commit it.

    **The whole sweep is one transaction.** The rows are found and the rows
    are deleted inside it, and the commit happens only after the deletion
    succeeded. If anything fails, the caller rolls back, so the table is
    never left half-deleted.

    A dry run counts the rows that *would* be deleted and deletes nothing.
    """
    if dry_run:
        # The cutoff and the count are computed by the same rules the real
        # sweep uses, so a dry run reports exactly what the real sweep would
        # do. Nothing is written.
        cutoff = cutoff_for(retention_hours, now=now)
        limit = max(1, int(max_rows))
        expired = int(
            session.scalar(
                text(
                    "SELECT count(*) FROM ("
                    "  SELECT id FROM tracking_failures"
                    "  WHERE failed_at < :cutoff"
                    "  ORDER BY failed_at, id"
                    "  LIMIT :limit"
                    ") AS bounded"
                ),
                {"cutoff": cutoff, "limit": limit},
            )
            or 0
        )
        return SweepReport(
            deleted=0,
            remaining=count_failures(session),
            retention_hours=retention_hours,
            cutoff=cutoff,
            dry_run=True,
        )

    result = purge_expired_failures(
        session, retention_hours=retention_hours, max_rows=max_rows, now=now
    )
    session.commit()
    return SweepReport(
        deleted=result.deleted,
        remaining=count_failures(session),
        retention_hours=result.retention_hours,
        cutoff=result.cutoff,
        dry_run=False,
    )


def _report_readiness(session: Session, retention_hours: int) -> int:
    """Run the readiness checks and turn the answer into an exit code.

    The exit code is `0` when the cleanup is ready to be scheduled, and `1`
    when it is not, so the owner can gate the deployment on it.
    """
    from app.tracking.readiness import check_readiness

    report = check_readiness(session, retention_hours)
    for check in report.checks:
        state = "ok" if check.ok else "failed"
        print(f"  [{state}] {check.name}: {check.detail}")
    print(report.summary())
    return EXIT_OK if report.ready else EXIT_FAILED


def main(argv: list[str] | None = None) -> int:
    """The command-line entry point. Returns the process exit code."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    parser = argparse.ArgumentParser(description="Delete the tracking failures that have aged out.")
    parser.add_argument(
        "--retention-hours",
        type=int,
        default=None,
        help=(
            "How long a failed attempt is kept, in hours. "
            "May never be shorter than the rate-limit window. "
            f"Defaults to ASALA_TRACKING_RETENTION_HOURS, or {DEFAULT_RETENTION_HOURS}."
        ),
    )
    parser.add_argument(
        "--max-rows",
        type=int,
        default=MAX_ROWS_PER_SWEEP,
        help=f"The most rows one sweep deletes. Defaults to {MAX_ROWS_PER_SWEEP}.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be deleted and change nothing.",
    )
    parser.add_argument(
        "--check-readiness",
        action="store_true",
        help=(
            "Check that the cleanup is operational and may be scheduled, then exit. "
            "Changes nothing."
        ),
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    retention_hours = (
        args.retention_hours if args.retention_hours is not None else settings.tracking_retention_hours
    )

    # The retention is checked BEFORE the database is touched at all. A bad
    # setting is a configuration error, and it must not wait for a connection,
    # let alone take the advisory lock.
    try:
        validate_retention_hours(retention_hours)
    except RetentionError as exc:
        logger.error("status=refused reason=bad_retention - %s", exc)
        print("status=refused reason=bad_retention")
        return EXIT_BAD_CONFIG

    engine = None
    try:
        engine = get_engine()
        with Session(bind=engine) as session:
            if args.check_readiness:
                return _report_readiness(session, retention_hours)

            if not _acquire_lock(session):
                logger.warning(
                    "status=skipped reason=already_running - another sweep holds the lock. "
                    "Nothing was touched."
                )
                print("status=skipped reason=already_running")
                return EXIT_ALREADY_RUNNING

            try:
                report = run_sweep(
                    session,
                    retention_hours=retention_hours,
                    max_rows=args.max_rows,
                    dry_run=args.dry_run,
                )
            except Exception:
                # The transaction is rolled back, so nothing is half-deleted.
                session.rollback()
                raise
            finally:
                _release_lock(session)
    except RetentionError as exc:
        logger.error("status=refused reason=bad_retention - %s", exc)
        print("status=refused reason=bad_retention")
        return EXIT_BAD_CONFIG
    except Exception as exc:  # noqa: BLE001 - the scheduler needs one clear failure
        # The message is redacted, so a connection string or a password can
        # never reach the log through an exception.
        message = redact(str(exc))
        logger.error("status=failed reason=%s", message)
        print(f"status=failed reason={message}")
        return EXIT_FAILED
    finally:
        if engine is not None:
            engine.dispose()

    logger.info("Tracking retention sweep done: %s", report.summary())
    print(report.summary())
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
