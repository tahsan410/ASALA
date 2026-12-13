"""Who may do what: the resolution of a caller's effective permissions.

The rules, in the order they are applied:

* **The Owner has every permission.** The Owner's account is named by the one
  row of `asala_owner_holder`. The Owner bypasses the individual assignment,
  but the bypass is not a way around authentication: the Owner still needs a
  live session, and every write is still audited.
* **Nobody else has a permission the Owner-only list names.** A regular Admin
  can never hold `staff.create`, `staff.update`, `staff.suspend`, `staff.view`,
  `settings.manage` or `audit.view`. So a regular Admin can never create an
  account, never grant a permission and never change anybody's access.
* **Everything else comes from the explicit grants.** `staff_permissions` says
  what one account holds. A role is never consulted at request time.

Until an Owner is designated, `asala_owner_holder` is empty and no one is the
Owner, so every Owner-only endpoint refuses everyone with a 403.
"""
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.permissions import ALL_PERMISSIONS, PERMISSION_CODES, is_reserved
from app.errors import AdminError
from app.models.identity import OwnerHolder, Permission, Role, StaffPermission, StaffUser, StaffUserRole

# The role code the Owner holds. It is a marker, not the source of access.
SUPER_ADMIN_ROLE = "super_admin"


def owner_staff_id(session: Session) -> uuid.UUID | None:
    """The account named by the one row of `asala_owner_holder`, or None.

    None means no Owner has been designated yet. Every Owner-only endpoint then
    refuses everyone: there is no fallback and no first-becomes-the-owner rule.
    """
    return session.scalar(select(OwnerHolder.staff_user_id).limit(1))


def is_owner(session: Session, staff_id: uuid.UUID) -> bool:
    """True when this account is the designated Owner."""
    designated = owner_staff_id(session)
    return designated is not None and designated == staff_id


def require_owner(session: Session, staff_id: uuid.UUID) -> uuid.UUID:
    """The Owner's id, or a 403. Used by the Owner-only endpoints."""
    designated = owner_staff_id(session)
    if designated is None:
        raise AdminError(
            "no_owner_designated",
            "No Owner has been designated yet, so this action is not available.",
            403,
        )
    if designated != staff_id:
        raise AdminError("owner_only", "Only the Owner may do this.", 403)
    return designated


def holds_super_admin_role(session: Session, staff_id: uuid.UUID) -> bool:
    """True when the account holds the `super_admin` role code."""
    return (
        session.scalar(
            select(Role.id)
            .join(StaffUserRole, StaffUserRole.role_id == Role.id)
            .where(StaffUserRole.staff_user_id == staff_id, Role.code == SUPER_ADMIN_ROLE)
            .limit(1)
        )
        is not None
    )


def granted_permission_codes(session: Session, staff_id: uuid.UUID) -> set[str]:
    """The permission codes explicitly granted to one account."""
    rows = session.execute(
        select(Permission.code)
        .join(StaffPermission, StaffPermission.permission_id == Permission.id)
        .where(StaffPermission.staff_user_id == staff_id)
    ).all()
    return {row[0] for row in rows}


def effective_permissions(session: Session, staff_id: uuid.UUID) -> set[str]:
    """Every permission the account may use.

    The Owner gets all of them. Everybody else gets exactly what was granted,
    and the Owner-only codes are never in a regular account's set.

    A reserved code is never in a regular account's set either, even if a row
    for it somehow reached `staff_permissions`: a code that may not be granted
    must not confer access either. The Owner is unaffected, because the Owner
    holds every catalogue permission implicitly and not through a grant.
    """
    if is_owner(session, staff_id):
        return set(PERMISSION_CODES)
    granted = granted_permission_codes(session, staff_id)
    return {code for code in granted if code in PERMISSION_CODES and not is_reserved(code)}


def has_permission(session: Session, staff_id: uuid.UUID, code: str) -> bool:
    """True when the account may use this permission."""
    if code not in PERMISSION_CODES:
        # An unknown code is never granted. This is the last line against a
        # permission string that is not in the catalogue.
        return False
    if is_owner(session, staff_id):
        # The Owner holds every catalogue permission implicitly. A reserved
        # code is included: the Owner bypasses grants, so a code that may not
        # be *granted* is still one the Owner may *use*.
        return True
    if is_reserved(code):
        # A reserved code is never granted to a regular account.
        return False
    return code in granted_permission_codes(session, staff_id)


def owner_only_permission_codes() -> frozenset[str]:
    """The codes only the Owner may hold."""
    return frozenset(permission.code for permission in ALL_PERMISSIONS if permission.owner_only)


def permission_code_by_id(session: Session, permission_id: uuid.UUID) -> str | None:
    """The code of one permission row."""
    return session.scalar(select(Permission.code).where(Permission.id == permission_id))


def staff_display_name(staff: StaffUser) -> str:
    """A name for the Owner interface. Never anything secret."""
    return staff.full_name or staff.email
