"""The RBAC rules: the permission catalogue, the Owner and the refusal of escalation.

These tests do not use a database. They exercise the pure rules:

* the catalogue is closed, and the Owner-only codes are named;
* the Owner holds everything, everybody else holds exactly what was granted;
* a regular Admin can never hold a `staff.*` permission;
* nobody can change their own permissions, and nobody can delegate;
* the Owner account itself is protected.

The PostgreSQL-backed behaviour (the real trigger, the real constraints) is in
`test_admin_rbac_pg.py`.
"""
import uuid

import pytest

from app.admin import rbac
from app.admin.permissions import (
    ALL_PERMISSIONS,
    GRANTABLE_STAFF_PERMISSION_CODES,
    OWNER_ONLY_PERMISSION_CODES,
    PERMISSION_CODES,
    RESERVED_PERMISSION_CODES,
    is_known_permission,
    is_owner_only,
    unknown_permissions,
)
from app.errors import AdminError


# ---- the catalogue ------------------------------------------------------------------------


def test_the_catalogue_holds_twenty_four_codes():
    assert len(ALL_PERMISSIONS) == 24
    assert len(PERMISSION_CODES) == 24


def test_every_code_is_unique():
    codes = [permission.code for permission in ALL_PERMISSIONS]
    assert len(codes) == len(set(codes))


def test_the_codes_are_dotted_lowercase_names():
    for permission in ALL_PERMISSIONS:
        assert "." in permission.code, permission.code
        assert permission.code == permission.code.lower()
        assert " " not in permission.code


def test_media_update_is_in_the_catalogue():
    """The Owner decided to add `media.update` as the last key."""
    assert "media.update" in PERMISSION_CODES
    assert is_known_permission("media.update")


def test_the_staff_and_reserved_sets_partition_the_catalogue():
    assert GRANTABLE_STAFF_PERMISSION_CODES | RESERVED_PERMISSION_CODES == PERMISSION_CODES
    assert not (GRANTABLE_STAFF_PERMISSION_CODES & RESERVED_PERMISSION_CODES)


def test_the_staff_permissions_are_owner_only():
    """All four `staff.*` codes may only sit on the Owner's account."""
    staff_codes = {code for code in PERMISSION_CODES if code.startswith("staff.")}
    assert staff_codes == {"staff.view", "staff.create", "staff.update", "staff.suspend"}
    assert staff_codes <= OWNER_ONLY_PERMISSION_CODES
    for code in staff_codes:
        assert is_owner_only(code)


def test_the_settings_and_audit_permissions_are_owner_only():
    assert "settings.manage" in OWNER_ONLY_PERMISSION_CODES
    assert "audit.view" in OWNER_ONLY_PERMISSION_CODES


def test_the_owner_only_codes_are_never_in_the_staff_set():
    """A regular Admin never holds a staff-management permission."""
    assert not (GRANTABLE_STAFF_PERMISSION_CODES & OWNER_ONLY_PERMISSION_CODES)


def test_an_unknown_code_is_never_known():
    assert not is_known_permission("staff.delete_everything")
    assert not is_known_permission("")
    assert not is_known_permission("media.manage")


def test_unknown_permissions_lists_only_what_is_unknown():
    assert unknown_permissions(["products.view", "nope", "also.nope"]) == ["also.nope", "nope"]
    assert unknown_permissions([]) == []
    assert unknown_permissions("not a list") == []


# ---- the resolution ------------------------------------------------------------------------


class FakeSession:
    """The stand-in for the database session.

    It knows the designated Owner and the explicit grants of one account.
    """

    def __init__(self, *, owner_id=None, grants=None):
        self.owner_id = owner_id
        self.grants = dict(grants or {})

    def scalar(self, *args, **kwargs):
        # The Owner lookup.
        return self.owner_id

    def execute(self, *args, **kwargs):
        # The staff id is a bound parameter of the statement, so it is read
        # back out of the query rather than from the session.
        staff_id = _bound_staff_id(args[0]) if args else None
        return FakeExecute(rows=[(code,) for code in sorted(self.grants.get(staff_id, set()))])

    def get(self, model, key):
        return None

    def _staff_id(self):
        return self.current_staff_id

    current_staff_id = None


def _bound_staff_id(statement) -> uuid.UUID | None:
    """The staff id the statement is asking about."""
    for parameter in statement.compile().params.values():
        if isinstance(parameter, uuid.UUID):
            return parameter
    return None


class FakeExecute:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def all(self):
        return self.rows


def _session(owner_id=None, grants=None, staff_id=None):
    session = FakeSession(owner_id=owner_id, grants=grants or {})
    session.current_staff_id = staff_id
    return session


# ---- the Owner ------------------------------------------------------------------------------


def test_no_owner_means_nobody_is_the_owner():
    session = _session(owner_id=None)
    assert rbac.owner_staff_id(session) is None
    assert rbac.is_owner(session, uuid.uuid4()) is False


def test_the_owner_holds_every_permission():
    owner_id = uuid.uuid4()
    session = _session(owner_id=owner_id, staff_id=owner_id)
    assert rbac.is_owner(session, owner_id) is True
    assert rbac.effective_permissions(session, owner_id) == set(PERMISSION_CODES)


def test_the_owner_holds_every_permission_without_a_single_grant():
    """The Owner's access comes from the row, not from the grant table."""
    owner_id = uuid.uuid4()
    session = _session(owner_id=owner_id, grants={owner_id: set()}, staff_id=owner_id)
    assert rbac.has_permission(session, owner_id, "settings.manage") is True
    assert rbac.has_permission(session, owner_id, "audit.view") is True


def test_a_regular_admin_holds_only_what_was_granted():
    staff_id = uuid.uuid4()
    session = _session(owner_id=uuid.uuid4(), grants={staff_id: {"products.view", "inventory.view"}}, staff_id=staff_id)
    assert rbac.effective_permissions(session, staff_id) == {"products.view", "inventory.view"}
    assert rbac.has_permission(session, staff_id, "products.view") is True
    assert rbac.has_permission(session, staff_id, "products.update") is False


def test_a_regular_admin_with_no_grants_holds_nothing():
    staff_id = uuid.uuid4()
    session = _session(owner_id=uuid.uuid4(), grants={}, staff_id=staff_id)
    assert rbac.effective_permissions(session, staff_id) == set()


def test_an_unknown_permission_code_is_never_granted():
    """Even a grant row that names a code outside the catalogue counts for nothing."""
    staff_id = uuid.uuid4()
    session = _session(owner_id=uuid.uuid4(), grants={staff_id: {"products.view", "totally.made.up"}}, staff_id=staff_id)
    assert rbac.effective_permissions(session, staff_id) == {"products.view"}
    assert rbac.has_permission(session, staff_id, "totally.made.up") is False


# ---- the Owner-only boundary ----------------------------------------------------------------


def test_require_owner_refuses_everybody_when_no_owner_is_designated():
    """Until an Owner is designated, every Owner-only endpoint answers 403."""
    session = _session(owner_id=None)
    with pytest.raises(AdminError) as excinfo:
        rbac.require_owner(session, uuid.uuid4())
    assert excinfo.value.status_code == 403
    assert excinfo.value.code == "no_owner_designated"


def test_require_owner_refuses_a_regular_admin():
    owner_id = uuid.uuid4()
    other_id = uuid.uuid4()
    session = _session(owner_id=owner_id)
    with pytest.raises(AdminError) as excinfo:
        rbac.require_owner(session, other_id)
    assert excinfo.value.status_code == 403
    assert excinfo.value.code == "owner_only"


def test_require_owner_returns_the_owner_id():
    owner_id = uuid.uuid4()
    session = _session(owner_id=owner_id)
    assert rbac.require_owner(session, owner_id) == owner_id


# ---- the permission groups -------------------------------------------------------------------


def test_the_groups_only_ever_name_catalogue_codes():
    from app.admin.permissions import PERMISSION_GROUPS

    for group in PERMISSION_GROUPS:
        for code in group.permissions:
            assert code in PERMISSION_CODES, (group.code, code)


def test_no_group_carries_a_staff_permission():
    """A preset must never be a way to hand out staff-management access."""
    from app.admin.permissions import PERMISSION_GROUPS

    for group in PERMISSION_GROUPS:
        for code in group.permissions:
            assert not code.startswith("staff."), (group.code, code)
            assert code not in OWNER_ONLY_PERMISSION_CODES, (group.code, code)


def test_a_group_expands_to_plain_codes():
    from app.admin.permissions import group_permissions

    codes = group_permissions("media_manager")
    assert set(codes) <= PERMISSION_CODES
    assert group_permissions("no_such_group") == ()


# ---- the owner-only list ---------------------------------------------------------------------


def test_the_owner_only_list_matches_the_catalogue():
    from app.admin.rbac import owner_only_permission_codes

    assert owner_only_permission_codes() == OWNER_ONLY_PERMISSION_CODES
