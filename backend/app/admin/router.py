"""Admin sign-in endpoints.

`POST /api/admin/auth/login` needs an e-mail address, a password and an
authenticator-app code. It answers with a bearer token that is stored only as a
hash. Nothing here is ever cached.
"""
from typing import Annotated

from fastapi import APIRouter, Header, Request, Response

from app.admin import service
from app.admin.deps import CurrentStaff, WriteSession
from app.admin.schemas import LoginRequest, LoginResponse, LogoutResponse, StaffOut
from app.config import get_settings
from app.errors import AdminError

router = APIRouter(prefix="/api/admin/auth", tags=["admin-auth"])

NO_STORE = "no-store"


def _client_ip(request: Request) -> str | None:
    """The client address, when the server records one."""
    return request.client.host if request.client else None


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, request: Request, response: Response, session: WriteSession) -> LoginResponse:
    """Sign in with e-mail, password and TOTP code."""
    try:
        staff, token, roles, permissions = service.login(
            session,
            email=payload.email,
            password=payload.password,
            totp_code=payload.totp_code,
            ip=_client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
    except service.LoginError as exc:
        raise AdminError(exc.code, exc.message, exc.status_code) from None

    response.headers["Cache-Control"] = NO_STORE
    return LoginResponse(
        token=token,
        expires_in_minutes=get_settings().admin_session_ttl_minutes,
        staff=StaffOut(
            id=staff.id,
            email=staff.email,
            full_name=staff.full_name,
            role_codes=sorted(roles),
            permissions=sorted(permissions),
            is_owner=service.is_owner_account(session, staff.id),
        ),
    )


@router.post("/logout", response_model=LogoutResponse)
def logout(
    response: Response,
    session: WriteSession,
    staff_and_roles: CurrentStaff,
    authorization: Annotated[str | None, Header()] = None,
) -> LogoutResponse:
    """Revoke the current session."""
    staff, _roles = staff_and_roles
    found = service.staff_by_token(session, (authorization or "").split(None, 1)[-1] if authorization else "")
    if found is not None:
        service.logout(session, found[1])
    response.headers["Cache-Control"] = NO_STORE
    return LogoutResponse(ok=True)


@router.get("/me", response_model=StaffOut)
def me(response: Response, session: WriteSession, staff_and_roles: CurrentStaff) -> StaffOut:
    """The signed-in staff member, their role codes and their permissions."""
    staff, roles = staff_and_roles
    response.headers["Cache-Control"] = NO_STORE
    return StaffOut(
        id=staff.id,
        email=staff.email,
        full_name=staff.full_name,
        role_codes=sorted(roles),
        permissions=sorted(service.effective_permissions(session, staff.id)),
        is_owner=service.is_owner_account(session, staff.id),
    )
