"""One-time recovery codes: the Owner's way back in when the phone is gone.

A recovery code is a single-use secret. It is shown to the Owner **once**, at
enrolment, and only its Argon2id hash is kept, so a lost list of codes cannot
be used to recover anything: the codes are dead.

Two rules make this safe:

* **A code is spent the moment it is used.** The unused rows are locked while
  they are checked and `used_at` is set in the same transaction as recovery,
  so two commands cannot consume the same code concurrently.
* **A code never recovers anything but the MFA.** Issuing or using a code
  grants no role and no permission. The account keeps exactly the access it
  had, so the recovery can never become a way to become the Owner.
"""
import secrets

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.passwords import hash_password, verify_password
from app.models.identity import StaffRecoveryCode, StaffUser

# The codes are short enough to read off a printed sheet and long enough that
# guessing them is hopeless: 80 bits of entropy.
CODE_BYTES = 10
CODE_PREFIX = "ASALA-"

# How many codes are issued at one enrolment.
CODES_PER_ENROLMENT = 8


def _new_code() -> str:
    """A new recovery code in a form that is easy to write down."""
    raw = secrets.token_urlsafe(CODE_BYTES)
    return f"{CODE_PREFIX}{raw}"


def issue_recovery_codes(
    session: Session,
    *,
    staff: StaffUser,
    actor_staff_id: object = None,
    replace_existing: bool = True,
) -> list[str]:
    """Issue a fresh set of recovery codes and return the plain codes.

    The caller prints them, once, on the Owner's own terminal. Only the hashes
    are written to the database. The plain codes are never logged and never
    written to an audit row.
    """
    if replace_existing:
        # The old codes are gone the moment a new set is issued: a code that
        # was written down and then lost cannot be used later.
        session.execute(
            delete(StaffRecoveryCode).where(
                StaffRecoveryCode.staff_user_id == staff.id, StaffRecoveryCode.used_at.is_(None)
            )
        )

    codes = [_new_code() for _ in range(CODES_PER_ENROLMENT)]
    for code in codes:
        session.add(StaffRecoveryCode(staff_user_id=staff.id, code_hash=hash_password(code)))
    session.flush()
    return codes


def consume_recovery_code(session: Session, *, staff: StaffUser, code: str) -> bool:
    """True when the code was right and unused; it is spent when it is right.

    The check is in constant time and the spend happens in the same
    transaction, so a code cannot be used twice.
    """
    if not code:
        return False
    rows = session.scalars(
        select(StaffRecoveryCode).where(
            StaffRecoveryCode.staff_user_id == staff.id, StaffRecoveryCode.used_at.is_(None)
        ).with_for_update()
    ).all()
    for row in rows:
        if verify_password(row.code_hash, code.strip()):
            row.used_at = session.info.get("now") or _utcnow()
            session.flush()
            return True
    return False


def unused_code_count(session: Session, staff: StaffUser) -> int:
    """How many recovery codes are still usable."""
    rows = session.scalars(
        select(StaffRecoveryCode).where(
            StaffRecoveryCode.staff_user_id == staff.id, StaffRecoveryCode.used_at.is_(None)
        )
    ).all()
    return len(rows)


def _utcnow():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


def record_recovery_event(
    session: Session,
    *,
    action: str,
    staff: StaffUser,
    after: dict | None = None,
) -> None:
    """Write one recovery audit row. The payload never holds a code or a secret."""
    write_audit_log(
        session,
        action=action,
        entity_type="staff_user",
        actor_type="system",
        actor_staff_id=None,
        entity_id=staff.id,
        after=after or {},
    )
