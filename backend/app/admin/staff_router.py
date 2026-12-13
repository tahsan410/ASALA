"""The Owner-only staff endpoints.

Every route here needs the designated Owner. Until an Owner is designated, all
of them answer 403: there is no first-becomes-the-owner rule and no fallback.

There is no route that creates a super_admin and no route that changes the
Owner's own account. The Owner is designated by a separate, guarded local
command (`python -m app.admin.designate_owner`).
"""
import uuid
from typing import Annotated

from fastapi import APIRouter, Response

from app.admin import staff_service
from app.admin.deps import OwnerStaff, WriteSession
from app.admin.schemas import (
    PermissionCatalogue,
    PermissionDefinitionOut,
    PermissionGroupOut,
    StaffCreateRequest,
    StaffList,
    StaffPermissionOut,
    StaffPermissionUpdateResponse,
    StaffSuspendRequest,
    StaffUpdateRequest,
)
from app.errors import AdminError

router = APIRouter(prefix="/api/admin/staff", tags=["admin-staff"])

NO_STORE = "no-store"

StaffId = Annotated[uuid.UUID, "The staff account"]


def _to_out(view: staff_service.StaffView) -> StaffPermissionOut:
    return StaffPermissionOut(
        id=view.id,
        email=view.email,
        full_name=view.full_name,
        status=view.status,
        role_codes=view.role_codes,
        permissions=view.permissions,
        is_owner=view.is_owner,
        created_at=view.created_at,
        last_login_at=view.last_login_at,
    )


@router.get("", response_model=StaffList)
def list_staff(response: Response, session: WriteSession, owner: OwnerStaff) -> StaffList:
    """Every staff member and the permissions they hold."""
    views = staff_service.list_staff(session, owner.id)
    response.headers["Cache-Control"] = NO_STORE
    return StaffList(items=[_to_out(view) for view in views])


@router.get("/permissions", response_model=PermissionCatalogue)
def permission_catalogue(response: Response, session: WriteSession, owner: OwnerStaff) -> PermissionCatalogue:
    """The permission catalogue and the convenience groups."""
    response.headers["Cache-Control"] = NO_STORE
    return PermissionCatalogue(
        permissions=[
            PermissionDefinitionOut(
                code=item["code"],
                description=item["description"],
                owner_only=item["owner_only"],
                reserved=item["reserved"],
            )
            for item in staff_service.permission_catalogue()
        ],
        groups=[
            PermissionGroupOut(code=item["code"], name=item["name"], permissions=item["permissions"])
            for item in staff_service.permission_groups()
        ],
    )


@router.post("", response_model=StaffPermissionOut, status_code=201)
def create_staff(
    payload: StaffCreateRequest,
    response: Response,
    session: WriteSession,
    owner: OwnerStaff,
) -> StaffPermissionOut:
    """Create one Admin or Staff account.

    The password is NOT set here: the server has no terminal, so a password
    typed into a web page would travel through the browser. The account is
    created without one and is given a password by the local command
    `python -m app.admin.create_admin`, which asks for it on the Owner's own
    computer. The account also gets no working MFA, so it cannot sign in until
    the Owner enrols it with `python -m app.admin.reset_mfa <email>`.
    """
    view = staff_service.create_staff(
        session,
        actor_staff_id=owner.id,
        email=payload.email,
        full_name=payload.full_name,
        permissions=list(payload.permissions),
    )
    response.headers["Cache-Control"] = NO_STORE
    return _to_out(view)


@router.get("/{staff_id}", response_model=StaffPermissionOut)
def get_staff(staff_id: StaffId, response: Response, session: WriteSession, owner: OwnerStaff) -> StaffPermissionOut:
    """One staff member."""
    view = staff_service.get_staff(session, owner.id, staff_id)
    response.headers["Cache-Control"] = NO_STORE
    return _to_out(view)


@router.patch("/{staff_id}", response_model=StaffPermissionOut)
def update_staff(
    staff_id: StaffId,
    payload: StaffUpdateRequest,
    response: Response,
    session: WriteSession,
    owner: OwnerStaff,
) -> StaffPermissionOut:
    """Change a staff member's name or e-mail address."""
    view = staff_service.update_staff(
        session,
        actor_staff_id=owner.id,
        staff_id=staff_id,
        full_name=payload.full_name,
        email=payload.email,
    )
    response.headers["Cache-Control"] = NO_STORE
    return _to_out(view)


@router.post("/{staff_id}/suspend", response_model=StaffPermissionOut)
def suspend_staff(
    staff_id: StaffId,
    payload: StaffSuspendRequest,
    response: Response,
    session: WriteSession,
    owner: OwnerStaff,
) -> StaffPermissionOut:
    """Suspend a staff member. They cannot sign in while they are suspended."""
    view = staff_service.set_staff_status(
        session,
        actor_staff_id=owner.id,
        staff_id=staff_id,
        status="suspended",
        reason=payload.reason,
    )
    response.headers["Cache-Control"] = NO_STORE
    return _to_out(view)


@router.post("/{staff_id}/reactivate", response_model=StaffPermissionOut)
def reactivate_staff(
    staff_id: StaffId,
    payload: StaffSuspendRequest,
    response: Response,
    session: WriteSession,
    owner: OwnerStaff,
) -> StaffPermissionOut:
    """Lift the suspension of a staff member."""
    view = staff_service.set_staff_status(
        session,
        actor_staff_id=owner.id,
        staff_id=staff_id,
        status="active",
        reason=payload.reason,
    )
    response.headers["Cache-Control"] = NO_STORE
    return _to_out(view)


@router.put("/{staff_id}/permissions", response_model=StaffPermissionUpdateResponse)
def set_permissions(
    staff_id: StaffId,
    payload: dict,
    response: Response,
    session: WriteSession,
    owner: OwnerStaff,
) -> StaffPermissionUpdateResponse:
    """Replace the whole permission set of one account.

    An empty list takes every permission away. A code that is not in the
    catalogue is refused.
    """
    codes = payload.get("permissions", [])
    if not isinstance(codes, list):
        raise AdminError("invalid_request", "The permissions must be a list.", 422)
    view, added, removed = staff_service.set_permissions(
        session,
        actor_staff_id=owner.id,
        staff_id=staff_id,
        permissions=[str(code) for code in codes],
    )
    response.headers["Cache-Control"] = NO_STORE
    return StaffPermissionUpdateResponse(
        staff_id=view.id,
        permissions=view.permissions,
        added=added,
        removed=removed,
    )
