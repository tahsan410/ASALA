"""Create an additional admin account.

Run with:  python -m app.admin.create_admin

This command creates accounts with the role `admin` only. It cannot create a
`super_admin`: that needs an existing super_admin's live session, so a second
super_admin is always a deliberate act by someone who already holds the role.

There is no web endpoint that creates staff accounts.
"""
import getpass
import os
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.crypto import decrypt_secret
from app.admin.db_guard import UnsafeDatabaseTarget, assert_safe_target, describe_target
from app.admin.passwords import PasswordTooShort, check_password_policy, hash_password
from app.admin.service import staff_by_token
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


def _require_super_admin(session: Session) -> StaffUser:
    """A second super_admin needs an existing super_admin's live session token."""
    token = os.environ.get("ASALA_ADMIN_TOKEN", "").strip()
    if not token:
        print(
            "Refused: creating a super_admin needs a live super_admin session. "
            "Set ASALA_ADMIN_TOKEN to a token from a signed-in super_admin, or create an 'admin' instead."
        )
        sys.exit(1)
    found = staff_by_token(session, token)
    if found is None:
        print("Refused: ASALA_ADMIN_TOKEN is not a valid, unexpired session.")
        sys.exit(1)
    staff, _session_row, roles = found
    if SUPER_ADMIN_ROLE not in roles:
        print("Refused: the token does not belong to a super_admin.")
        sys.exit(1)
    return staff


def create_admin(session: Session, *, email: str, full_name: str, password: str, role_code: str, created_by: StaffUser | None) -> StaffUser:
    """Create one staff member with the given role."""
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

        wants_super = "--super-admin" in sys.argv[1:]
        email = _prompt_email()
        full_name = _prompt_name()
        password = _prompt_password()

        with Session(engine) as session:
            created_by = None
            if wants_super:
                created_by = _require_super_admin(session)
                role_code = SUPER_ADMIN_ROLE
            else:
                role_code = ADMIN_ROLE

            staff = create_admin(
                session,
                email=email,
                full_name=full_name,
                password=password,
                role_code=role_code,
                created_by=created_by,
            )

        print(f"Created {role_code} account '{staff.email}'.")
        print("This account has NO working MFA yet, so it cannot sign in.")
        print(f"Enroll it with: python -m app.admin.reset_mfa {email}")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
