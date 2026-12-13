"""Recover the Owner's MFA when the authenticator app is gone.

Run with:  python -m app.admin.recover_owner_mfa

The Owner is the one row of `asala_owner_holder`. This command restores access
to **that** account and to no other, so a regular Admin can never use it to
become the Owner.

Two things are needed, and both must be right:

* **an unused recovery code** — a one-time code that was printed once, at
  enrolment, and is kept only as a hash. It is spent the moment it is used;
* **the account password** — the first factor.

The recovery grants nothing. It re-enrols the MFA of an account that already
exists and keeps exactly the roles and permissions it had, so a recovery can
never become an elevation.

The database guard applies as it does to every writing command: it refuses
production, Neon hosts, pooled hosts and any database that is not named in
ASALA_ADMIN_BOOTSTRAP_ALLOWED_DATABASE.
"""
import sys
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.admin.crypto import encrypt_secret
from app.admin.db_guard import UnsafeDatabaseTarget, assert_safe_target, describe_target
from app.admin.passwords import PasswordTooShort, check_password_policy, hash_password, verify_password
from app.admin.recovery_codes import consume_recovery_code, record_recovery_event
from app.admin.rbac import owner_staff_id
from app.admin.totp import generate_secret, provisioning_uri, verify_code
from app.models.identity import StaffMfaCredential, StaffUser

CONFIRMATION = "RECOVER OWNER MFA"


class RecoveryRefused(RuntimeError):
    """The recovery cannot go ahead. Nothing was changed."""


def _find_owner(session: Session) -> StaffUser:
    """The account named by the one row of `asala_owner_holder`."""
    owner_id = owner_staff_id(session)
    if owner_id is None:
        raise RecoveryRefused(
            "No Owner has been designated yet, so there is nothing to recover. "
            "Use 'python -m app.admin.designate_owner <email>' first."
        )
    staff = session.get(StaffUser, owner_id)
    if staff is None:  # pragma: no cover - the FK forbids this
        raise RecoveryRefused("The designated Owner account no longer exists.")
    return staff


def begin_recovery(
    session: Session,
    *,
    password: str,
    recovery_code: str,
    new_password: str | None = None,
) -> tuple[StaffUser, str]:
    """Check the two factors and start a new MFA enrolment.

    Returns the Owner and the new secret. The secret is printed once, on the
    Owner's own terminal, and is never stored in plain text.

    Nothing is written until both factors are right, so a wrong code does not
    burn a good one.
    """
    staff = _find_owner(session)

    if not verify_password(staff.password_hash, password):
        record_recovery_event(
            session,
            action="owner.mfa_recovery_refused",
            staff=staff,
            after={"reason": "password_mismatch"},
        )
        session.commit()
        raise RecoveryRefused("The password is not correct.")

    if not consume_recovery_code(session, staff=staff, code=recovery_code):
        record_recovery_event(
            session,
            action="owner.mfa_recovery_refused",
            staff=staff,
            after={"reason": "recovery_code_invalid"},
        )
        session.commit()
        raise RecoveryRefused("That recovery code is not valid or was already used.")

    if new_password is not None:
        check_password_policy(new_password)
        staff.password_hash = hash_password(new_password)

    secret = generate_secret()
    credential = session.get(StaffMfaCredential, staff.id)
    if credential is None:
        credential = StaffMfaCredential(staff_user_id=staff.id, totp_secret_encrypted=b"", enabled_at=None)
        session.add(credential)
    credential.totp_secret_encrypted = encrypt_secret(secret)
    # The account is unusable until the new code is verified.
    credential.enabled_at = None

    record_recovery_event(
        session,
        action="owner.mfa_recovery_started",
        staff=staff,
        after={"mfa_state": "pending_verification", "password_changed": new_password is not None},
    )
    session.commit()
    return staff, secret


def confirm_recovery(session: Session, *, staff: StaffUser, secret: str, code: str) -> bool:
    """Verify a code from the new authenticator app and only then enable it."""
    if not verify_code(secret, code):
        return False
    credential = session.get(StaffMfaCredential, staff.id)
    if credential is None:
        return False
    credential.enabled_at = datetime.now(timezone.utc)
    record_recovery_event(session, action="owner.mfa_verified", staff=staff, after={"mfa_state": "verified"})
    session.commit()
    return True


def _prompt_password(prompt: str) -> str:
    import getpass

    return getpass.getpass(prompt)


def _prompt_new_password() -> str:
    while True:
        first = _prompt_password("New password (at least 12 characters): ")
        try:
            check_password_policy(first)
        except PasswordTooShort as exc:
            print(str(exc))
            continue
        second = _prompt_password("Repeat the new password: ")
        if first != second:
            print("The two passwords are different. Nothing was changed.")
            sys.exit(1)
        return first


def main() -> int:
    print("This recovers the MFA of the one designated Owner.")
    try:
        url, engine = assert_safe_target()
    except UnsafeDatabaseTarget as exc:
        print(f"Refused: {exc}")
        return 1

    try:
        print(f"The only database this command may write to is below ({describe_target(url)}).")
        print("You need the account password AND one unused recovery code.")
        if input(f"Type {CONFIRMATION} and press Enter to continue: ").strip() != CONFIRMATION:
            print("Cancelled. Nothing was changed.")
            return 1

        password = _prompt_password("The Owner's password: ")
        recovery_code = input("One unused recovery code: ").strip()
        change_password = input("Do you also want to set a new password? Type YES to change it: ").strip().upper()
        new_password = _prompt_new_password() if change_password == "YES" else None

        with Session(engine) as session:
            try:
                staff, secret = begin_recovery(
                    session,
                    password=password,
                    recovery_code=recovery_code,
                    new_password=new_password,
                )
            except (RecoveryRefused, PasswordTooShort) as exc:
                print(f"Refused: {exc}")
                return 1

            print("")
            print("Add this to your authenticator app:")
            print(f"  {provisioning_uri(secret, staff.email)}")
            print(f"  Manual entry key: {secret}")
            print("")
            print("This URI contains your MFA secret. Do not share it. It is not stored in plain")
            print("text and it cannot be shown again. The recovery code you just used is now spent.")
            print("")

            code = input("Enter the 6-digit code from your authenticator app: ").strip()
            if confirm_recovery(session, staff=staff, secret=secret, code=code):
                print("MFA enrollment finished. This account can now sign in.")
                return 0

            print("The code was not accepted. The enrollment is NOT complete and this")
            print("account CANNOT sign in yet. Run this command again to try once more.")
            return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
