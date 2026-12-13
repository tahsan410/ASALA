"""The E2E account cleanup (the browser journey's leftovers).

The journey creates one staff account per run, named `browser-<digits>@example.com`.
The cleanup puts them out of the way without touching anything else.

What matters here is the boundary. The command must:

* refuse to run against the production Neon database, a pooled host, or
  `ASALA_APP_ENV=production`;
* suspend only the accounts the journey created, never a real account;
* never touch the designated Owner;
* suspend rather than delete, because a staff account is a record;
* write every change to the append-only audit log.
"""
import os
import uuid

import pytest
from sqlalchemy.engine import make_url

from app.admin import cleanup_e2e_accounts
from app.admin.db_guard import UnsafeDatabaseTarget
from app.config import get_settings


class FakeStaff:
    def __init__(self, email, status="active", staff_id=None):
        self.id = staff_id or uuid.uuid4()
        self.email = email
        self.status = status
        self.full_name = "Staff"


class FakeSession:
    """The stand-in for the database session."""

    def __init__(self, staff=None, owner_id=None):
        self.staff = staff if staff is not None else []
        self.owner_id = owner_id
        self.added = []
        self.committed = 0

    def scalars(self, statement):
        return self.staff

    def scalar(self, statement):
        """The owner lookup: `owner_staff_id` asks for a single value."""
        return self.owner_id

    def add(self, row):
        self.added.append(row)

    def commit(self):
        self.committed += 1

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


# ---- the pattern ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "email",
    [
        "browser-1797129025659@example.com",
        "browser-1700000000000@example.com",
    ],
)
def test_a_journey_address_is_recognised(email):
    assert cleanup_e2e_accounts.JOURNEY_EMAIL_PATTERN.match(email)


@pytest.mark.parametrize(
    "email",
    [
        "owner@example.com",
        "staff@example.com",
        "journey-created@example.com",
        "browser@example.com",
        "browser-123@example.com",
        "browser-1797129025659@company.com",
        "browser-1797129025659@example.com.evil.test",
        "notbrowser-1797129025659@example.com",
        "browser-1797129025659X@example.com",
    ],
)
def test_a_real_address_is_not_recognised(email):
    """A real account, or anything that only looks like a journey account, is left alone."""
    assert not cleanup_e2e_accounts.JOURNEY_EMAIL_PATTERN.match(email)


# ---- what is found and what is not ----------------------------------------------------------------


def test_only_the_journey_accounts_are_found():
    journey = FakeStaff("browser-1797129025659@example.com")
    real = FakeStaff("owner@example.com")
    other = FakeStaff("journey-created@example.com")
    session = FakeSession(staff=[journey, real, other])

    found = cleanup_e2e_accounts.find_journey_accounts(session)

    assert [row.email for row in found] == ["browser-1797129025659@example.com"]


def test_the_owner_is_never_collected():
    """The designated Owner is skipped even when it matches the pattern."""
    owner = FakeStaff("browser-1797129025659@example.com")
    session = FakeSession(staff=[owner], owner_id=owner.id)

    assert cleanup_e2e_accounts.find_journey_accounts(session) == []


def test_nothing_is_found_in_an_empty_database():
    assert cleanup_e2e_accounts.find_journey_accounts(FakeSession(staff=[])) == []


# ---- what the cleanup does ------------------------------------------------------------------------


def test_a_journey_account_is_suspended_and_not_deleted():
    journey = FakeStaff("browser-1797129025659@example.com")
    session = FakeSession(staff=[journey])

    cleanup_e2e_accounts.cleanup_accounts(session)

    assert journey.status == cleanup_e2e_accounts.CLEANUP_STATUS
    assert cleanup_e2e_accounts.CLEANUP_STATUS == "disabled"


def test_a_dry_run_changes_nothing():
    journey = FakeStaff("browser-1797129025659@example.com", status="active")
    session = FakeSession(staff=[journey])

    cleanup_e2e_accounts.cleanup_accounts(session, dry_run=True)

    assert journey.status == "active"
    assert session.committed == 0


def test_every_change_is_written_to_the_audit_log():
    journey = FakeStaff("browser-1797129025659@example.com")
    session = FakeSession(staff=[journey])

    cleanup_e2e_accounts.cleanup_accounts(session)

    assert len(session.added) == 1
    row = session.added[0]
    assert row.action == cleanup_e2e_accounts.ACTION_CLEANED
    assert row.entity_id == journey.id
    assert row.before == {"status": "active"}
    assert row.after["status"] == cleanup_e2e_accounts.CLEANUP_STATUS
    assert session.committed == 1


# ---- the database guard ---------------------------------------------------------------------------


def test_the_command_refuses_an_unsafe_target(monkeypatch):
    """A Neon (or otherwise unproven) target is refused before anything is written."""

    def refuse():
        raise UnsafeDatabaseTarget("Refused: the target host is a Neon host.")

    monkeypatch.setattr(cleanup_e2e_accounts, "assert_safe_target", refuse)
    monkeypatch.setattr(
        "sys.argv",
        ["cleanup_e2e_accounts", "--confirm"],
    )

    assert cleanup_e2e_accounts.main() == 1


def test_a_named_local_database_still_goes_through_the_guard(monkeypatch):
    """`--database` picks the target, but the guard still has the last word."""
    seen = {}

    def guard():
        seen["allowed"] = os.environ.get("ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE")
        seen["url"] = os.environ.get("ASALA_ADMIN_BOOTSTRAP_DATABASE_URL")
        raise UnsafeDatabaseTarget("Refused: the target host is a Neon host.")

    monkeypatch.setattr(cleanup_e2e_accounts, "assert_safe_target", guard)
    monkeypatch.setattr(
        cleanup_e2e_accounts,
        "local_target",
        lambda database: "postgresql+psycopg://postgres@127.0.0.1:5432/" + database,
    )
    monkeypatch.setattr("sys.argv", ["cleanup_e2e_accounts", "--database=asala_rbac_test"])

    assert cleanup_e2e_accounts.main() == 1
    assert seen["allowed"] == "asala_rbac_test"
    assert seen["url"].endswith("/asala_rbac_test")


def test_the_local_target_keeps_the_configured_credentials(monkeypatch):
    """The password comes from the app's own setting, not from the command line."""
    monkeypatch.setenv("ASALA_DATABASE_URL", "postgresql+psycopg://user:secret@127.0.0.1:5432/asala_m5_test")
    get_settings.cache_clear()
    try:
        url = cleanup_e2e_accounts.local_target("asala_rbac_test")
    finally:
        get_settings.cache_clear()
    assert "asala_rbac_test" in url
    assert "secret" in url
    assert "asala_m5_test" not in url


def test_an_unknown_argument_is_refused(monkeypatch):
    monkeypatch.setattr("sys.argv", ["cleanup_e2e_accounts", "--wipe-everything"])
    assert cleanup_e2e_accounts.main() == 1


def test_the_command_cancels_without_confirm(monkeypatch, capsys):
    """Without --confirm nothing is changed."""
    journey = FakeStaff("browser-1797129025659@example.com")
    session = FakeSession(staff=[journey])

    class FakeEngine:
        def dispose(self):
            pass

    fake_url = make_url("postgresql+psycopg://postgres@127.0.0.1:5432/asala_rbac_test")
    monkeypatch.setattr(
        cleanup_e2e_accounts,
        "assert_safe_target",
        lambda: (fake_url, FakeEngine()),
    )
    monkeypatch.setattr(cleanup_e2e_accounts, "Session", lambda engine: session)
    monkeypatch.setattr("sys.argv", ["cleanup_e2e_accounts"])

    assert cleanup_e2e_accounts.main() == 1
    assert journey.status == "active"
    assert session.committed == 0
    assert "Cancelled" in capsys.readouterr().out


def test_the_command_cleans_with_confirm(monkeypatch):
    journey = FakeStaff("browser-1797129025659@example.com")
    session = FakeSession(staff=[journey])

    class FakeEngine:
        def dispose(self):
            pass

    fake_url = make_url("postgresql+psycopg://postgres@127.0.0.1:5432/asala_rbac_test")
    monkeypatch.setattr(
        cleanup_e2e_accounts,
        "assert_safe_target",
        lambda: (fake_url, FakeEngine()),
    )
    monkeypatch.setattr(cleanup_e2e_accounts, "Session", lambda engine: session)
    monkeypatch.setattr("sys.argv", ["cleanup_e2e_accounts", "--confirm"])

    assert cleanup_e2e_accounts.main() == 0
    assert journey.status == cleanup_e2e_accounts.CLEANUP_STATUS
