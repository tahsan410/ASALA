"""The E2E account cleanup against a REAL PostgreSQL (marker: pg).

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose
schema was created with `alembic upgrade head` (GitHub Actions does both).
Remote hosts (for example Neon) are refused on purpose.

What this file checks that `test_admin_cleanup_e2e.py` cannot, because that
file uses a fake session:

* the journey pattern really matches the rows the journey creates;
* a real staff account is never caught by the cleanup;
* the designated Owner is never touched;
* the account really is suspended in the database, and not deleted;
* the audit log really gains one row per cleaned account.
"""
import os

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.admin import cleanup_e2e_accounts
from app.db import LOCAL_HOSTS, normalize_database_url
from app.models.audit import AuditLog
from app.models.identity import OwnerHolder, StaffUser

pytestmark = pytest.mark.pg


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
    """A session inside a transaction that is rolled back at the end of the test."""
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False, autoflush=False)
    yield session
    session.close()
    outer.rollback()
    connection.close()


def _staff(db, email, full_name="Journey Created", status="active"):
    row = StaffUser(
        email=email,
        full_name=full_name,
        password_hash="not-a-real-hash",
        status=status,
        failed_login_count=0,
    )
    db.add(row)
    db.flush()
    return row


def _journey_account(db, digits="1797129025659"):
    return _staff(db, f"browser-{digits}@example.com")


# ---- what is found -------------------------------------------------------------------------------


def test_a_journey_account_is_found(db):
    journey = _journey_account(db)
    real = _staff(db, "owner@example.com", full_name="The Owner")
    db.flush()

    found = cleanup_e2e_accounts.find_journey_accounts(db)

    assert journey.id in {row.id for row in found}
    assert real.id not in {row.id for row in found}


def test_the_designated_owner_is_never_found(db):
    """Even a journey-shaped Owner is left alone."""
    owner = _journey_account(db)
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()

    assert cleanup_e2e_accounts.find_journey_accounts(db) == []


# ---- what the cleanup does -----------------------------------------------------------------------


def test_the_account_is_suspended_and_still_present(db):
    """Staff are disabled, never deleted: the row stays, only its status changes."""
    journey = _journey_account(db)
    db.flush()

    cleanup_e2e_accounts.cleanup_accounts(db)

    stored = db.get(StaffUser, journey.id)
    assert stored is not None, "the account was deleted; it must only be suspended"
    assert stored.status == cleanup_e2e_accounts.CLEANUP_STATUS


def test_the_audit_log_gains_one_row_per_account(db):
    journey = _journey_account(db)
    db.flush()
    before = len(db.scalars(select(AuditLog)).all())

    cleanup_e2e_accounts.cleanup_accounts(db)

    rows = db.scalars(select(AuditLog)).all()
    assert len(rows) == before + 1
    newest = rows[-1]
    assert newest.action == cleanup_e2e_accounts.ACTION_CLEANED
    assert newest.entity_id == journey.id


def test_a_dry_run_writes_nothing(db):
    journey = _journey_account(db)
    db.flush()
    before_audit = len(db.scalars(select(AuditLog)).all())

    cleanup_e2e_accounts.cleanup_accounts(db, dry_run=True)

    stored = db.get(StaffUser, journey.id)
    assert stored.status == "active"
    assert len(db.scalars(select(AuditLog)).all()) == before_audit


def test_a_real_account_is_left_alone(db):
    """A staff account the journey did not create keeps its status."""
    real = _staff(db, "someone.real@example.com", full_name="A Real Person")
    db.flush()

    cleanup_e2e_accounts.cleanup_accounts(db)

    stored = db.get(StaffUser, real.id)
    assert stored.status == "active"


def test_the_owner_account_is_untouched(db):
    owner = _staff(db, "owner@example.com", full_name="The Owner")
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()

    cleanup_e2e_accounts.cleanup_accounts(db)

    stored = db.get(StaffUser, owner.id)
    assert stored.status == "active"
