"""The reserved permissions against a REAL PostgreSQL (marker: pg).

Needs ASALA_TEST_DATABASE_URL pointing at a LOCAL, disposable database whose
schema was created with `alembic upgrade head` (GitHub Actions does both).
Remote hosts (for example Neon) are refused on purpose.

What this file proves that the unit tests cannot, because those use a fake
session:

* the reserved codes really are in the `permissions` table, so the catalogue
  is complete;
* the refusal happens **before** the write: no row ever reaches
  `staff_permissions`;
* a grant of a reserved code leaves the table exactly as it was;
* the Owner's own account still holds every permission, reserved ones
  included, and is still refused when it tries to grant one;
* a reserved row written directly with SQL confers no access, so it can never
  be used to escalate.
"""
import os

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.admin import rbac, staff_service
from app.admin.permissions import (
    GRANTABLE_PERMISSION_CODES,
    GRANTABLE_STAFF_PERMISSION_CODES,
    PERMISSION_CODES,
    RESERVED_FUTURE_PERMISSION_CODES,
)
from app.db import LOCAL_HOSTS, normalize_database_url
from app.errors import AdminError
from app.models.identity import (
    OwnerHolder,
    Permission,
    Role,
    StaffPermission,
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
        password_hash="not-a-real-hash",
        status=status,
        failed_login_count=0,
    )
    db.add(row)
    db.flush()
    return row


def _owner(db, email="owner@example.com"):
    """A staff account that is the designated Owner."""
    owner = _staff(db, email)
    db.add(OwnerHolder(id=True, staff_user_id=owner.id))
    db.flush()
    return owner


def _grants(db, staff_id):
    """The permission codes really granted to one account."""
    rows = db.execute(
        select(Permission.code)
        .join(StaffPermission, StaffPermission.permission_id == Permission.id)
        .where(StaffPermission.staff_user_id == staff_id)
    ).all()
    return {row[0] for row in rows}


# ---- the catalogue is complete -----------------------------------------------------------------


def test_the_reserved_codes_are_in_the_permissions_table(db):
    """The codes are held back, not removed: the catalogue is whole."""
    seeded = set(db.scalars(select(Permission.code)).all())
    assert RESERVED_FUTURE_PERMISSION_CODES <= seeded
    assert seeded == set(PERMISSION_CODES)


def test_the_reserved_codes_are_not_in_the_grantable_set(db):
    assert not (RESERVED_FUTURE_PERMISSION_CODES & GRANTABLE_PERMISSION_CODES)


# ---- a grant of a reserved code is refused ------------------------------------------------------


def test_creating_a_staff_member_with_a_reserved_code_is_refused(db):
    """The create route refuses it, and writes nothing."""
    owner = _owner(db)

    with pytest.raises(AdminError) as caught:
        staff_service.create_staff(
            db,
            actor_staff_id=owner.id,
            email="new@example.com",
            full_name="New",
            permissions=["shipments.manage"],
        )
    assert caught.value.code == "reserved_permission_forbidden"
    assert caught.value.status_code == 403

    created = db.scalar(select(StaffUser).where(StaffUser.email == "new@example.com"))
    assert created is None, "the account was created despite the refusal"


def test_replacing_the_permissions_with_a_reserved_code_is_refused(db):
    """The replace route refuses it, and the old set is untouched."""
    owner = _owner(db)
    staff = _staff(db, "regular@example.com")
    staff_service.set_permissions(
        db, actor_staff_id=owner.id, staff_id=staff.id, permissions=["products.view"]
    )
    assert _grants(db, staff.id) == {"products.view"}

    with pytest.raises(AdminError) as caught:
        staff_service.set_permissions(
            db,
            actor_staff_id=owner.id,
            staff_id=staff.id,
            permissions=["products.view", "shipments.manage"],
        )
    assert caught.value.code == "reserved_permission_forbidden"
    assert caught.value.status_code == 403
    assert _grants(db, staff.id) == {"products.view"}, "the set was changed despite the refusal"


def test_the_owner_is_refused_when_it_tries_to_grant_a_reserved_code(db):
    """The Owner holds every permission, but may not grant a reserved one."""
    owner = _owner(db)
    staff = _staff(db, "regular@example.com")

    with pytest.raises(AdminError) as caught:
        staff_service.set_permissions(
            db, actor_staff_id=owner.id, staff_id=staff.id, permissions=["shipments.manage"]
        )
    assert caught.value.code == "reserved_permission_forbidden"
    assert _grants(db, staff.id) == set()


def test_no_row_reaches_staff_permissions_for_a_reserved_code(db):
    """The refusal happens before the write, so the table is never touched."""
    owner = _owner(db)
    staff = _staff(db, "regular@example.com")

    with pytest.raises(AdminError):
        staff_service.set_permissions(
            db, actor_staff_id=owner.id, staff_id=staff.id, permissions=["shipments.manage"]
        )
    db.flush()
    assert _grants(db, staff.id) == set()


def test_every_reserved_code_is_refused_by_the_service(db):
    owner = _owner(db)
    staff = _staff(db, "regular@example.com")
    for code in RESERVED_FUTURE_PERMISSION_CODES:
        with pytest.raises(AdminError) as caught:
            staff_service.set_permissions(
                db, actor_staff_id=owner.id, staff_id=staff.id, permissions=[code]
            )
        assert caught.value.code == "reserved_permission_forbidden", code


def test_a_grantable_code_is_still_accepted(db):
    """The rule holds back one code and no more."""
    owner = _owner(db)
    staff = _staff(db, "regular@example.com")

    staff_service.set_permissions(
        db, actor_staff_id=owner.id, staff_id=staff.id, permissions=["products.view", "media.update"]
    )
    assert _grants(db, staff.id) == {"products.view", "media.update"}


def test_the_m8_codes_can_be_granted_and_then_hold_access(db):
    """The five codes M8 activated are grantable, and a grant really confers access.

    This is the end-to-end proof of the activation: the code is written to
    `staff_permissions` and `rbac.has_permission` then answers True.
    """
    owner = _owner(db)
    staff = _staff(db, "regular@example.com")

    staff_service.set_permissions(
        db,
        actor_staff_id=owner.id,
        staff_id=staff.id,
        permissions=["orders.view", "orders.update", "orders.cancel", "payments.view", "payments.verify"],
    )

    assert _grants(db, staff.id) == {
        "orders.view",
        "orders.update",
        "orders.cancel",
        "payments.view",
        "payments.verify",
    }
    for code in ("orders.view", "orders.update", "orders.cancel", "payments.view", "payments.verify"):
        assert rbac.has_permission(db, staff.id, code) is True, code

    # The shipment code was never asked for and is still not there.
    assert rbac.has_permission(db, staff.id, "shipments.manage") is False
    assert "shipments.manage" not in rbac.effective_permissions(db, staff.id)


def test_a_reserved_code_is_still_refused_when_mixed_with_activated_ones(db):
    """One reserved code in the set refuses the whole grant, activated codes included."""
    owner = _owner(db)
    staff = _staff(db, "regular@example.com")

    with pytest.raises(AdminError) as caught:
        staff_service.set_permissions(
            db,
            actor_staff_id=owner.id,
            staff_id=staff.id,
            permissions=["orders.view", "shipments.manage"],
        )
    assert caught.value.code == "reserved_permission_forbidden"
    assert _grants(db, staff.id) == set()


# ---- the Owner's own authority is unchanged ----------------------------------------------------


def test_the_owner_still_holds_every_permission(db):
    """The Owner's implicit authority is untouched: all 24, reserved ones included."""
    owner = _owner(db)
    assert rbac.effective_permissions(db, owner.id) == set(PERMISSION_CODES)
    assert rbac.has_permission(db, owner.id, "orders.view") is True
    assert rbac.has_permission(db, owner.id, "payments.verify") is True


def test_the_owner_row_carries_no_grant_rows(db):
    """The Owner holds the catalogue through the owner row, not through grants."""
    owner = _owner(db)
    assert _grants(db, owner.id) == set()


def test_the_owner_row_is_still_the_only_holder_of_super_admin(db):
    """The database guard still works: a second super_admin is refused."""
    role = db.scalar(select(Role).where(Role.code == "super_admin"))
    assert role is not None
    owner = _owner(db)
    db.add(StaffUserRole(staff_user_id=owner.id, role_id=role.id))
    db.flush()
    other = _staff(db, "second@example.com")
    db.add(StaffUserRole(staff_user_id=other.id, role_id=role.id))
    with pytest.raises(Exception):
        db.flush()


# ---- a reserved row written directly confers no access ------------------------------------------


def test_a_reserved_grant_row_written_by_hand_confers_no_access(db):
    """The defence in depth: a row inserted with SQL still grants nothing.

    The write path refuses the code, and the read path refuses to honour it.
    So even a row that got in by another route cannot be used to escalate.
    """
    staff = _staff(db, "regular@example.com")
    permission = db.scalar(select(Permission).where(Permission.code == "shipments.manage"))
    assert permission is not None
    db.add(StaffPermission(staff_user_id=staff.id, permission_id=permission.id))
    db.flush()

    # The row is really there.
    assert "shipments.manage" in _grants(db, staff.id)
    # But it confers nothing.
    assert rbac.has_permission(db, staff.id, "shipments.manage") is False
    assert "shipments.manage" not in rbac.effective_permissions(db, staff.id)


def test_a_reserved_row_does_not_survive_the_next_grant(db):
    """The next save replaces the set, so a stray reserved row is cleaned up."""
    owner = _owner(db)
    staff = _staff(db, "regular@example.com")
    permission = db.scalar(select(Permission).where(Permission.code == "shipments.manage"))
    db.add(StaffPermission(staff_user_id=staff.id, permission_id=permission.id))
    db.flush()

    staff_service.set_permissions(
        db, actor_staff_id=owner.id, staff_id=staff.id, permissions=["products.view"]
    )
    assert _grants(db, staff.id) == {"products.view"}


# ---- the API itself refuses them ----------------------------------------------------------------


def test_the_api_refuses_a_reserved_code_for_a_signed_in_owner(db):
    """The real HTTP answer, with a real Owner session against the real database.

    This is the rule that matters most: the Owner is the one account that may
    grant permissions, so it is the one account that could grant a reserved
    code. The API answers 403 and writes nothing.
    """
    from datetime import datetime, timedelta, timezone

    from fastapi.testclient import TestClient

    from app.admin.tokens import token_hash
    from app.deps import get_write_session
    from app.main import app
    from app.models.identity import AuthSession

    owner = _owner(db)
    role = db.scalar(select(Role).where(Role.code == "super_admin"))
    db.add(StaffUserRole(staff_user_id=owner.id, role_id=role.id))
    db.flush()

    # A real session row for the Owner. Only the hash of the token is stored.
    raw_token = "a-real-looking-session-token-for-the-test"
    db.add(
        AuthSession(
            customer_id=None,
            staff_user_id=owner.id,
            refresh_token_hash=token_hash(raw_token),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            revoked_at=None,
            user_agent=None,
        )
    )
    db.flush()

    def write_session():
        yield db

    app.dependency_overrides[get_write_session] = write_session
    try:
        client = TestClient(app)
        headers = {"Authorization": f"Bearer {raw_token}"}

        created = client.post(
            "/api/admin/staff",
            json={
                "email": "reserved@example.com",
                "fullName": "Reserved",
                "permissions": ["shipments.manage"],
            },
            headers=headers,
        )
        assert created.status_code == 403, created.text
        assert created.json()["code"] == "reserved_permission_forbidden"

        regular = _staff(db, "regular@example.com")
        replaced = client.put(
            f"/api/admin/staff/{regular.id}/permissions",
            json={"permissions": ["products.view", "shipments.manage"]},
            headers=headers,
        )
        assert replaced.status_code == 403, replaced.text
        assert replaced.json()["code"] == "reserved_permission_forbidden"

        # Nothing was written.
        assert db.scalar(select(StaffUser).where(StaffUser.email == "reserved@example.com")) is None
        assert _grants(db, regular.id) == set()
    finally:
        app.dependency_overrides.clear()



def test_the_catalogue_endpoint_marks_the_reserved_codes(db):
    """The browser is told which codes are reserved.

    The staff manager hides the reserved codes from the picker by reading the
    `reserved` flag off this endpoint. If the endpoint drops the flag, the
    picker offers codes the server will refuse, and the Owner gets a 403 on
    save. So the flag has to survive the trip through the API.
    """
    from datetime import datetime, timedelta, timezone

    from fastapi.testclient import TestClient

    from app.admin.tokens import token_hash
    from app.deps import get_write_session
    from app.main import app
    from app.models.identity import AuthSession

    owner = _owner(db)
    role = db.scalar(select(Role).where(Role.code == "super_admin"))
    db.add(StaffUserRole(staff_user_id=owner.id, role_id=role.id))
    db.flush()

    raw_token = "catalogue-owner-token"
    db.add(
        AuthSession(
            customer_id=None,
            staff_user_id=owner.id,
            refresh_token_hash=token_hash(raw_token),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            revoked_at=None,
            user_agent=None,
        )
    )
    db.flush()

    def write_session():
        yield db

    app.dependency_overrides[get_write_session] = write_session
    try:
        client = TestClient(app)
        headers = {"Authorization": f"Bearer {raw_token}"}

        response = client.get("/api/admin/staff/permissions", headers=headers)
        assert response.status_code == 200, response.text
        permissions = response.json()["permissions"]

        # The catalogue is still closed at 24.
        assert len(permissions) == 24

        marked = {item["code"] for item in permissions if item["reserved"] is True}
        assert marked == set(RESERVED_FUTURE_PERMISSION_CODES)

        # No code outside the reserved set may claim to be reserved.
        for item in permissions:
            if item["code"] not in RESERVED_FUTURE_PERMISSION_CODES:
                assert item["reserved"] is False, item

        # The codes the picker offers are the staff ones: no owner-only code and
        # no reserved code is marked as offerable.
        offerable = {item["code"] for item in permissions if not item["ownerOnly"] and not item["reserved"]}
        assert offerable == GRANTABLE_STAFF_PERMISSION_CODES
    finally:
        app.dependency_overrides.clear()
