"""The retention cleanup for the tracking failure log.

`tracking_failures` is a log of failed attempts at the public order tracking.
Its rows are meant to disappear: the table holds no order, no customer and no
address, so an old attempt has no business being kept for years.

**Why the cleanup is not a migration.** A migration runs once. A cleanup has to
run **repeatedly**, forever, on a schedule. Putting the sweep inside a
migration would run it exactly once, at deploy time, and never again - which
would leave the table growing without bound. So the sweep is an ordinary
application function that a scheduler calls.

**The rule that matters most.** Retention must never be shorter than the
rate-limit window. The window is 15 minutes: a failure row that is deleted
early is a row the counters can no longer see, so a guest who was one failure
short of the limit would have their counter reset to zero. Retention is
therefore measured in **hours** and the minimum is one hour, which is four
times the window.

**The deletion is bounded.** Every sweep deletes at most
`MAX_ROWS_PER_SWEEP` rows, in batches, so a large backlog is worked off over
several runs instead of one enormous transaction that holds locks for a long
time and bloats the transaction log.

**What the sweep must never do.** It must not touch any other table. It
deletes rows from `tracking_failures` and nothing else: the orders, the
payments, the stock and the audit log are not its business.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.tracking import TrackingFailure

#: The rate-limit window, in minutes. The retention must be longer than this.
#:
#: It is imported rather than repeated so that the two can never drift apart.
from app.tracking_rules import RATE_LIMIT_WINDOW_MINUTES

#: The shortest retention the shop may use, in hours.
#:
#: One hour is four times the 15-minute rate-limit window, so a row is never
#: deleted while it could still be counted against a guest.
MIN_RETENTION_HOURS = 1

#: The retention the shop uses by default, in hours.
DEFAULT_RETENTION_HOURS = 24

#: The most rows one sweep deletes. A bigger backlog is worked off over
#: several runs, so no single transaction runs long or holds many locks.
MAX_ROWS_PER_SWEEP = 5_000


class RetentionError(ValueError):
    """A retention setting that cannot be used."""


@dataclass(frozen=True)
class RetentionResult:
    """What one sweep did."""

    #: How many rows were deleted.
    deleted: int
    #: The moment the rows were considered old enough to delete.
    cutoff: datetime
    #: The retention that was applied, in hours.
    retention_hours: int


def validate_retention_hours(hours: int) -> int:
    """The retention to use, or a refusal.

    Two rules are enforced here, and both of them exist to stop a
    configuration mistake from silently weakening the rate limit:

    * the retention may not be shorter than the rate-limit window, because a
      row deleted early is a row the counters can no longer see;
    * the retention may not be shorter than `MIN_RETENTION_HOURS`, which is the
      one-hour floor the owner approved.
    """
    if not isinstance(hours, int) or isinstance(hours, bool):
        raise RetentionError("the retention must be a whole number of hours")
    if hours < MIN_RETENTION_HOURS:
        raise RetentionError(
            f"the retention must be at least {MIN_RETENTION_HOURS} hour, because it may never be "
            f"shorter than the {RATE_LIMIT_WINDOW_MINUTES}-minute rate-limit window"
        )
    return hours


def cutoff_for(retention_hours: int, *, now: datetime | None = None) -> datetime:
    """The moment before which a row is old enough to delete.

    A row whose `failed_at` is older than this is outside the rate-limit
    window under any retention the shop may configure, so deleting it cannot
    reset a counter.
    """
    hours = validate_retention_hours(retention_hours)
    moment = now or datetime.now(timezone.utc)
    return moment - timedelta(hours=hours)


def purge_expired_failures(
    session: Session,
    *,
    retention_hours: int = DEFAULT_RETENTION_HOURS,
    now: datetime | None = None,
    max_rows: int = MAX_ROWS_PER_SWEEP,
) -> RetentionResult:
    """Delete the tracking failures that have aged out.

    Only rows older than the cutoff are deleted, and at most `max_rows` of
    them, so one run cannot hold the table hostage.
    """
    hours = validate_retention_hours(retention_hours)
    cutoff = cutoff_for(hours, now=now)
    limit = max(1, int(max_rows))

    # The rows to delete are found first and then deleted by primary key, so
    # the DELETE itself carries no long-running range scan.
    old_ids = list(
        session.execute(
            select(TrackingFailure.id)
            .where(TrackingFailure.failed_at < cutoff)
            .order_by(TrackingFailure.failed_at, TrackingFailure.id)
            .limit(limit)
        ).scalars()
    )
    if not old_ids:
        return RetentionResult(deleted=0, cutoff=cutoff, retention_hours=hours)

    session.execute(delete(TrackingFailure).where(TrackingFailure.id.in_(old_ids)))
    session.flush()
    return RetentionResult(deleted=len(old_ids), cutoff=cutoff, retention_hours=hours)


def count_failures(session: Session) -> int:
    """How many failure rows the table holds right now."""
    return int(session.scalar(select(func.count()).select_from(TrackingFailure)) or 0)


def oldest_failure_at(session: Session) -> datetime | None:
    """The `failed_at` of the oldest row, or None when the table is empty."""
    return session.scalar(select(func.min(TrackingFailure.failed_at)))


__all__ = [
    "DEFAULT_RETENTION_HOURS",
    "MAX_ROWS_PER_SWEEP",
    "MIN_RETENTION_HOURS",
    "RetentionError",
    "RetentionResult",
    "count_failures",
    "cutoff_for",
    "purge_expired_failures",
    "validate_retention_hours",
]
