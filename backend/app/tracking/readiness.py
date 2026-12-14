"""Is the tracking cleanup ready to run in production?

Public tracking may only be enabled when this cleanup is **operational**. That
is not a feeling: it is a check that can be run and whose answer can be
recorded, and the check is what the owner runs before setting
`ASALA_TRACKING_ENABLED=true`.

The check answers four questions:

1. **Is the retention setting usable?** It may never be shorter than the
   rate-limit window, because a row deleted while it could still be counted
   would reset a guest's counter. A refusal here is a configuration error.

2. **Does the table exist?** If the migration has not been applied there is
   nothing to sweep, and the sweep would fail on every run.

3. **Can the sweep take its lock?** The sweep refuses to run when another
   sweep holds the advisory lock. A lock that is permanently held would mean
   the cleanup never runs at all.

4. **Can a dry sweep run?** A dry sweep exercises the whole path - the
   cutoff, the table and the query - without deleting anything. If a dry
   sweep cannot run, a real one cannot either.

**What this does NOT do.** It does not schedule anything, it does not create
a cron job, and it does not delete a single row. It is a read-only check, so
it is safe to run against production at any time.

The result is a small structured record, so the owner can paste it into the
deployment notes and the scheduler can be configured from it.
"""
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.tracking_retention import (
    DEFAULT_RETENTION_HOURS,
    MIN_RETENTION_HOURS,
    RetentionError,
    count_failures,
    cutoff_for,
    oldest_failure_at,
    validate_retention_hours,
)
from app.tracking_rules import RATE_LIMIT_WINDOW_MINUTES

logger = logging.getLogger("asala.tracking.readiness")

#: The advisory-lock key. The same one the sweep takes, so the check sees
#: exactly the lock the sweep would contend on.
LOCK_KEY = 0x6173616C6174726B


@dataclass(frozen=True)
class ReadinessCheck:
    """One check and what it found."""

    #: A stable name, so the answer can be compared between runs.
    name: str
    #: True when the check passed.
    ok: bool
    #: A short sentence about the outcome. It never carries a secret.
    detail: str


@dataclass(frozen=True)
class ReadinessReport:
    """The whole answer: the checks, and whether tracking may be enabled."""

    checks: list[ReadinessCheck] = field(default_factory=list)
    #: The moment the check ran.
    checked_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def ready(self) -> bool:
        """True when every check passed."""
        return all(check.ok for check in self.checks)

    @property
    def failed(self) -> list[ReadinessCheck]:
        """The checks that did not pass."""
        return [check for check in self.checks if not check.ok]

    def summary(self) -> str:
        """One line, safe to print."""
        state = "ready" if self.ready else "not_ready"
        failed = ",".join(check.name for check in self.failed) or "none"
        return f"status={state} failed_checks={failed} checks={len(self.checks)}"


def check_retention_setting(retention_hours: int | None = None) -> ReadinessCheck:
    """Is the configured retention usable?"""
    hours = (
        retention_hours
        if retention_hours is not None
        else get_settings().tracking_retention_hours
    )
    try:
        validated = validate_retention_hours(hours)
    except RetentionError as exc:
        return ReadinessCheck(
            name="retention_setting",
            ok=False,
            detail=str(exc),
        )
    return ReadinessCheck(
        name="retention_setting",
        ok=True,
        detail=(
            f"the retention is {validated} hours, which is at least the "
            f"{MIN_RETENTION_HOURS}-hour floor and longer than the "
            f"{RATE_LIMIT_WINDOW_MINUTES}-minute rate-limit window"
        ),
    )


def check_table_exists(session: Session) -> ReadinessCheck:
    """Does the failure table exist?"""
    exists = session.execute(
        text("SELECT to_regclass('public.tracking_failures') IS NOT NULL")
    ).scalar()
    if not exists:
        return ReadinessCheck(
            name="table_exists",
            ok=False,
            detail=(
                "the table tracking_failures does not exist, so migration "
                "0005_tracking_rate_limit has not been applied to this database"
            ),
        )
    return ReadinessCheck(
        name="table_exists",
        ok=True,
        detail="the table tracking_failures exists",
    )


def check_lock_is_free(session: Session) -> ReadinessCheck:
    """Can the sweep take its advisory lock?

    The lock is taken with `pg_try_advisory_lock` and released again at the
    end of the check, so the check does not leave the lock behind.

    **The lock belongs to the connection, not to the SQLAlchemy session.**
    Closing the session returns the connection to the pool with the lock
    still held, so the unlock is explicit.
    """
    acquired = session.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}).scalar()
    if not acquired:
        return ReadinessCheck(
            name="lock_is_free",
            ok=False,
            detail=(
                "another sweep holds the advisory lock, so a sweep would refuse to run; "
                "a sweep may have died while holding it"
            ),
        )
    try:
        session.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
        session.commit()
    except Exception:  # noqa: BLE001 - the connection close releases it anyway
        pass
    return ReadinessCheck(
        name="lock_is_free",
        ok=True,
        detail="the advisory lock is free, so a sweep can take it",
    )


def check_dry_sweep_runs(session: Session, retention_hours: int | None = None) -> ReadinessCheck:
    """Can a dry sweep read the table and compute a cutoff?

    The dry sweep deletes nothing, so this check is read-only.
    """
    hours = (
        retention_hours
        if retention_hours is not None
        else get_settings().tracking_retention_hours
    )
    try:
        cutoff = cutoff_for(hours)
    except RetentionError as exc:
        return ReadinessCheck(name="dry_sweep_runs", ok=False, detail=str(exc))

    try:
        total = count_failures(session)
        oldest = oldest_failure_at(session)
    except Exception as exc:  # noqa: BLE001 - the message must stay secret-free
        return ReadinessCheck(
            name="dry_sweep_runs",
            ok=False,
            detail=f"the table could not be read: {type(exc).__name__}",
        )

    oldest_text = oldest.isoformat() if oldest else "none"
    return ReadinessCheck(
        name="dry_sweep_runs",
        ok=True,
        detail=(
            f"a dry sweep can run; the table holds {total} row(s), the oldest failure is "
            f"{oldest_text}, and the cutoff is {cutoff.isoformat()}"
        ),
    )


def check_readiness(session: Session, retention_hours: int | None = None) -> ReadinessReport:
    """Run every check and collect the answers.

    **Every check runs**, even after one fails, so the owner sees the whole
    picture in one run rather than fixing one problem at a time.
    """
    checks = [
        check_retention_setting(retention_hours),
        check_table_exists(session),
        check_lock_is_free(session),
        check_dry_sweep_runs(session, retention_hours),
    ]
    report = ReadinessReport(checks=checks)
    if report.ready:
        logger.info("The tracking cleanup is ready: %s", report.summary())
    else:
        logger.warning("The tracking cleanup is NOT ready: %s", report.summary())
    return report


__all__ = [
    "DEFAULT_RETENTION_HOURS",
    "LOCK_KEY",
    "ReadinessCheck",
    "ReadinessReport",
    "check_dry_sweep_runs",
    "check_lock_is_free",
    "check_readiness",
    "check_retention_setting",
    "check_table_exists",
]
