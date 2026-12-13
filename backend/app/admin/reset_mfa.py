"""Start (or restart) the MFA enrollment of a staff member.

Run with:  python -m app.admin.reset_mfa <email>

The account is left UNUSABLE until an authenticator-app code has been
verified: `enabled_at` is set only after that check passes. The new secret is
encrypted at rest and printed only as a provisioning URI on your own screen.

The Owner account is refused here: recovering the Owner's MFA is a different
job with different rules, and it lives in `python -m app.admin.recover_owner_mfa`.
"""
import sys
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.crypto import encrypt_secret
from app.admin.db_guard import UnsafeDatabaseTarget, assert_safe_target, describe_target
from app.admin.recovery_codes import issue_recovery_codes
from app.admin.rbac import owner_staff_id
from app.admin.totp import generate_secret, provisioning_uri, verify_code
from app.models.identity import StaffMfaCredential, StaffUser


def _find_staff(session: Session, email: str) -> StaffUser | None:
    from sqlalchemy import func

    return session.scalar(select(StaffUser).where(func.lower(StaffUser.email) == email.strip().lower()))


def reset_mfa(session: Session, staff: StaffUser) -> tuple[str, bool]:
    """Give the staff member a new secret and leave the enrollment unconfirmed.

    The secret is printed BEFORE the code is asked for, so the operator can add
    it to the authenticator app first and then type the code that app produces.
    The same order as `bootstrap_super_admin`.

    Returns (secret, confirmed, recovery_codes).
    """
    owner_id = owner_staff_id(session)
    if owner_id is not None and owner_id == staff.id:
        raise RuntimeError(
            "Refused: this is the designated Owner account. Use "
            "'python -m app.admin.recover_owner_mfa' to recover the Owner's MFA."
        )

    secret = generate_secret()
    credential = session.get(StaffMfaCredential, staff.id)
    if credential is None:
        credential = StaffMfaCredential(staff_user_id=staff.id, totp_secret_encrypted=encrypt_secret(secret), enabled_at=None)
        session.add(credential)
    else:
        credential.totp_secret_encrypted = encrypt_secret(secret)
        credential.enabled_at = None  # back to unconfirmed
    write_audit_log(
        session,
        action="staff.mfa_reset",
        entity_type="staff_user",
        actor_type="system",
        actor_staff_id=None,
        entity_id=staff.id,
        after={"email": staff.email, "mfa_state": "pending_verification"},
    )
    session.commit()

    # The secret reaches the screen before the code is asked for, and only on
    # the operator's own terminal. It is never logged and never audited.
    print("")
    print("Add this to your authenticator app:")
    print(f"  {provisioning_uri(secret, staff.email)}")
    print(f"  Manual entry key: {secret}")
    print("")
    print("This URI contains your MFA secret. Do not share it.")

    code = input("Enter the 6-digit code from your authenticator app: ").strip()
    if not verify_code(secret, code):
        return secret, False, []

    from datetime import datetime, timezone

    credential.enabled_at = datetime.now(timezone.utc)
    write_audit_log(
        session,
        action="staff.mfa_verified",
        entity_type="staff_user",
        actor_type="system",
        actor_staff_id=None,
        entity_id=staff.id,
        after={"mfa_state": "verified"},
    )
    session.commit()
    # A fresh set of recovery codes, printed once. Only the hashes are stored.
    recovery_codes = issue_recovery_codes(session, staff=staff)
    session.commit()
    return secret, True, recovery_codes


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: python -m app.admin.reset_mfa <email>")
        return 1
    email = sys.argv[1]

    try:
        url, engine = assert_safe_target()
    except UnsafeDatabaseTarget as exc:
        print(f"Refused: {exc}")
        return 1

    try:
        print(f"The only database this command may write to is below ({describe_target(url)}).")
        with Session(engine) as session:
            staff = _find_staff(session, email)
            if staff is None:
                print(f"No staff account with the e-mail address '{email}'. Nothing was changed.")
                return 1

            _secret, confirmed, recovery_codes = reset_mfa(session, staff)
            if confirmed:
                print("MFA enrollment finished. This account can now sign in.")
                if recovery_codes:
                    print("")
                    print("Write these recovery codes down. Each one works ONCE, and only for this")
                    print("account. They are not stored in plain text and cannot be shown again.")
                    for code in recovery_codes:
                        print(f"  {code}")
                return 0
            print("The code was not accepted. The enrollment is NOT complete and this")
            print("account CANNOT sign in. Run this command again to try once more.")
            return 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
