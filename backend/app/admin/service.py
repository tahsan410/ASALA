"""Staff login, logout and session lookup.

The rules, in the order they are applied (docs/MVP_SCOPE.md 5):

* email and password (Argon2id) plus an authenticator-app code (TOTP);
* the account is locked after repeated failures (`failed_login_count`, `locked_until`);
* the session is a random token sent in the `Authorization` header and stored
  only as a SHA-256 hash in `auth_sessions`;
* every failure gives the same message, so an attacker cannot tell an unknown
  e-mail from a wrong password.

A staff member whose MFA enrollment is not complete cannot log in at all: the
credential row must exist and `enabled_at` must be set.
"""
import hashlib
import ipaddress
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.crypto import DecryptionFailed, decrypt_secret
from app.admin.passwords import verify_password
from app.admin.tokens import new_session_token, token_hash
from app.admin.totp import verify_code
from app.config import get_settings
from app.models.identity import AuthSession, LoginAttempt, Role, StaffMfaCredential, StaffUser, StaffUserRole

# One message for every failure. Never say which part was wrong.
INVALID_CREDENTIALS = "The e-mail address, password or code is not correct."

# Only a staff member who already passed the password check ever sees this.
MFA_NOT_ENROLLED = "This account has no completed MFA enrollment."


class LoginError(Exception):
    """A login attempt that cannot succeed. `code` is stable, `message` is short English."""

    def __init__(self, code: str, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class AccountLocked(LoginError):
    """The account is locked after too many failures."""

    def __init__(self) -> None:
        super().__init__("account_locked", INVALID_CREDENTIALS, 429)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _identifier_hash(email: str) -> str:
    """A stable hash of the e-mail address, so the plain address is never stored."""
    return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()


def _record_attempt(session: Session, email: str, succeeded: bool, ip: str | None) -> None:
    session.add(
        LoginAttempt(
            subject_kind="staff",
            identifier_hash=_identifier_hash(email),
            ip=_safe_ip(ip),
            succeeded=succeeded,
        )
    )


def _safe_ip(ip: str | None) -> str | None:
    """Only a real IP address is stored: `login_attempts.ip` is an inet column and
    rejects anything else (a hostname, for example)."""
    if not ip:
        return None
    try:
        return str(ipaddress.ip_address(ip))
    except ValueError:
        return None


def _staff_by_email(session: Session, email: str) -> StaffUser | None:
    """Look up a staff member by e-mail, case-insensitively (the index is on lower(email))."""
    return session.scalar(select(StaffUser).where(func.lower(StaffUser.email) == email.strip().lower()))


def _register_failure(session: Session, staff: StaffUser | None, email: str, ip: str | None) -> None:
    settings = get_settings()
    if staff is not None:
        staff.failed_login_count = (staff.failed_login_count or 0) + 1
        if staff.failed_login_count >= settings.admin_max_login_failures:
            staff.locked_until = _now() + timedelta(minutes=settings.admin_lockout_minutes)
    _record_attempt(session, email, False, ip)


def _roles_of(session: Session, staff_id: uuid.UUID) -> set[str]:
    rows = session.execute(
        select(Role.code).join(StaffUserRole, StaffUserRole.role_id == Role.id).where(StaffUserRole.staff_user_id == staff_id)
    ).all()
    return {row[0] for row in rows}


def _permissions_of(session: Session, staff_id: uuid.UUID) -> set[str]:
    """The permission codes the account may use.

    The Owner holds all of them; everybody else holds exactly what was granted
    to that account. A role bundle is never consulted here.
    """
    from app.admin import rbac

    return rbac.effective_permissions(session, staff_id)


def effective_permissions(session: Session, staff_id: uuid.UUID) -> set[str]:
    """The permission codes the account may use. See `app.admin.rbac`."""
    return _permissions_of(session, staff_id)


def is_owner_account(session: Session, staff_id: uuid.UUID) -> bool:
    """True when this account is the designated Owner."""
    from app.admin import rbac

    return rbac.is_owner(session, staff_id)


def login(
    session: Session,
    *,
    email: str,
    password: str,
    totp_code: str,
    ip: str | None = None,
    user_agent: str | None = None,
) -> tuple[StaffUser, str, set[str]]:
    """Check the credentials and open a session.

    Returns (staff, raw_token, role_codes). The raw token is returned once and is
    never stored: only its SHA-256 hash goes into `auth_sessions`.
    """
    settings = get_settings()
    staff = _staff_by_email(session, email)

    if staff is None:
        # Same message and the same work as a wrong password, so an unknown
        # e-mail cannot be told apart from a wrong one.
        _record_attempt(session, email, False, ip)
        session.commit()
        raise LoginError("invalid_credentials", INVALID_CREDENTIALS)

    if staff.status != "active":
        _register_failure(session, staff, email, ip)
        session.commit()
        raise LoginError("invalid_credentials", INVALID_CREDENTIALS)

    if staff.locked_until is not None and staff.locked_until > _now():
        _record_attempt(session, email, False, ip)
        session.commit()
        raise AccountLocked()

    if not verify_password(staff.password_hash, password):
        _register_failure(session, staff, email, ip)
        session.commit()
        raise LoginError("invalid_credentials", INVALID_CREDENTIALS)

    # The password was correct, so from here on the staff member is known.
    credential = session.get(StaffMfaCredential, staff.id)
    if credential is None or credential.enabled_at is None:
        # Enrollment was never finished. The account cannot be used.
        _record_attempt(session, email, False, ip)
        session.commit()
        raise LoginError("mfa_not_enrolled", MFA_NOT_ENROLLED, 403)

    try:
        secret = decrypt_secret(credential.totp_secret_encrypted)
    except DecryptionFailed:
        _register_failure(session, staff, email, ip)
        session.commit()
        raise LoginError("invalid_credentials", INVALID_CREDENTIALS)

    if not verify_code(secret, totp_code):
        _register_failure(session, staff, email, ip)
        session.commit()
        raise LoginError("invalid_credentials", INVALID_CREDENTIALS)

    staff.failed_login_count = 0
    staff.locked_until = None
    staff.last_login_at = _now()

    raw_token = new_session_token()
    session.add(
        AuthSession(
            customer_id=None,
            staff_user_id=staff.id,
            refresh_token_hash=token_hash(raw_token),
            expires_at=_now() + timedelta(minutes=settings.admin_session_ttl_minutes),
            revoked_at=None,
            user_agent=(user_agent or "")[:255] or None,
        )
    )
    _record_attempt(session, email, True, ip)
    write_audit_log(
        session,
        action="staff.login",
        entity_type="staff_user",
        actor_staff_id=staff.id,
        entity_id=staff.id,
        after={"role_codes": sorted(_roles_of(session, staff.id))},
        ip=ip,
    )
    session.commit()

    return staff, raw_token, _roles_of(session, staff.id), _permissions_of(session, staff.id)


def logout(session: Session, auth_session: AuthSession) -> None:
    """Revoke the session. The row stays, so the revocation is auditable."""
    auth_session.revoked_at = _now()
    write_audit_log(
        session,
        action="staff.logout",
        entity_type="staff_user",
        actor_staff_id=auth_session.staff_user_id,
        entity_id=auth_session.staff_user_id,
    )
    session.commit()


def staff_by_token(
    session: Session, raw_token: str
) -> tuple[StaffUser, AuthSession, set[str], set[str]] | None:
    """Find the staff member behind a bearer token, or None when the token is no good.

    Returns the staff member, the session row, the role codes and the effective
    permission codes.
    """
    if not raw_token:
        return None
    row = session.execute(
        select(AuthSession).where(AuthSession.refresh_token_hash == token_hash(raw_token))
    ).scalar_one_or_none()
    if row is None:
        return None
    if row.revoked_at is not None or row.expires_at <= _now():
        return None
    if row.staff_user_id is None:
        return None
    staff = session.get(StaffUser, row.staff_user_id)
    if staff is None or staff.status != "active":
        return None
    return staff, row, _roles_of(session, staff.id), _permissions_of(session, staff.id)
