"""Create an additional admin account.

Run with:  python -m app.admin.create_admin

This command creates accounts with the role `admin` only. It cannot create a
`super_admin`: ASALA has exactly one Super Admin, and that is the designated
Owner. The `--super-admin` option that used to exist was removed, because a
second Super Admin must never be possible.

There is no web endpoint that creates staff accounts.
"""
import getpass
import os
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.db_guard import UnsafeDatabaseTarget, assert_safe_target, describe_target
from app.admin.passwords import PasswordTooShort, check_password_policy, hash_password
from app.models.identity import Role, StaffUser, StaffUserRole

CONFIRMATION = "CREATE ADMIN"
ADMIN_ROLE = "admin"
SUPER_ADMIN_ROLE = "super_admin"


def _prompt_email() -> str:
    email = input("E-mail address: ").strip().lower()
    if "@" not in email or len(email) > 255:
        print("That does not look like an e-mail address. Nothing was changed.")
        sys.exit(1)
    return email


def _prompt_name() -> str:
    name = input("Full name: ").strip()
    if not name or len(name) > 255:
        print("A name is required. Nothing was changed.")
        sys.exit(1)
    return name


def _prompt_password() -> str:
    while True:
        first = getpass.getpass("Password (at least 12 characters): ")
        try:
            check_password_policy(first)
        except PasswordTooShort as exc:
            print(str(exc))
            continue
        second = getpass.getpass("Repeat the password: ")
        if first != second:
            print("The two passwords are different. Nothing was changed.")
            sys.exit(1)
        return first


def create_admin(session: Session, *, email: str, full_name: str, password: str, role_code: str, created_by: StaffUser | None) -> StaffUser:
    """Create one staff member with the given role."""
    if role_code == SUPER_ADMIN_ROLE:
        raise RuntimeError(
            "Refused: there is only one Super Admin, and it is the designated Owner. "
            "Use 'python -m app.admin.designate_owner <email>' to designate the Owner."
        )
    role = session.scalar(select(Role).where(Role.code == role_code))
    if role is None:
        raise RuntimeError(f"The role '{role_code}' is not in the database. Run the migrations first.")

    staff = StaffUser(
        email=email,
        full_name=full_name,
        password_hash=hash_password(password),
        status="active",
        failed_login_count=0,
        created_by_staff_id=created_by.id if created_by else None,
    )
    session.add(staff)
    session.flush()
    session.add(StaffUserRole(staff_user_id=staff.id, role_id=role.id))
    write_audit_log(
        session,
        action="staff.created",
        entity_type="staff_user",
        actor_staff_id=created_by.id if created_by else None,
        actor_type="staff" if created_by else "system",
        entity_id=staff.id,
        after={"email": email, "full_name": full_name, "role": role_code, "mfa_state": "pending_enrollment"},
    )
    session.commit()
    return staff


def main() -> int:
    try:
        url, engine = assert_safe_target()
    except UnsafeDatabaseTarget as exc:
        print(f"Refused: {exc}")
        return 1

    try:
        print(f"The only database this command may write to is below ({describe_target(url)}).")
        if input(f"Type {CONFIRMATION} and press Enter to continue: ").strip() != CONFIRMATION:
            print("Cancelled. Nothing was changed.")
            return 1

        if "--super-admin" in sys.argv[1:]:
            print(
                "Refused: there is only one Super Admin in ASALA, and it is the designated Owner. "
                "A second Super Admin cannot be created. Use 'python -m app.admin.designate_owner "
                "<email>' to designate the Owner, and create other staff with 'admin'."
            )
            return 1

        email = _prompt_email()
        full_name = _prompt_name()
        password = _prompt_password()

        with Session(engine) as session:
            staff = create_admin(
                session,
                email=email,
                full_name=full_name,
                password=password,
                role_code=ADMIN_ROLE,
                created_by=None,
            )
            # Read the value while the session is still open. `create_admin`
            # commits, which expires the instance, and the session closes
            # right after this block, so reading `staff.email` below would
            # raise a DetachedInstanceError.
            created_email = staff.email

        print(f"Created {ADMIN_ROLE} account '{created_email}'.")
        print("This account has NO working MFA yet, so it cannot sign in.")
        print(f"Enroll it with: python -m app.admin.reset_mfa {email}")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
