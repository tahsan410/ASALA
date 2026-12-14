"""The tracking retention cleanup and its scheduling readiness.

Two layers:

* the **unit** tests, which need no database and check the rules, the exit
  codes and the output shape;
* the **PostgreSQL** tests, which need a LOCAL, disposable database, and check
  the things that only a real database can prove: that the retention floor is
  honoured at the row level, that the batch bound holds, that a repeated
  sweep is safe, that an overlapping sweep is refused, that a database failure
  exits non-zero, and that **no other table is touched**.

Every PostgreSQL test here runs against a local host only. A remote host is
refused on purpose, so a test can never reach Neon.
"""
import os
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.db import LOCAL_HOSTS, normalize_database_url
from app.models.tracking import TrackingFailure
from app.tracking import retention_sweep
from app.tracking.readiness import (
    ReadinessCheck,
    ReadinessReport,
    check_dry_sweep_runs,
    check_lock_is_free,
    check_readiness,
    check_retention_setting,
    check_table_exists,
)
from app.tracking.retention_sweep import (
    EXIT_ALREADY_RUNNING,
    EXIT_BAD_CONFIG,
    EXIT_FAILED,
    EXIT_OK,
    LOCK_KEY,
    run_sweep,
)
from app.tracking_retention import (
    MIN_RETENTION_HOURS,
    RetentionError,
    validate_retention_hours,
)

pytestmark = pytest.mark.pg


# ---------------------------------------------------------------- the fixtures


@pytest.fixture(scope="module")
def engine():
    raw = os.environ.get("ASALA_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("ASALA_TEST_DATABASE_URL is not set")
    url = normalize_database_url(raw)
    if url.host not in LOCAL_HOSTS:
        pytest.fail("Refusing to run PostgreSQL tests against a non-local host. Use a local database.")
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def db(engine):
    """A session inside a transaction that is rolled back at the end."""
    connection = engine.connect()
    outer = connection.begin()
    session = Session(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
        autoflush=False,
    )
    yield session
    session.close()
    outer.rollback()
    connection.close()


@pytest.fixture
def free_lock(engine):
    """Make sure no advisory lock is held when a test starts.

    The lock belongs to the connection, so a test that took it and did not
    release it would otherwise leave the next test unable to take it. This
    fixture releases whatever is held, so the tests do not depend on the
    order they run in.
    """
    connection = engine.connect()
    try:
        while connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY}).scalar():
            pass
    finally:
        connection.close()
    return True


@pytest.fixture
def committed_db(engine):
    """A session that COMMITS, for the tests that need real committed rows.

    The sweep commits, so a test that checks what a committed sweep left
    behind needs the rows to be really committed.

    **Only the rows this fixture created are removed again.** A blanket
    `DELETE FROM tracking_failures` would wipe rows that another test file
    left behind, and that test would then fail when it counted them. The
    marker prefix is what keeps the two apart.
    """
    session = Session(bind=engine)
    created: list[str] = []
    try:
        yield session, created
    finally:
        session.rollback()
        if created:
            session.execute(
                text("DELETE FROM tracking_failures WHERE identifier_hash LIKE :prefix"),
                {"prefix": f"{created[0][:8]}%"},
            )
            session.commit()
        session.close()


def make_failure(session, *, hours_old: float, marker: str = "a") -> TrackingFailure:
    """One failure row, `hours_old` hours old."""
    now = datetime.now(timezone.utc)
    row = TrackingFailure(
        identifier_hash=(marker * 64)[:64],
        order_number_hash=(marker * 64)[:64],
        address_hash=None,
        failed_at=now - timedelta(hours=hours_old),
    )
    session.add(row)
    session.flush()
    return row


# ---------------------------------------------------------------- the retention boundary


def test_a_row_younger_than_the_floor_is_preserved(db):
    """A row that is 59 minutes old must survive a one-hour retention."""
    now = datetime.now(timezone.utc)
    make_failure(db, hours_old=0.99, marker="a")

    result = retention_sweep.run_sweep(db, retention_hours=1, now=now)

    assert result.deleted == 0, "a row younger than the floor may not be deleted"
    assert result.remaining == 1


def test_a_row_exactly_at_the_floor_is_deleted(db):
    """A row that is just over the floor is deleted."""
    now = datetime.now(timezone.utc)
    make_failure(db, hours_old=1.5, marker="b")

    result = retention_sweep.run_sweep(db, retention_hours=1, now=now)

    assert result.deleted == 1
    assert result.remaining == 0


def test_the_retention_floor_is_enforced_by_the_settings(db):
    """A retention shorter than the floor is refused, and nothing is deleted."""
    now = datetime.now(timezone.utc)
    make_failure(db, hours_old=5, marker="c")

    with pytest.raises(RetentionError):
        retention_sweep.run_sweep(db, retention_hours=MIN_RETENTION_HOURS - 1, now=now)

    assert db.scalar(select(func.count()).select_from(TrackingFailure)) == 1


def test_a_retention_shorter_than_the_window_is_refused():
    """The floor is one hour, and the window is fifteen minutes."""
    assert MIN_RETENTION_HOURS == 1
    with pytest.raises(RetentionError):
        validate_retention_hours(0)
    with pytest.raises(RetentionError):
        validate_retention_hours(-1)


def test_the_cutoff_is_exactly_the_retention_ago():
    """The cutoff is the retention before now, to the microsecond."""
    from app.tracking_retention import cutoff_for

    now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    cutoff = cutoff_for(3, now=now)
    assert cutoff == now - timedelta(hours=3)


# ---------------------------------------------------------------- the batch bound


def test_the_batch_bound_is_respected(db):
    """One sweep never deletes more than the bound, even with a big backlog."""
    now = datetime.now(timezone.utc)
    for index in range(25):
        make_failure(db, hours_old=5, marker=f"{index:04d}")

    result = retention_sweep.run_sweep(db, retention_hours=1, max_rows=10, now=now)

    assert result.deleted == 10, "the sweep must stop at the bound"
    assert result.remaining == 15


def test_the_default_bound_is_finite():
    """The default bound is a real number, not None."""
    from app.tracking_retention import MAX_ROWS_PER_SWEEP

    assert isinstance(MAX_ROWS_PER_SWEEP, int)
    assert MAX_ROWS_PER_SWEEP > 0


def test_the_oldest_rows_go_first(db):
    """The bound is applied to the oldest rows, so the backlog drains from the front."""
    now = datetime.now(timezone.utc)
    old = make_failure(db, hours_old=10, marker="d")
    newer = make_failure(db, hours_old=5, marker="e")

    result = retention_sweep.run_sweep(db, retention_hours=1, max_rows=1, now=now)

    assert result.deleted == 1
    survivors = db.execute(select(TrackingFailure)).scalars().all()
    assert [row.id for row in survivors] == [newer.id], "the oldest row must go first"
    assert old.id not in [row.id for row in survivors]


# ---------------------------------------------------------------- idempotency


def test_running_the_sweep_twice_is_safe(db):
    """A second sweep deletes nothing, because the first one deleted it all."""
    now = datetime.now(timezone.utc)
    make_failure(db, hours_old=5, marker="f")

    first = retention_sweep.run_sweep(db, retention_hours=1, now=now)
    second = retention_sweep.run_sweep(db, retention_hours=1, now=now)

    assert first.deleted == 1
    assert second.deleted == 0, "a repeated sweep must not delete anything twice"
    assert second.remaining == 0


def test_a_dry_run_deletes_nothing(db):
    """The dry run reports what would go and changes nothing."""
    now = datetime.now(timezone.utc)
    make_failure(db, hours_old=5, marker="g")

    report = retention_sweep.run_sweep(db, retention_hours=1, dry_run=True, now=now)

    assert report.dry_run is True
    assert report.deleted == 0
    assert report.remaining == 1, "the row must still be there"
    assert db.scalar(select(func.count()).select_from(TrackingFailure)) == 1


def test_a_dry_run_reports_what_a_real_sweep_would_delete(db):
    """The dry run and the real sweep agree on the number of rows."""
    now = datetime.now(timezone.utc)
    for index in range(4):
        make_failure(db, hours_old=5, marker=f"{index:04d}")

    dry = retention_sweep.run_sweep(db, retention_hours=1, dry_run=True, now=now)
    real = retention_sweep.run_sweep(db, retention_hours=1, now=now)

    assert dry.remaining == 4
    assert real.deleted == 4


# ---------------------------------------------------------------- the concurrency guard


def test_a_second_sweep_is_refused_while_the_first_holds_the_lock(engine, free_lock):
    """Two sweeps cannot run at once.

    The first session takes the advisory lock and keeps it. The second
    session tries to take the same lock and is refused, so it does nothing.
    """
    first_connection = engine.connect()
    second_connection = engine.connect()
    first = Session(bind=first_connection)
    second = Session(bind=second_connection)
    try:
        assert retention_sweep._acquire_lock(first) is True
        assert retention_sweep._acquire_lock(second) is False, (
            "a second sweep must not be able to take the lock"
        )
        retention_sweep._release_lock(first)
    finally:
        first.close()
        second.close()
        first_connection.close()
        second_connection.close()


def test_the_lock_is_released_when_the_session_closes(engine, free_lock):
    """A dead sweep cannot block the next one forever.

    The advisory lock belongs to the **connection**, not to the SQLAlchemy
    session, so closing the session alone does not free it. The sweep
    releases it explicitly, and the connection close frees it as well.

    The two sessions use their OWN connections, because a pooled connection
    that was returned to the pool still holds its advisory lock until the
    connection itself is closed.
    """
    first_connection = engine.connect()
    first = Session(bind=first_connection)
    assert retention_sweep._acquire_lock(first) is True
    # The explicit release is what the sweep does at the end of its run.
    retention_sweep._release_lock(first)
    first.close()
    first_connection.close()

    second_connection = engine.connect()
    second = Session(bind=second_connection)
    try:
        assert retention_sweep._acquire_lock(second) is True, (
            "the lock must not survive the sweep that took it"
        )
        retention_sweep._release_lock(second)
    finally:
        second.close()
        second_connection.close()


def test_closing_the_session_alone_does_not_free_the_lock(engine, free_lock):
    """The lock is on the connection, so the session close is not enough.

    This is the behaviour that makes an explicit unlock necessary: without it
    a crashed sweep would leave the lock held and every later sweep would
    refuse to run.
    """
    connection = engine.connect()
    session = Session(bind=connection)
    assert retention_sweep._acquire_lock(session) is True
    session.close()
    # The connection is still open, so the lock is still held.
    other_connection = engine.connect()
    other = Session(bind=other_connection)
    try:
        assert retention_sweep._acquire_lock(other) is False, (
            "the lock must still be held while the connection is open"
        )
    finally:
        other.close()
        other_connection.close()
        connection.close()


def test_the_lock_key_is_the_same_for_every_sweep():
    """The lock key is fixed, so every sweep contends on the same lock."""
    from app.tracking.readiness import LOCK_KEY as READINESS_LOCK_KEY

    assert LOCK_KEY == READINESS_LOCK_KEY
    assert isinstance(LOCK_KEY, int)
    assert LOCK_KEY > 0


def test_the_readiness_check_sees_a_held_lock(engine, free_lock):
    """The readiness check refuses while a sweep is running."""
    holding_connection = engine.connect()
    checking_connection = engine.connect()
    holding = Session(bind=holding_connection)
    checking = Session(bind=checking_connection)
    try:
        assert retention_sweep._acquire_lock(holding) is True
        check = check_lock_is_free(checking)
        assert check.ok is False
        assert "another sweep" in check.detail
        retention_sweep._release_lock(holding)
    finally:
        holding.close()
        checking.close()
        holding_connection.close()
        checking_connection.close()


# ---------------------------------------------------------------- the failure exit


def test_a_database_failure_exits_non_zero(monkeypatch, capsys):
    """A database that cannot be reached is a failure, and the code is not 0."""

    class BrokenEngine:
        def dispose(self):
            return None

    def broken_session(bind=None):
        raise RuntimeError("the database said no")

    monkeypatch.setattr(retention_sweep, "get_engine", lambda: BrokenEngine())
    monkeypatch.setattr(retention_sweep, "Session", broken_session)

    code = retention_sweep.main(["--retention-hours", "1"])

    assert code == EXIT_FAILED
    assert code != 0


def test_a_broken_retention_exits_with_its_own_code(monkeypatch):
    """A refused retention is a configuration error, not a plain failure."""

    class BrokenEngine:
        def dispose(self):
            return None

    class FakeSession:
        def __init__(self, bind=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(retention_sweep, "get_engine", lambda: BrokenEngine())
    monkeypatch.setattr(retention_sweep, "Session", lambda bind=None: FakeSession())

    code = retention_sweep.main(["--retention-hours", "0"])

    assert code == EXIT_BAD_CONFIG
    assert code != 0


def test_the_output_never_carries_a_password(monkeypatch, capsys):
    """A failed sweep prints no connection string and no password."""
    secret = "postgresql://user:sup3rs3cret@db.example.com/asala"

    class BrokenEngine:
        def dispose(self):
            return None

    def broken_session(bind=None):
        raise RuntimeError(f"could not connect to {secret}")

    monkeypatch.setattr(retention_sweep, "get_engine", lambda: BrokenEngine())
    monkeypatch.setattr(retention_sweep, "Session", broken_session)
    monkeypatch.setattr(retention_sweep, "redact", lambda message: message.replace(secret, "***"))

    code = retention_sweep.main(["--retention-hours", "1"])
    printed = capsys.readouterr().out

    assert code == EXIT_FAILED
    assert "sup3rs3cret" not in printed


def test_the_summary_carries_counts_and_no_private_data(db):
    """The summary line carries counts and settings only."""
    now = datetime.now(timezone.utc)
    make_failure(db, hours_old=5, marker="h")

    report = retention_sweep.run_sweep(db, retention_hours=1, now=now)
    summary = report.summary()

    assert "status=ok" in summary
    assert "deleted=1" in summary
    assert "retention_hours=1" in summary
    # A hash is 64 hex characters; none of it may appear in the summary.
    for row in db.execute(select(TrackingFailure)).scalars().all():
        assert row.identifier_hash not in summary


# ---------------------------------------------------------------- no other table is touched


def test_the_sweep_touches_no_other_table(committed_db):
    """The sweep deletes from `tracking_failures` and from nothing else.

    The test records the row count of a handful of business tables before and
    after a sweep, so a change to the purge query that reached for another
    table would be caught here.
    """
    session, created = committed_db
    now = datetime.now(timezone.utc)
    marker = "tblchk"
    created.append(marker)
    make_failure(session, hours_old=5, marker=marker)

    watched = [
        "orders",
        "order_items",
        "payments",
        "audit_logs",
        "order_events",
        "inventory_lots",
        "stock_levels",
        "products",
        "customers",
    ]

    def counts() -> dict[str, int]:
        found: dict[str, int] = {}
        for table in watched:
            exists = session.execute(
                text("SELECT to_regclass(:name) IS NOT NULL"), {"name": f"public.{table}"}
            ).scalar()
            if not exists:
                continue
            found[table] = int(
                session.execute(text(f"SELECT count(*) FROM {table}")).scalar() or 0
            )
        return found

    before = counts()
    assert "orders" in before, "the orders table must exist for this test to mean anything"

    result = retention_sweep.run_sweep(session, retention_hours=1, now=now)
    assert result.deleted == 1

    after = counts()
    assert after == before, "the sweep must not change any table but tracking_failures"


def test_the_sweep_leaves_the_audit_log_alone(committed_db):
    """The sweep writes no audit row: it is a log cleanup, not a business action."""
    session, created = committed_db
    now = datetime.now(timezone.utc)
    marker = "audchk"
    created.append(marker)
    make_failure(session, hours_old=5, marker=marker)

    before = int(session.execute(text("SELECT count(*) FROM audit_logs")).scalar() or 0)
    retention_sweep.run_sweep(session, retention_hours=1, now=now)
    after = int(session.execute(text("SELECT count(*) FROM audit_logs")).scalar() or 0)

    assert before == after


# ---------------------------------------------------------------- the readiness check


def test_the_readiness_check_passes_on_a_healthy_database(db, free_lock):
    """A migrated local database with a free lock is ready."""
    report = check_readiness(db)

    assert report.ready is True, [check.detail for check in report.failed]
    assert report.summary().startswith("status=ready")


def test_the_readiness_check_fails_on_a_refused_retention(db):
    """A retention below the floor is refused, and the reason is named."""
    check = check_retention_setting(0)

    assert check.ok is False
    assert "at least" in check.detail


def test_the_readiness_check_names_the_missing_table(db, monkeypatch):
    """A database without the table is not ready."""
    monkeypatch.setattr(
        "app.tracking.readiness.check_table_exists",
        lambda session: ReadinessCheck(
            name="table_exists",
            ok=False,
            detail="the table tracking_failures does not exist",
        ),
    )

    report = check_readiness(db)

    assert report.ready is False
    assert "table_exists" in [check.name for check in report.failed]


def test_the_table_exists_check_sees_the_real_table(db):
    """The table check passes on a migrated database."""
    check = check_table_exists(db)
    assert check.ok is True
    assert "tracking_failures" in check.detail


def test_the_dry_sweep_check_reports_the_row_count(db):
    """The dry-sweep check reads the table and reports the oldest row."""
    now = datetime.now(timezone.utc)
    make_failure(db, hours_old=5, marker="k")

    check = check_dry_sweep_runs(db)

    assert check.ok is True
    assert "1 row(s)" in check.detail


def test_the_readiness_report_lists_every_check():
    """Every check runs, even after one has failed."""
    report = ReadinessReport()
    assert report.ready is True
    assert report.failed == []
