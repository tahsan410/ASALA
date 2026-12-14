"""The public tracking rate limit against a REAL PostgreSQL.

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose
schema was created with `alembic upgrade head` (which now includes
`0005_tracking_rate_limit`). Remote hosts (for example Neon) are refused on
purpose.

What this file proves that the unit tests cannot:

* the table the migration created really accepts a failure row, and the
  constraints really refuse a malformed one;
* the per-identifier count is the number of rows inside the sliding window,
  and a row outside the window does not count;
* the per-address count is the number of rows inside the window;
* a failure is counted **once**, whatever the pepper: the same address under
  the current pepper and under the previous pepper is counted once, and the
  rows written under the old pepper are still counted during a rotation;
* the table holds no order number, no phone number and no address: only
  hashes;
* the migration can be reversed and re-applied without leaving anything
  behind.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.db import LOCAL_HOSTS, normalize_database_url
from app.models.tracking import TrackingFailure
from app.tracking_rules import (
    MAX_FAILURES_PER_ADDRESS,
    MAX_FAILURES_PER_IDENTIFIER,
    RATE_LIMIT_WINDOW_MINUTES,
    TrackingSecretMissing,
    address_hash,
    address_hashes,
    decide_rate_limit,
    identifier_hashes,
    identifier_hash,
    is_address_over_threshold,
    is_rate_limited,
    order_number_hash,
    order_number_hashes,
    require_pepper,
    require_secret,
)

pytestmark = pytest.mark.pg


# A stand-in for the server-side pepper. The real one never leaves the
# environment; these tests only need a value that behaves like one.
PEPPER = "test-pepper-value"
OLD_PEPPER = "previous-test-pepper"

# A stand-in for the keyed-HMAC secret. The real one never leaves the
# environment; these tests only need a value that behaves like one.
SECRET = "test-hmac-secret-value"
OLD_SECRET = "previous-test-hmac-secret"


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
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False, autoflush=False)
    yield session
    session.close()
    outer.rollback()
    connection.close()


def uid() -> str:
    return uuid.uuid4().hex[:8]


def count_rows(db, *, identifier: str | None = None, address: str | None = None) -> int:
    """How many rows the given hashes match."""
    query = select(func.count()).select_from(TrackingFailure)
    if identifier is not None:
        query = query.where(TrackingFailure.identifier_hash == identifier)
    if address is not None:
        query = query.where(TrackingFailure.address_hash == address)
    return db.execute(query).scalar_one()


def add_failure(db, *, identifier: str, address: str | None, order_number: str, when: datetime | None = None) -> TrackingFailure:
    """One failure row, written the way the endpoint will write it."""
    row = TrackingFailure(
        identifier_hash=identifier,
        address_hash=address,
        order_number_hash=order_number,
    )
    if when is not None:
        row.failed_at = when
    db.add(row)
    db.flush()
    return row


# ---- the table the migration created ----------------------------------------------------------------


def test_the_table_exists_with_the_expected_columns(db):
    columns = {
        row[0]: row[1]
        for row in db.execute(
            text(
                "SELECT column_name, is_nullable FROM information_schema.columns "
                "WHERE table_name = 'tracking_failures'"
            )
        )
    }
    assert columns == {
        "id": "NO",
        "identifier_hash": "NO",
        "address_hash": "YES",
        "order_number_hash": "NO",
        "failed_at": "NO",
    }


def test_the_two_indexes_are_there(db):
    names = {
        row[0]
        for row in db.execute(
            text("SELECT indexname FROM pg_indexes WHERE tablename = 'tracking_failures'")
        )
    }
    assert "ix_tracking_failures_identifier_time" in names
    assert "ix_tracking_failures_address_time" in names


def test_a_failure_row_is_accepted(db):
    row = add_failure(
        db,
        identifier=identifier_hash("ASALA-1", "01700000000", SECRET),
        address=address_hash("203.0.113.5", PEPPER),
        order_number=order_number_hash("ASALA-1", SECRET),
    )
    assert row.id is not None
    assert row.failed_at is not None


def test_a_hash_of_the_wrong_length_is_refused(db):
    """The CHECK constraint really holds."""
    with pytest.raises(Exception):
        db.add(
            TrackingFailure(
                identifier_hash="too-short",
                address_hash=None,
                order_number_hash="a" * 64,
            )
        )
        db.flush()


def test_a_null_address_is_allowed(db):
    """The client may send no address at all."""
    row = add_failure(
        db,
        identifier=identifier_hash("ASALA-2", "01700000000", SECRET),
        address=None,
        order_number=order_number_hash("ASALA-2", SECRET),
    )
    assert row.address_hash is None


def test_the_table_holds_no_order_number_no_phone_and_no_address(db):
    """Only hashes are stored: a leaked row says nothing about anybody."""
    order_number = f"ASALA-{uid()}"
    phone = "01712345678"
    address = "203.0.113.5"
    add_failure(
        db,
        identifier=identifier_hash(order_number, phone, SECRET),
        address=address_hash(address, PEPPER),
        order_number=order_number_hash(order_number, SECRET),
    )
    db.flush()

    rows = db.execute(text("SELECT identifier_hash, address_hash, order_number_hash FROM tracking_failures")).all()
    for identifier, address_hash_value, order_hash in rows:
        for column in (identifier, address_hash_value, order_hash):
            if column is None:
                continue
            assert order_number not in column
            assert phone not in column
            assert address not in column
            assert len(column) == 64


# ---- the counting ----------------------------------------------------------------------------------


def test_the_per_identifier_count_is_the_number_of_rows_in_the_window(db):
    identifier = identifier_hash("ASALA-3", "01700000000", SECRET)
    now = datetime.now(timezone.utc)
    for index in range(3):
        add_failure(db, identifier=identifier, address=None, order_number="x" * 64, when=now - timedelta(minutes=index))
    db.flush()
    assert count_rows(db, identifier=identifier) == 3


def test_a_failure_outside_the_window_is_not_counted(db):
    identifier = identifier_hash("ASALA-4", "01700000000", SECRET)
    now = datetime.now(timezone.utc)
    add_failure(db, identifier=identifier, address=None, order_number="x" * 64, when=now - timedelta(minutes=1))
    # Older than the window: it must not be counted.
    add_failure(
        db,
        identifier=identifier,
        address=None,
        order_number="x" * 64,
        when=now - timedelta(minutes=RATE_LIMIT_WINDOW_MINUTES + 1),
    )
    db.flush()

    counted = db.execute(
        select(func.count())
        .select_from(TrackingFailure)
        .where(
            TrackingFailure.identifier_hash == identifier,
            TrackingFailure.failed_at > now - timedelta(minutes=RATE_LIMIT_WINDOW_MINUTES),
        )
    ).scalar_one()
    assert counted == 1


def test_the_per_address_count_is_the_number_of_rows_in_the_window(db):
    address = address_hash("203.0.113.9", PEPPER)
    now = datetime.now(timezone.utc)
    for index in range(4):
        add_failure(
            db,
            identifier=identifier_hash(f"ASALA-{index}", "01700000000", SECRET),
            address=address,
            order_number="x" * 64,
            when=now - timedelta(seconds=index),
        )
    db.flush()
    assert count_rows(db, address=address) == 4


def test_the_decided_limits_are_refused_at_the_boundary(db):
    """The numbers the owner approved: 5 per identifier, 100 per address.

    Only the per-identifier limit REFUSES. The per-address limit is a
    monitoring signal, because the socket peer is a shared Render proxy
    address and a hard block there would let one attacker lock out every
    customer.
    """
    assert MAX_FAILURES_PER_IDENTIFIER == 5
    assert MAX_FAILURES_PER_ADDRESS == 100
    assert is_rate_limited(MAX_FAILURES_PER_IDENTIFIER, 0) is True
    assert is_rate_limited(0, MAX_FAILURES_PER_ADDRESS) is False
    assert is_rate_limited(MAX_FAILURES_PER_IDENTIFIER - 1, 0) is False
    assert is_rate_limited(0, MAX_FAILURES_PER_ADDRESS - 1) is False


def test_a_huge_address_count_still_does_not_refuse(db):
    """One attacker must not be able to disable tracking for every customer."""
    assert is_rate_limited(0, 10_000) is False


def test_the_address_signal_is_still_reported(db):
    """It is kept for monitoring, so it is surfaced to the caller."""
    assert is_address_over_threshold(MAX_FAILURES_PER_ADDRESS) is True
    assert is_address_over_threshold(MAX_FAILURES_PER_ADDRESS - 1) is False
    decision = decide_rate_limit(0, MAX_FAILURES_PER_ADDRESS)
    assert decision.allowed is True
    assert decision.address_over_threshold is True


# ---- the keyed hash --------------------------------------------------------------------------------


def test_the_hash_needs_a_secret():
    """The endpoint fails closed rather than hashing without a key."""
    with pytest.raises(TrackingSecretMissing):
        require_secret(None, "ASALA_TRACKING_HMAC_SECRET")


def test_the_table_holds_no_plain_sha256_of_the_order_or_the_phone(db):
    """The keyed hash replaces an enumerable plain SHA-256."""
    import hashlib

    order_number = f"ASALA-{uid()}"
    phone = "01712345678"
    add_failure(
        db,
        identifier=identifier_hash(order_number, phone, SECRET),
        address=address_hash("203.0.113.5", PEPPER),
        order_number=order_number_hash(order_number, SECRET),
    )
    db.flush()

    rows = db.execute(text("SELECT identifier_hash, order_number_hash FROM tracking_failures")).all()
    plain_identifier = hashlib.sha256(f"{order_number}\n{phone}".encode("utf-8")).hexdigest()
    plain_order = hashlib.sha256(order_number.encode("utf-8")).hexdigest()
    for identifier, order_hash in rows:
        assert identifier != plain_identifier
        assert order_hash != plain_order


def test_the_old_rows_are_still_counted_during_a_secret_rotation(db):
    """A row written under the old secret is not lost when the secret rotates."""
    old_identifier = identifier_hash("ASALA-6", "01700000000", OLD_SECRET)
    new_identifier = identifier_hash("ASALA-6", "01700000000", SECRET)
    add_failure(db, identifier=old_identifier, address=None, order_number="x" * 64)
    add_failure(db, identifier=new_identifier, address=None, order_number="x" * 64)
    db.flush()

    # The application reads under both secrets, so it sees both rows.
    hashes = identifier_hashes("ASALA-6", "01700000000", SECRET, OLD_SECRET)
    assert len(hashes) == 2
    total = sum(count_rows(db, identifier=one) for one in hashes)
    assert total == 2

    # And the new secret alone would see only the new row: this is exactly
    # why the previous secret must be set during the rotation.
    assert count_rows(db, identifier=identifier_hashes("ASALA-6", "01700000000", SECRET)[0]) == 1


def test_the_order_number_hashes_rotate_the_same_way(db):
    """The order-number rows survive the rotation too."""
    old_order = order_number_hash("ASALA-9", OLD_SECRET)
    new_order = order_number_hash("ASALA-9", SECRET)
    add_failure(db, identifier=identifier_hash("ASALA-9", "01700000000", SECRET), address=None, order_number=old_order)
    add_failure(db, identifier=identifier_hash("ASALA-9", "01700000000", SECRET), address=None, order_number=new_order)
    db.flush()

    hashes = order_number_hashes("ASALA-9", SECRET, OLD_SECRET)
    assert len(hashes) == 2
    assert old_order in hashes
    assert new_order in hashes


# ---- the pepper and the rotation -------------------------------------------------------------------


def test_the_address_hash_needs_a_pepper():
    """The endpoint fails closed rather than hashing without one."""
    with pytest.raises(Exception):
        require_pepper(None)


def test_a_failure_is_counted_once_under_the_current_pepper(db):
    address = address_hash("203.0.113.11", PEPPER)
    add_failure(db, identifier=identifier_hash("ASALA-5", "01700000000", SECRET), address=address, order_number="x" * 64)
    db.flush()
    hashes = address_hashes("203.0.113.11", PEPPER)
    assert len(hashes) == 1
    assert count_rows(db, address=hashes[0]) == 1


def test_the_old_rows_are_still_counted_during_a_rotation(db):
    """A row written under the old pepper is not lost when the pepper rotates."""
    old_address = address_hash("203.0.113.12", OLD_PEPPER)
    new_address = address_hash("203.0.113.12", PEPPER)
    add_failure(db, identifier=identifier_hash("ASALA-6", "01700000000", SECRET), address=old_address, order_number="x" * 64)
    add_failure(db, identifier=identifier_hash("ASALA-6", "01700000000", SECRET), address=new_address, order_number="x" * 64)
    db.flush()

    # The application reads under both peppers, so it sees both rows.
    hashes = address_hashes("203.0.113.12", PEPPER, OLD_PEPPER)
    assert len(hashes) == 2
    total = sum(count_rows(db, address=one) for one in hashes)
    assert total == 2

    # And the new pepper alone would see only the new row: this is exactly why
    # the previous pepper must be set during the rotation.
    assert count_rows(db, address=address_hashes("203.0.113.12", PEPPER)[0]) == 1


def test_the_same_address_under_one_pepper_is_one_row_not_two(db):
    """The de-duplication matters: a double count would halve the limit."""
    hashes = address_hashes("203.0.113.13", PEPPER, PEPPER)
    assert len(hashes) == 1


def test_the_identifier_hash_does_not_move_with_the_pepper(db):
    """The per-identifier counter survives a rotation untouched."""
    identifier = identifier_hash("ASALA-7", "01700000000", SECRET)
    add_failure(db, identifier=identifier, address=None, order_number="x" * 64)
    db.flush()
    assert count_rows(db, identifier=identifier) == 1


# ---- the migration itself ---------------------------------------------------------------------------


def test_the_migration_can_be_reversed_and_reapplied(db):
    """The revision's own downgrade removes the table, and its upgrade brings it back."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    # The revision name starts with a digit, so it is loaded by path rather
    # than with a plain import statement.
    import importlib

    revision_module = importlib.import_module("migrations.versions.0005_tracking_rate_limit")

    identifier = identifier_hash("ASALA-8", "01700000000", SECRET)
    add_failure(db, identifier=identifier, address=None, order_number="x" * 64)
    db.flush()

    # The revision's downgrade drops the table, so the row goes with it.
    context = MigrationContext.configure(db.connection())
    with Operations.context(context):
        revision_module.downgrade()
    db.flush()
    assert db.execute(
        text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tablename = 'tracking_failures'")
    ).scalar_one() == 0

    # And its upgrade brings the table back, empty and ready for use.
    context = MigrationContext.configure(db.connection())
    with Operations.context(context):
        revision_module.upgrade()
    db.flush()
    assert count_rows(db, identifier=identifier) == 0
    assert db.execute(
        text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tablename = 'tracking_failures'")
    ).scalar_one() == 1


def test_the_table_has_no_foreign_key(db):
    """The failures belong to no customer, no order and no staff member."""
    keys = {
        row[0]
        for row in db.execute(
            text(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = 'tracking_failures'::regclass AND contype = 'f'"
            )
        )
    }
    assert keys == set()


def test_the_table_has_no_delete_guard(db):
    """It is a log, not history: the rows are meant to age out."""
    triggers = {
        row[0]
        for row in db.execute(
            text("SELECT tgname FROM pg_trigger WHERE tgrelid = 'tracking_failures'::regclass AND NOT tgisinternal")
        )
    }
    assert triggers == set()


def test_the_migration_created_no_scheduler_and_no_sweep_function(db):
    """The cleanup mechanism is deliberately NOT in migration 0005."""
    functions = {
        row[0]
        for row in db.execute(
            text(
                "SELECT p.proname FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' AND p.proname ILIKE '%tracking%'"
            )
        )
    }
    assert functions == set()
