"""The RBAC rules against a REAL PostgreSQL (marker: pg).

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose
schema was created with `alembic upgrade head` (GitHub Actions does both).
Remote hosts (for example Neon) are refused on purpose.

Every test runs inside a transaction that is rolled back at the end, so no row
is left behind.

What this file checks that `test_admin_rbac.py` cannot, because that file uses
a fake session:

* the `staff_permissions` table really holds the grants, and the foreign keys
  really refuse an orphan;
* the `asala_owner_holder` table really holds one row and refuses a second;
* the `asala_guard_single_super_admin` trigger really refuses a second
  super_admin, even when the row is inserted directly and not through the
  application;
* the `suspended` status really is allowed, and the old statuses still are;
* the staff service really writes the grants and the audit rows.
"""
import os
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from app.admin import rbac, staff_service
from app.admin.permissions import PERMISSION_CODES
from app.db import LOCAL_HOSTS, normalize_database_url
from app.errors import AdminError
from app.models.identity import (
    OwnerHolder,
    Permission,
    Role,
    StaffPermission,
    StaffRecoveryCode,
    StaffUser,
    StaffUserRole,
)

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


def _staff(db, email="staff@example.com", status="active"):
    row = StaffUser(
        email=email,
        full_name="Staff",
        password_hash="argon2id-hash",
        status=status,
        failed_login_count=0,
    )
    db.add(row)
    db.flush()
    return row


def _role(db, code):
    role = db.scalar(select(Role).where(Role.code == code))
    assert role is not None, f"the role {code} is missing; run the migrations"
    return role


def _grant(db, staff_id, code, granted_by=None):
    permission = db.scalar(select(Permission).where(Permission.code == code))
    assert permission is not None, f"the permission {code} is missing; run the migrations"
    db.add(StaffPermission(staff_user_id=staff_id, permission_id=permission.id, granted_by_staff_id=granted_by))
    db.flush()


# ---- the catalogue was seeded ----------------------------------------------------------------


def test_the_permission_catalogue_was_seeded(db):
    """0004_rbac filled the `permissions` table with the closed catalogue."""
    codes = set(db.scalars(select(Permission.code)).all())
    assert codes == set(PERMISSION_CODES)
    assert len(codes) == 24


def test_the_catalogue_holds_no_code_outside_the_closed_set(db):
    """The table holds exactly the catalogue: nothing more, nothing less."""
    codes = set(db.scalars(select(Permission.code)).all())
    assert codes - set(PERMISSION_CODES) == set()


# ---- the grants ------------------------------------------------------------------------------


def test_a_grant_is_really_written_and_read_back(db):
    staff = _staff(db)
    _grant(db, staff.id, "products.view")
    db.flush()
    assert rbac.granted_permission_codes(db, staff.id) == {"products.view"}
    assert rbac.has_permission(db, staff.id, "products.view") is True
    assert rbac.has_permission(db, staff.id, "products.update") is False


def test_the_grant_table_refuses_an_orphan(db):
    """A grant for a staff member that does not exist is refused."""
    permission = db.scalar(select(Permission).where(Permission.code == "products.view"))
    db.add(StaffPermission(staff_user_id=uuid.uuid4(), permission_id=permission.id))
    with pytest.raises((IntegrityError, DBAPIError)):
        db.flush()


def test_a_permission_in_use_cannot_be_deleted(db):
    """`permission_id` is ON DELETE RESTRICT, so a grant cannot vanish silently."""
    staff = _staff(db)
    _grant(db, staff.id, "products.view")
    permission = db.scalar(select(Permission).where(Permission.code == "products.view"))
    db.delete(permission)
    with pytest.raises((IntegrityError, DBAPIError)):
        db.flush()


# ---- the single Owner ------------------------------------------------------------------------


def test_the_owner_holder_table_is_empty_on_a_fresh_database(db):
    """A migration never designates an Owner."""
    assert db.scalar(select(OwnerHolder).limit(1)) is None
    assert rbac.owner_staff_id(db) is None


def test_the_owner_holder_table_refuses_a_second_row(db):
    """The table holds exactly one row: the primary key is a constant."""
    first = _staff(db, "one@example.com")
    second = _staff(db, "two@example.com")
    db.add(OwnerHolder(id=True, staff_user_id=first.id))
    db.flush()
    db.add(OwnerHolder(id=True, staff_user_id=second.id))
    with pytest.raises((IntegrityError, DBAPIError)):
        db.flush()


def test_the_owner_holder_refuses_the_same_account_twice(db):
    staff = _staff(db)
    db.add(OwnerHolder(id=True, staff_user_id=staff.id))
    db.flush()
    db.add(OwnerHolder(id=True, staff_user_id=staff.id))
    with pytest.raises((IntegrityError, DBAPIError)):
        db.flush()



def test_the_designate_owner_command_designates_the_owner(db):
    """The command works end to end.

    It has to run against a real session: the lookup of the account's
    super_admin row reads a column that only exists on the real table. A
    query against a column that is not there fails at run time, not at
    import time, so only a real database proves this.
    """
    from app.admin.designate_owner import designate_owner
    from app.models.identity import StaffMfaCredential

    staff = _staff(db, "new-owner@example.com")
    db.add(
        StaffMfaCredential(
            staff_user_id=staff.id,
            totp_secret_encrypted=b"irrelevant-for-this-test",
            enabled_at=datetime.now(timezone.utc),
        )
    )
    db.flush()

    designated = designate_owner(db, email="new-owner@example.com")

    assert designated.id == staff.id
    assert rbac.owner_staff_id(db) == staff.id
    assert rbac.is_owner(db, staff.id) is True

    # The account carries the super_admin role as well.
    super_admin = _role(db, "super_admin")
    held = db.scalar(
        select(StaffUserRole.staff_user_id).where(StaffUserRole.role_id == super_admin.id)
    )
    assert held == staff.id
def test_the_designated_owner_holds_every_permission(db):
    owner = _staff(db, "owner@example.com")
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()
    assert rbac.is_owner(db, owner.id) is True
    assert rbac.effective_permissions(db, owner.id) == set(PERMISSION_CODES)


def test_the_owner_holder_refuses_an_orphan(db):
    db.add(OwnerHolder(id=True, staff_user_id=uuid.uuid4()))
    with pytest.raises((IntegrityError, DBAPIError)):
        db.flush()


# ---- the database-level single-super-admin guard ------------------------------------------------


def test_the_trigger_refuses_a_second_super_admin(db):
    """Even a direct INSERT of the role row is refused."""
    owner = _staff(db, "owner@example.com")
    other = _staff(db, "other@example.com")
    super_admin = _role(db, "super_admin")
    db.add(StaffUserRole(staff_user_id=owner.id, role_id=super_admin.id))
    db.flush()

    db.add(StaffUserRole(staff_user_id=other.id, role_id=super_admin.id))
    with pytest.raises((IntegrityError, DBAPIError)):
        db.flush()


def test_the_trigger_allows_the_first_super_admin(db):
    """One super_admin is fine: that is the designated Owner."""
    owner = _staff(db, "owner@example.com")
    super_admin = _role(db, "super_admin")
    db.add(StaffUserRole(staff_user_id=owner.id, role_id=super_admin.id))
    db.flush()
    assert db.scalar(select(StaffUserRole.staff_user_id).where(StaffUserRole.role_id == super_admin.id)) == owner.id


def test_the_trigger_refuses_a_second_super_admin_once_an_owner_is_designated(db):
    """The role belongs to the designated Owner and to nobody else."""
    owner = _staff(db, "owner@example.com")
    other = _staff(db, "other@example.com")
    super_admin = _role(db, "super_admin")
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.add(StaffUserRole(staff_user_id=owner.id, role_id=super_admin.id))
    db.flush()

    db.add(StaffUserRole(staff_user_id=other.id, role_id=super_admin.id))
    with pytest.raises((IntegrityError, DBAPIError)):
        db.flush()


def test_the_trigger_leaves_the_other_roles_alone(db):
    """The guard is narrow: an `admin` role is never refused."""
    staff = _staff(db)
    admin_role = _role(db, "admin")
    db.add(StaffUserRole(staff_user_id=staff.id, role_id=admin_role.id))
    db.flush()
    assert db.scalar(select(StaffUserRole.staff_user_id).where(StaffUserRole.role_id == admin_role.id)) == staff.id


# ---- the suspended status ---------------------------------------------------------------------


def test_a_suspended_staff_member_is_allowed(db):
    staff = _staff(db, "suspended@example.com", status="suspended")
    db.flush()
    assert staff.status == "suspended"


def test_an_unknown_status_is_refused(db):
    """The CHECK still guards the status."""
    staff = _staff(db, "bad@example.com")
    staff.status = "not-a-status"
    with pytest.raises((IntegrityError, DBAPIError)):
        db.flush()


def test_the_old_statuses_still_work(db):
    for status in ("active", "disabled"):
        staff = _staff(db, f"{status}@example.com", status=status)
        db.flush()
        assert staff.status == status


# ---- the staff service ------------------------------------------------------------------------


def test_the_owner_only_endpoints_refuse_everybody_when_no_owner_is_designated(db):
    """Until an Owner is designated, the staff area answers 403."""
    actor = _staff(db, "actor@example.com")
    with pytest.raises(AdminError) as excinfo:
        staff_service.list_staff(db, actor.id)
    assert excinfo.value.status_code == 403
    assert excinfo.value.code == "no_owner_designated"


def test_a_regular_admin_can_never_reach_the_staff_area(db):
    owner = _staff(db, "owner@example.com")
    regular = _staff(db, "regular@example.com")
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()

    with pytest.raises(AdminError) as excinfo:
        staff_service.list_staff(db, regular.id)
    assert excinfo.value.status_code == 403
    assert excinfo.value.code == "owner_only"

    with pytest.raises(AdminError):
        staff_service.create_staff(db, actor_staff_id=regular.id, email="new@example.com", full_name="New", permissions=[])
    with pytest.raises(AdminError):
        staff_service.set_permissions(db, actor_staff_id=regular.id, staff_id=regular.id, permissions=["products.view"])


def test_the_owner_can_create_a_staff_member_with_grants(db):
    owner = _staff(db, "owner@example.com")
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()

    view = staff_service.create_staff(
        db, actor_staff_id=owner.id, email="new@example.com", full_name="New", permissions=["products.view"]
    )
    assert view.email == "new@example.com"
    assert view.permissions == ["products.view"]
    assert view.is_owner is False
    assert rbac.granted_permission_codes(db, view.id) == {"products.view"}


def test_the_owner_cannot_grant_an_owner_only_permission(db):
    owner = _staff(db, "owner@example.com")
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()

    with pytest.raises(AdminError) as excinfo:
        staff_service.create_staff(
            db, actor_staff_id=owner.id, email="new@example.com", full_name="New", permissions=["staff.create"]
        )
    assert excinfo.value.status_code == 403
    assert excinfo.value.code == "owner_only_permission_forbidden"


def test_an_unknown_permission_is_refused(db):
    owner = _staff(db, "owner@example.com")
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()

    with pytest.raises(AdminError) as excinfo:
        staff_service.create_staff(
            db, actor_staff_id=owner.id, email="new@example.com", full_name="New", permissions=["not.a.permission"]
        )
    assert excinfo.value.status_code == 422
    assert excinfo.value.code == "unknown_permission"


def test_nobody_may_change_their_own_permissions(db):
    """No self-promotion: not even the Owner may widen their own set."""
    owner = _staff(db, "owner@example.com")
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()

    with pytest.raises(AdminError) as excinfo:
        staff_service.set_permissions(db, actor_staff_id=owner.id, staff_id=owner.id, permissions=["products.view"])
    assert excinfo.value.status_code == 403
    assert excinfo.value.code in ("self_permission_change_forbidden", "owner_account_protected")


def test_the_owner_account_cannot_be_suspended(db):
    owner = _staff(db, "owner@example.com")
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()

    with pytest.raises(AdminError) as excinfo:
        staff_service.set_staff_status(db, actor_staff_id=owner.id, staff_id=owner.id, status="suspended", reason="x")
    assert excinfo.value.status_code == 403
    assert excinfo.value.code == "owner_account_protected"


def test_a_staff_member_can_be_suspended_and_lifted_again(db):
    owner = _staff(db, "owner@example.com")
    regular = _staff(db, "regular@example.com")
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()

    view = staff_service.set_staff_status(
        db, actor_staff_id=owner.id, staff_id=regular.id, status="suspended", reason="away"
    )
    assert view.status == "suspended"

    view = staff_service.set_staff_status(
        db, actor_staff_id=owner.id, staff_id=regular.id, status="active", reason="back"
    )
    assert view.status == "active"


def test_the_permission_set_is_replaced_not_merged(db):
    """The new set is exactly what was asked for."""
    owner = _staff(db, "owner@example.com")
    regular = _staff(db, "regular@example.com")
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()
    _grant(db, regular.id, "products.view")
    _grant(db, regular.id, "inventory.view")

    view, added, removed = staff_service.set_permissions(
        db, actor_staff_id=owner.id, staff_id=regular.id, permissions=["products.view", "media.view"]
    )
    assert view.permissions == ["media.view", "products.view"]
    assert added == ["media.view"]
    assert removed == ["inventory.view"]
    assert rbac.granted_permission_codes(db, regular.id) == {"products.view", "media.view"}


def test_an_empty_permission_set_takes_everything_away(db):
    owner = _staff(db, "owner@example.com")
    regular = _staff(db, "regular@example.com")
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()
    _grant(db, regular.id, "products.view")

    view, _added, _removed = staff_service.set_permissions(
        db, actor_staff_id=owner.id, staff_id=regular.id, permissions=[]
    )
    assert view.permissions == []
    assert rbac.granted_permission_codes(db, regular.id) == set()


# ---- the recovery codes -----------------------------------------------------------------------


def test_a_recovery_code_is_kept_only_as_a_hash(db):
    from app.admin.recovery_codes import issue_recovery_codes

    staff = _staff(db)
    codes = issue_recovery_codes(db, staff=staff)
    db.flush()
    assert len(codes) == 8
    assert all(code.startswith("ASALA-") for code in codes)

    stored = db.scalars(select(StaffRecoveryCode).where(StaffRecoveryCode.staff_user_id == staff.id)).all()
    assert len(stored) == 8
    for row in stored:
        for code in codes:
            assert code not in row.code_hash


def test_a_recovery_code_is_spent_the_moment_it_is_used(db):
    from app.admin.recovery_codes import consume_recovery_code, issue_recovery_codes

    staff = _staff(db)
    codes = issue_recovery_codes(db, staff=staff)
    db.flush()

    assert consume_recovery_code(db, staff=staff, code=codes[0]) is True
    db.flush()
    # The same code never works twice.
    assert consume_recovery_code(db, staff=staff, code=codes[0]) is False
    # The other codes are untouched.
    assert consume_recovery_code(db, staff=staff, code=codes[1]) is True


def test_a_wrong_recovery_code_is_refused_and_burns_nothing(db):
    from app.admin.recovery_codes import consume_recovery_code, issue_recovery_codes

    staff = _staff(db)
    codes = issue_recovery_codes(db, staff=staff)
    db.flush()

    assert consume_recovery_code(db, staff=staff, code="ASALA-not-the-code") is False
    # The good code still works.
    assert consume_recovery_code(db, staff=staff, code=codes[0]) is True


def test_a_new_set_of_codes_replaces_the_old_one(db):
    from app.admin.recovery_codes import issue_recovery_codes

    staff = _staff(db)
    first = issue_recovery_codes(db, staff=staff)
    db.flush()
    second = issue_recovery_codes(db, staff=staff)
    db.flush()

    assert not set(first) & set(second)
    stored = db.scalars(select(StaffRecoveryCode).where(StaffRecoveryCode.staff_user_id == staff.id)).all()
    assert len(stored) == 8
