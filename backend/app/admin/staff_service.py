"""The staff area: creating accounts and granting permissions.

Everything here is Owner-only, and the rules are strict on purpose:

* **Only the Owner may create a staff member.** A regular Admin can never
  reach this module: the routes ask for the Owner, and the service checks the
  Owner again on every write.
* **A staff member can never change their own permissions**, and can never
  grant a permission to anybody else. There is no delegation: the Owner grants,
  nobody else does.
* **An owner-only permission is never granted to a regular Admin.** The
  Owner-only codes are `staff.view`, `staff.create`, `staff.update`,
  `staff.suspend`, `settings.manage` and `audit.view`. A regular Admin can
  therefore never create an account, never grant a permission and never see
  the staff list.
* **The Owner account is protected.** It cannot be suspended, disabled,
  demoted or have its permissions narrowed through this API.
* **A super_admin is never created here.** There is no way to make a second
  one, and no way to make a first one: the Owner is designated by a separate,
  guarded local command.
"""
import uuid
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.admin import rbac
from app.admin.audit import write_audit_log
from app.admin.permissions import (
    OWNER_ONLY_PERMISSION_CODES,
    PERMISSION_CODES,
    reserved_permissions,
    unknown_permissions,
)
from app.admin.passwords import hash_password
from app.errors import AdminError
from app.models.identity import Permission, Role, StaffPermission, StaffUser, StaffUserRole

# The role a new regular account gets. It is a label, not a grant: the
# permissions are what decide the access.
DEFAULT_STAFF_ROLE = "admin"

ACTION_STAFF_CREATED = "staff.created"
ACTION_STAFF_UPDATED = "staff.updated"
ACTION_STAFF_SUSPENDED = "staff.suspended"
ACTION_STAFF_REACTIVATED = "staff.reactivated"
ACTION_STAFF_DISABLED = "staff.disabled"
ACTION_PERMISSIONS_REPLACED = "staff.permissions_replaced"
ACTION_REFUSED = "staff.privileged_action_refused"


@dataclass(frozen=True)
class StaffView:
    """One staff member as the Owner sees them."""

    id: uuid.UUID
    email: str
    full_name: str
    status: str
    role_codes: list[str]
    permissions: list[str]
    is_owner: bool
    created_at: object
    last_login_at: object


def _role_codes_of(session: Session, staff_id: uuid.UUID) -> list[str]:
    rows = session.execute(
        select(Role.code).join(StaffUserRole, StaffUserRole.role_id == Role.id).where(StaffUserRole.staff_user_id == staff_id)
    ).all()
    return sorted(row[0] for row in rows)


def _view(session: Session, staff: StaffUser) -> StaffView:
    return StaffView(
        id=staff.id,
        email=staff.email,
        full_name=staff.full_name,
        status=staff.status,
        role_codes=_role_codes_of(session, staff.id),
        permissions=sorted(rbac.effective_permissions(session, staff.id)),
        is_owner=rbac.is_owner(session, staff.id),
        created_at=staff.created_at,
        last_login_at=staff.last_login_at,
    )


def list_staff(session: Session, actor_staff_id: uuid.UUID) -> list[StaffView]:
    """Every staff member. Owner-only."""
    rbac.require_owner(session, actor_staff_id)
    rows = session.scalars(select(StaffUser).order_by(StaffUser.created_at, StaffUser.id)).all()
    return [_view(session, row) for row in rows]


def get_staff(session: Session, actor_staff_id: uuid.UUID, staff_id: uuid.UUID) -> StaffView:
    """One staff member. Owner-only."""
    rbac.require_owner(session, actor_staff_id)
    staff = session.get(StaffUser, staff_id)
    if staff is None:
        raise AdminError("staff_not_found", "That staff account does not exist.", 404)
    return _view(session, staff)


def _validate_permission_codes(codes: list[str], *, for_owner: bool) -> list[str]:
    """Check the requested codes against the catalogue.

    An unknown code is refused, never ignored. An owner-only code is refused
    for anybody but the Owner. A **reserved** code is refused for everybody,
    the Owner included: the catalogue holds it for a later milestone, and the
    staff manager does not offer it, so the API must not hand it out either.

    The reserved check does not depend on `for_owner`. That is the point: a
    grant is refused because the code may not be granted yet, not because of
    who is asking. When the milestone arrives the code moves into
    `GRANTABLE_STAFF_PERMISSION_CODES` and it becomes grantable, with nothing else to
    change.
    """
    unknown = unknown_permissions(codes)
    if unknown:
        raise AdminError("unknown_permission", "That permission does not exist.", 422, permissions=unknown)
    reserved = reserved_permissions(codes)
    if reserved:
        raise AdminError(
            "reserved_permission_forbidden",
            "That permission is not available yet.",
            403,
            permissions=reserved,
        )
    if not for_owner:
        forbidden = sorted(set(codes) & OWNER_ONLY_PERMISSION_CODES)
        if forbidden:
            raise AdminError(
                "owner_only_permission_forbidden",
                "That permission may only be given to the Owner.",
                403,
                permissions=forbidden,
            )
    # The same code twice is not an error; it is just one permission.
    return sorted(set(codes))


def _permission_ids_for(session: Session, codes: list[str]) -> list[uuid.UUID]:
    rows = session.execute(select(Permission.code, Permission.id).where(Permission.code.in_(codes))).all()
    found = {code: permission_id for code, permission_id in rows}
    missing = [code for code in codes if code not in found]
    if missing:
        raise AdminError(
            "permission_not_in_database",
            "That permission is not in the database. Run the migrations.",
            500,
            permissions=missing,
        )
    return [found[code] for code in codes]


def _grant(
    session: Session,
    *,
    staff_id: uuid.UUID,
    permission_ids: list[uuid.UUID],
    actor_staff_id: uuid.UUID,
) -> None:
    """Write the grants. The old ones go, so the set is exactly what was asked for."""
    session.execute(delete(StaffPermission).where(StaffPermission.staff_user_id == staff_id))
    for permission_id in permission_ids:
        session.add(
            StaffPermission(
                staff_user_id=staff_id,
                permission_id=permission_id,
                granted_by_staff_id=actor_staff_id,
            )
        )
    session.flush()


def create_staff(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    email: str,
    full_name: str,
    permissions: list[str],
) -> StaffView:
    """Create one regular Admin or Staff account. Owner-only.

    The account gets no working MFA, so it cannot sign in until the Owner
    enrols it with `reset_mfa`. A half-made account is never usable.
    """
    rbac.require_owner(session, actor_staff_id)

    if rbac.is_owner(session, actor_staff_id) is False:  # pragma: no cover - guarded above
        raise AdminError("owner_only", "Only the Owner may do this.", 403)

    wanted = _validate_permission_codes(permissions, for_owner=False)

    existing = session.scalar(select(StaffUser).where(StaffUser.email == email.strip().lower()))
    if existing is not None:
        raise AdminError("staff_email_taken", "That e-mail address is already in use.", 409)

    role = session.scalar(select(Role).where(Role.code == DEFAULT_STAFF_ROLE))
    if role is None:
        raise AdminError("role_missing", "The role 'admin' is not in the database.", 500)

    staff = StaffUser(
        email=email.strip().lower(),
        full_name=full_name.strip(),
        # The password is set by the local command, never through the API: a
        # password typed into a web page would travel through the browser.
        password_hash="",
        status="active",
        failed_login_count=0,
        created_by_staff_id=actor_staff_id,
    )
    session.add(staff)
    session.flush()
    session.add(StaffUserRole(staff_user_id=staff.id, role_id=role.id))
    session.flush()

    _grant(session, staff_id=staff.id, permission_ids=_permission_ids_for(session, wanted), actor_staff_id=actor_staff_id)

    write_audit_log(
        session,
        action=ACTION_STAFF_CREATED,
        entity_type="staff_user",
        actor_staff_id=actor_staff_id,
        entity_id=staff.id,
        after={
            "email": staff.email,
            "full_name": staff.full_name,
            "permissions": wanted,
            "mfa_state": "pending_enrollment",
        },
    )
    session.commit()
    return _view(session, staff)


def update_staff(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    staff_id: uuid.UUID,
    full_name: str | None = None,
    email: str | None = None,
) -> StaffView:
    """Change a staff member's details. Owner-only."""
    rbac.require_owner(session, actor_staff_id)
    staff = session.get(StaffUser, staff_id)
    if staff is None:
        raise AdminError("staff_not_found", "That staff account does not exist.", 404)

    if rbac.is_owner(session, staff_id):
        raise AdminError(
            "owner_account_protected",
            "The Owner's account cannot be changed through this API.",
            403,
        )

    before = {"email": staff.email, "full_name": staff.full_name}
    if full_name is not None:
        staff.full_name = full_name.strip()
    if email is not None:
        new_email = email.strip().lower()
        clash = session.scalar(
            select(StaffUser).where(StaffUser.email == new_email, StaffUser.id != staff.id)
        )
        if clash is not None:
            raise AdminError("staff_email_taken", "That e-mail address is already in use.", 409)
        staff.email = new_email

    write_audit_log(
        session,
        action=ACTION_STAFF_UPDATED,
        entity_type="staff_user",
        actor_staff_id=actor_staff_id,
        entity_id=staff.id,
        before=before,
        after={"email": staff.email, "full_name": staff.full_name},
    )
    session.commit()
    return _view(session, staff)


def set_staff_status(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    staff_id: uuid.UUID,
    status: str,
    reason: str,
) -> StaffView:
    """Suspend, lift again, or disable a staff member. Owner-only.

    The Owner account is protected: it can never be suspended or disabled here.
    """
    rbac.require_owner(session, actor_staff_id)
    if status not in ("active", "suspended", "disabled"):
        raise AdminError("invalid_status", "That status is not one we know.", 422)

    staff = session.get(StaffUser, staff_id)
    if staff is None:
        raise AdminError("staff_not_found", "That staff account does not exist.", 404)

    if rbac.is_owner(session, staff_id):
        write_audit_log(
            session,
            action=ACTION_REFUSED,
            entity_type="staff_user",
            actor_staff_id=actor_staff_id,
            entity_id=staff_id,
            after={"refused": "owner_account_protected", "attempted_status": status},
        )
        session.commit()
        raise AdminError(
            "owner_account_protected",
            "The Owner's account cannot be suspended or disabled.",
            403,
        )

    if staff_id == actor_staff_id:
        raise AdminError(
            "self_permission_change_forbidden",
            "You cannot change your own account here.",
            403,
        )

    before = {"status": staff.status}
    staff.status = status
    action = {
        "suspended": ACTION_STAFF_SUSPENDED,
        "active": ACTION_STAFF_REACTIVATED,
        "disabled": ACTION_STAFF_DISABLED,
    }[status]

    write_audit_log(
        session,
        action=action,
        entity_type="staff_user",
        actor_staff_id=actor_staff_id,
        entity_id=staff.id,
        before=before,
        after={"status": status, "reason": reason},
    )
    session.commit()
    return _view(session, staff)


def set_permissions(
    session: Session,
    *,
    actor_staff_id: uuid.UUID,
    staff_id: uuid.UUID,
    permissions: list[str],
) -> tuple[StaffView, list[str], list[str]]:
    """Replace the whole permission set of one account. Owner-only.

    Returns the account, the codes that were added and the codes that were
    taken away.
    """
    rbac.require_owner(session, actor_staff_id)

    staff = session.get(StaffUser, staff_id)
    if staff is None:
        raise AdminError("staff_not_found", "That staff account does not exist.", 404)

    if staff_id == actor_staff_id:
        raise AdminError(
            "self_permission_change_forbidden",
            "You cannot change your own permissions.",
            403,
        )

    if rbac.is_owner(session, staff_id):
        raise AdminError(
            "owner_account_protected",
            "The Owner's account cannot have its permissions changed.",
            403,
        )

    wanted = _validate_permission_codes(permissions, for_owner=False)
    before = sorted(rbac.granted_permission_codes(session, staff_id))
    added = sorted(set(wanted) - set(before))
    removed = sorted(set(before) - set(wanted))

    _grant(session, staff_id=staff_id, permission_ids=_permission_ids_for(session, wanted), actor_staff_id=actor_staff_id)

    write_audit_log(
        session,
        action=ACTION_PERMISSIONS_REPLACED,
        entity_type="staff_user",
        actor_staff_id=actor_staff_id,
        entity_id=staff_id,
        before={"permissions": before},
        after={"permissions": wanted, "added": added, "removed": removed},
    )
    session.commit()
    return _view(session, staff), added, removed


def permission_catalogue() -> list[dict]:
    """The whole catalogue, for the Owner's picker.

    Every code is listed, including the ones that may not be granted yet: the
    Owner can see what is coming. Each entry says whether the code is
    owner-only and whether it is reserved, so the browser can show the code
    without offering it.
    """
    from app.admin.permissions import ALL_PERMISSIONS, is_reserved

    return [
        {
            "code": permission.code,
            "description": permission.description,
            "owner_only": permission.owner_only,
            "reserved": is_reserved(permission.code),
        }
        for permission in ALL_PERMISSIONS
    ]


def permission_groups() -> list[dict]:
    """The convenience presets. They expand to plain codes; they are never stored."""
    from app.admin.permissions import PERMISSION_GROUPS

    return [
        {"code": group.code, "name": group.name, "permissions": list(group.permissions)}
        for group in PERMISSION_GROUPS
    ]


def known_permission_codes() -> frozenset[str]:
    """The catalogue codes."""
    return PERMISSION_CODES
