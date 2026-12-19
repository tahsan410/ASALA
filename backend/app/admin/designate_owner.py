"""Designate the Owner: the one account that holds every permission.

Run with:  python -m app.admin.designate_owner <email>

ASALA has exactly one Owner: the business owner. The Owner is named by the one
row of `asala_owner_holder`, and not by a role code. That is why a second
`super_admin` can never become the Owner, and why no web endpoint can create
an Owner.

This command is deliberately awkward to use by accident:

* it verifies the target database itself (see `app.admin.db_guard`), so it
  refuses to run against the production Neon database even when
  `ASALA_APP_ENV` is wrong;
* it refuses to run when an Owner is already designated, and when the named
  account is missing, disabled or has no working MFA;
* it gives the named account the `super_admin` role, so the Owner is the only
  account that holds it;
* every step is written to the append-only audit log.

The Owner is never designated by a migration. A migration must not guess which
account is the Owner's.
"""
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.db_guard import UnsafeDatabaseTarget, assert_safe_target, describe_target
from app.admin.rbac import owner_staff_id
from app.models.identity import OwnerHolder, Role, StaffMfaCredential, StaffUser, StaffUserRole

CONFIRMATION = "DESIGNATE OWNER"
SUPER_ADMIN_ROLE = "super_admin"


class DesignationRefused(RuntimeError):
    """The designation cannot be made. Nothing was changed."""


def designate_owner(session: Session, *, email: str, actor_staff_id=None) -> StaffUser:
    """Make one account the Owner. Raises DesignationRefused when it cannot be done."""
    existing = owner_staff_id(session)
    if existing is not None:
        raise DesignationRefused(
            "An Owner is already designated. There is only one Owner, and the designation "
            "is never changed by a second run."
        )

    staff = session.scalar(
        select(StaffUser).where(StaffUser.email == email.strip().lower())
    )
    if staff is None:
        raise DesignationRefused(f"No staff account with the e-mail address '{email}'.")
    if staff.status != "active":
        raise DesignationRefused(
            f"The account '{staff.email}' is {staff.status}. An Owner must be an active account."
        )

    credential = session.get(StaffMfaCredential, staff.id)
    if credential is None or credential.enabled_at is None:
        raise DesignationRefused(
            f"The account '{staff.email}' has no working MFA. Enrol it with "
            "'python -m app.admin.reset_mfa' before designating it."
        )

    role = session.scalar(select(Role).where(Role.code == SUPER_ADMIN_ROLE))
    if role is None:
        raise DesignationRefused("The role 'super_admin' is not in the database. Run the migrations first.")

    # `staff_user_roles` has a composite primary key (staff_user_id,
    # role_id), so there is no `id` column to select.
    already_super = session.scalar(
        select(StaffUserRole.role_id)
        .where(StaffUserRole.staff_user_id == staff.id, StaffUserRole.role_id == role.id)
        .limit(1)
    )
    if already_super is None:
        session.add(StaffUserRole(staff_user_id=staff.id, role_id=role.id))
        session.flush()

    # The one row. The primary key is a constant, so a second row is impossible.
    session.add(
        OwnerHolder(
            id=True,
            staff_user_id=staff.id,
            designated_by_staff_id=actor_staff_id,
        )
    )
    session.flush()

    write_audit_log(
        session,
        action="owner.designated",
        entity_type="staff_user",
        actor_type="staff" if actor_staff_id is not None else "system",
        actor_staff_id=actor_staff_id,
        entity_id=staff.id,
        after={"email": staff.email, "role": SUPER_ADMIN_ROLE},
    )
    session.commit()
    return staff


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: python -m app.admin.designate_owner <email>")
        return 1
    email = sys.argv[1]

    try:
        url, engine = assert_safe_target()
    except UnsafeDatabaseTarget as exc:
        print(f"Refused: {exc}")
        return 1

    try:
        print(f"The only database this command may write to is below ({describe_target(url)}).")
        print("This names the one Owner of the shop. It can only be done once.")
        if input(f"Type {CONFIRMATION} and press Enter to continue: ").strip() != CONFIRMATION:
            print("Cancelled. Nothing was changed.")
            return 1

        with Session(engine) as session:
            try:
                staff = designate_owner(session, email=email)
            except DesignationRefused as exc:
                print(f"Refused: {exc}")
                return 1
            # Read the value while the session is still open.
            # `designate_owner` commits, which expires the instance, and the
            # session closes right after this block, so reading `staff.email`
            # below would raise a DetachedInstanceError.
            owner_email = staff.email

        print(f"'{owner_email}' is now the Owner.")
        print("This account holds every permission. No other account can hold them.")
        print("To grant permissions to the other staff, sign in as the Owner and use the staff manager.")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
