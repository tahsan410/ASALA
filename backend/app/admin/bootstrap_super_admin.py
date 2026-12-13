"""Create the first super_admin, with a working MFA enrollment.

Run with:  python -m app.admin.bootstrap_super_admin

This command is deliberately awkward to use by accident:

* it verifies the target database itself (see `app.admin.db_guard`), so it
  refuses to run against the production Neon database even when
  `ASALA_APP_ENV` is wrong;
* it refuses to run when any staff account already exists, so exactly one
  super_admin can ever be bootstrapped;
* the password is typed on your own computer, never passed as an argument or
  through the environment;
* the TOTP secret is encrypted at rest and the enrollment only finishes after
  an authenticator-app code has been verified. Showing the provisioning URI
  never enables the account.
"""
import getpass
import sys
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.crypto import encrypt_secret
from app.admin.db_guard import UnsafeDatabaseTarget, assert_safe_target, describe_target
from app.admin.passwords import PasswordTooShort, check_password_policy, hash_password
from app.admin.totp import generate_secret, provisioning_uri, verify_code
from app.models.identity import Role, StaffMfaCredential, StaffUser, StaffUserRole

CONFIRMATION = "BOOTSTRAP"
SUPER_ADMIN_ROLE = "super_admin"


def _prompt_email() -> str:
    email = input("E-mail address for the super admin: ").strip().lower()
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
    """Ask for the password twice. It is never echoed and never read from an argument."""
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


def bootstrap(session: Session, *, email: str, full_name: str, password: str) -> tuple[uuid.UUID, str]:
    """Create the staff member, the encrypted TOTP secret and the super_admin role.

    The enrollment is left UNCONFIRMED: `enabled_at` stays NULL until a code
    from the authenticator app has been verified.
    """
    existing = session.scalar(select(StaffUser.id).limit(1))
    if existing is not None:
        raise RuntimeError(
            "A staff account already exists. The bootstrap can only be used once. "
            "Use 'python -m app.admin.create_admin' for additional accounts."
        )

    # There is exactly one Super Admin in ASALA. The bootstrap may not make a
    # second one, whatever the database holds.
    super_admin_role = session.scalar(select(Role).where(Role.code == SUPER_ADMIN_ROLE))
    if super_admin_role is not None:
        already = session.scalar(
            select(StaffUserRole.staff_user_id).where(StaffUserRole.role_id == super_admin_role.id).limit(1)
        )
        if already is not None:
            raise RuntimeError(
                "A super_admin already exists. There is only one Super Admin in ASALA: the "
                "designated Owner. Use 'python -m app.admin.designate_owner <email>' instead."
            )

    role = super_admin_role
    if role is None:
        raise RuntimeError(
            "The role 'super_admin' is not in the database. Run the migrations first."
        )

    secret = generate_secret()
    staff = StaffUser(
        email=email,
        full_name=full_name,
        password_hash=hash_password(password),
        status="active",
        failed_login_count=0,
    )
    session.add(staff)
    session.flush()

    session.add(
        StaffMfaCredential(
            staff_user_id=staff.id,
            totp_secret_encrypted=encrypt_secret(secret),
            enabled_at=None,  # not enabled until the code below is verified
        )
    )
    session.add(StaffUserRole(staff_user_id=staff.id, role_id=role.id))
    write_audit_log(
        session,
        action="staff.bootstrap_started",
        entity_type="staff_user",
        actor_type="system",
        actor_staff_id=None,
        entity_id=staff.id,
        after={"email": email, "full_name": full_name, "role": SUPER_ADMIN_ROLE, "mfa_state": "pending_verification"},
    )
    session.commit()
    return staff.id, secret


def confirm_enrollment(session: Session, staff_id: uuid.UUID, secret: str) -> bool:
    """Verify an authenticator-app code and only then enable the enrollment."""
    code = input("Enter the 6-digit code from your authenticator app: ").strip()
    if not verify_code(secret, code):
        return False
    credential = session.get(StaffMfaCredential, staff_id)
    if credential is None:
        return False
    from datetime import datetime, timezone

    credential.enabled_at = datetime.now(timezone.utc)
    write_audit_log(
        session,
        action="staff.mfa_verified",
        entity_type="staff_user",
        actor_type="system",
        actor_staff_id=None,
        entity_id=staff_id,
        after={"mfa_state": "verified"},
    )
    session.commit()
    return True


def main() -> int:
    print("This creates the FIRST super_admin account for the shop.")
    try:
        url, engine = assert_safe_target()
    except UnsafeDatabaseTarget as exc:
        print(f"Refused: {exc}")
        return 1

    try:
        print(f"The only database this command may write to is below ({describe_target(url)}).")
        print("Use a scratch or local database, never the production one.")
        if input(f"Type {CONFIRMATION} and press Enter to continue: ").strip() != CONFIRMATION:
            print("Cancelled. Nothing was changed.")
            return 1

        email = _prompt_email()
        full_name = _prompt_name()
        password = _prompt_password()

        with Session(engine) as session:
            staff_id, secret = bootstrap(session, email=email, full_name=full_name, password=password)

            print("")
            print("Add this to your authenticator app (Google Authenticator, Authy, 1Password):")
            print(f"  {provisioning_uri(secret, email)}")
            print(f"  Manual entry key: {secret}")
            print("")
            print("This URI contains your MFA secret. Do not share it. It is not stored in plain")
            print("text and it cannot be shown again.")
            print("")

            if confirm_enrollment(session, staff_id, secret):
                print("MFA enrollment finished. This account can now sign in.")
                return 0

            print("The code was not accepted. The enrollment is NOT complete.")
            print("This account CANNOT sign in yet. Run 'python -m app.admin.reset_mfa' to try again.")
            return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
