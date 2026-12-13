"""Who is calling, and may they do it.

`get_current_staff` resolves the bearer token to a staff member (401 when the
token is missing, unknown, expired, revoked, or the account is not active).
`require_permission` then checks the permission the route needs (403 when the
staff member does not hold it).

The access is decided by the explicit grants in `staff_permissions`, never by a
role bundle. The Owner (the one row of `asala_owner_holder`) holds every
permission, but still needs a live session: the bypass is not a way around
authentication.
"""
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.admin import service
from app.admin import rbac
from app.admin.permissions import PERMISSION_CODES
from app.admin.service import AccountLocked, LoginError
from app.deps import get_write_session
from app.errors import AdminError

# Kept for the M5 history and for the Owner-only boundary. A route that needs
# a specific permission uses `require_permission` instead.
ADMIN_ROLE_CODES = frozenset({"super_admin", "admin"})

WriteSession = Annotated[Session, Depends(get_write_session)]


def _bearer_token(authorization: str | None) -> str | None:
    """The token from an `Authorization: Bearer <token>` header."""
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def get_current_staff(
    session: WriteSession,
    authorization: Annotated[str | None, Header()] = None,
) -> tuple[service.StaffUser, set[str]]:
    """The signed-in staff member and their role codes. Raises AdminError(401) otherwise."""
    token = _bearer_token(authorization)
    if token is None:
        raise AdminError("unauthenticated", "Sign in first.", 401)

    found = service.staff_by_token(session, token)
    if found is None:
        raise AdminError("unauthenticated", "Sign in first.", 401)

    staff, _auth_session, roles, _permissions = found
    return staff, roles


def require_admin_roles(
    staff_and_roles: Annotated[tuple[service.StaffUser, set[str]], Depends(get_current_staff)],
) -> tuple[service.StaffUser, set[str]]:
    """The signed-in staff member, but only when they hold an admin role.

    This is the coarse M5 check. New routes use `require_permission`.
    """
    staff, roles = staff_and_roles
    if not (roles & ADMIN_ROLE_CODES):
        raise AdminError("forbidden", "This account may not change the shop.", 403)
    return staff, roles


def require_permission(code: str) -> Callable[..., service.StaffUser]:
    """A dependency factory: the signed-in staff member, but only with this permission.

    The code is a literal in the source file, never a value that came in with
    the request. An unknown code is refused at import time, so a typo cannot
    become an open door.
    """
    if code not in PERMISSION_CODES:
        raise ValueError(f"Unknown permission code: {code}")

    def dependency(
        session: WriteSession,
        staff_and_roles: Annotated[tuple[service.StaffUser, set[str]], Depends(get_current_staff)],
    ) -> service.StaffUser:
        staff, _roles = staff_and_roles
        if not rbac.has_permission(session, staff.id, code):
            raise AdminError("forbidden", "This account may not do this.", 403)
        return staff

    return dependency


def require_owner_account(
    session: WriteSession,
    staff_and_roles: Annotated[tuple[service.StaffUser, set[str]], Depends(get_current_staff)],
) -> service.StaffUser:
    """The signed-in staff member, but only when they are the designated Owner.

    Until an Owner is designated, this refuses everyone with a 403.
    """
    staff, _roles = staff_and_roles
    rbac.require_owner(session, staff.id)
    return staff


CurrentStaff = Annotated[tuple[service.StaffUser, set[str]], Depends(get_current_staff)]
AdminStaff = Annotated[tuple[service.StaffUser, set[str]], Depends(require_admin_roles)]
OwnerStaff = Annotated[service.StaffUser, Depends(require_owner_account)]
