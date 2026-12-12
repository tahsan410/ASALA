"""Who is calling, and may they do it.

`get_current_staff` resolves the bearer token to a staff member (401 when the
token is missing, unknown, expired, revoked, or the account is disabled).
`require_admin_roles` additionally checks the role codes (403 when the staff
member does not have one of the allowed roles).

The role codes are the ones already seeded by migration 0003: `super_admin` and
`admin` have full access; the other codes are not used yet, because the
permission matrix is still open (docs/MVP_SCOPE.md 5).
"""
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.admin import service
from app.admin.service import AccountLocked, LoginError
from app.deps import get_write_session
from app.errors import AdminError

# The role codes that may write (Option B: no separate permission matrix).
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

    staff, _auth_session, roles = found
    return staff, roles


def require_admin_roles(
    staff_and_roles: Annotated[tuple[service.StaffUser, set[str]], Depends(get_current_staff)],
) -> tuple[service.StaffUser, set[str]]:
    """The signed-in staff member, but only when they hold an admin role."""
    staff, roles = staff_and_roles
    if not (roles & ADMIN_ROLE_CODES):
        raise AdminError("forbidden", "This account may not change the shop.", 403)
    return staff, roles


CurrentStaff = Annotated[tuple[service.StaffUser, set[str]], Depends(get_current_staff)]
AdminStaff = Annotated[tuple[service.StaffUser, set[str]], Depends(require_admin_roles)]
