"""One-time, explicitly authorized production Owner provisioning.

Run from a controlled local checkout with the dedicated direct Neon target
environment variables set. This command does not use or relax ``db_guard``.
"""
from __future__ import annotations

import getpass
import hmac
import re
import sys
import warnings
from datetime import datetime, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.admin.audit import write_audit_log
from app.admin.crypto import encrypt_secret
from app.admin.owner_provision_guard import (
    ProvisionTargetRefused,
    authorization_matches,
    resolve_provision_target,
    verify_live_identity,
)
from app.admin.passwords import PasswordTooShort, check_password_policy, hash_password
from app.admin.recovery_codes import issue_recovery_codes
from app.admin.totp import generate_secret, provisioning_uri, verify_code
from app.models.identity import (
    OwnerHolder,
    Role,
    StaffMfaCredential,
    StaffUser,
    StaffUserRole,
)

# A stable, application-specific PostgreSQL advisory-lock key pair. The lock
# lasts for the transaction and is shared by every copy of this command.
LOCK_KEY_1 = 0x4153414C
LOCK_KEY_2 = 0x4F574E52
CONFIRMATION = "PROVISION FIRST PRODUCTION OWNER"
SUPER_ADMIN_ROLE = "super_admin"
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class ProvisioningRefused(RuntimeError):
    """The database is not eligible for first-Owner provisioning."""


class SecureInputUnavailable(RuntimeError):
    """A hidden prompt cannot be guaranteed to keep terminal echo disabled."""


_WINDOWS_CLIPBOARD_MAX_UTF16_UNITS = 4096


def _require_secure_terminal(stdin=None, stderr=None) -> None:
    """Refuse before prompting unless both input and prompt streams are terminals."""
    input_stream = sys.stdin if stdin is None else stdin
    prompt_stream = sys.stderr if stderr is None else stderr
    try:
        supports_hidden_input = input_stream.isatty() and prompt_stream.isatty()
    except Exception:  # noqa: BLE001 - terminal probing errors must fail closed
        supports_hidden_input = False
    if not supports_hidden_input:
        raise SecureInputUnavailable(
            "Refused: secure hidden input requires an interactive terminal; no secret was requested."
        )


def _read_windows_clipboard_text() -> str:
    """Read Unicode clipboard text without sending it to terminal output."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalSize.argtypes = [wintypes.HANDLE]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
    kernel32.GlobalUnlock.restype = wintypes.BOOL

    if not user32.OpenClipboard(None):
        raise OSError("Windows clipboard is unavailable")
    try:
        handle = user32.GetClipboardData(13)  # CF_UNICODETEXT
        if not handle:
            return ""
        allocation_size = kernel32.GlobalSize(handle)
        if allocation_size <= 0 or allocation_size % 2:
            raise SecureInputUnavailable("Refused: clipboard text has an invalid size.")
        read_size = min(allocation_size, (_WINDOWS_CLIPBOARD_MAX_UTF16_UNITS + 1) * 2)
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            raise OSError("Windows clipboard text is unavailable")
        try:
            buffer = ctypes.string_at(pointer, read_size)
            return _decode_windows_clipboard_text(buffer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _decode_windows_clipboard_text(buffer: bytes) -> str:
    """Decode only a bounded, NUL-terminated CF_UNICODETEXT buffer."""
    max_size = (_WINDOWS_CLIPBOARD_MAX_UTF16_UNITS + 1) * 2
    if len(buffer) > max_size or len(buffer) % 2:
        raise SecureInputUnavailable("Refused: clipboard text has an invalid size.")

    terminator = next(
        (offset for offset in range(0, len(buffer), 2) if buffer[offset : offset + 2] == b"\x00\x00"),
        None,
    )
    if terminator is None or terminator // 2 > _WINDOWS_CLIPBOARD_MAX_UTF16_UNITS:
        raise SecureInputUnavailable("Refused: clipboard text is unterminated or too long.")
    try:
        text = buffer[:terminator].decode("utf-16-le", errors="strict")
        # CF_UNICODETEXT normally carries UTF-16LE without a BOM, but clipboard
        # producers can include U+FEFF. It is an encoding marker here, not part
        # of the authorization value. Remove only one leading marker; preserve
        # every other character for the exact authorization comparison.
        return text[1:] if text.startswith("\ufeff") else text
    except UnicodeDecodeError:
        raise SecureInputUnavailable("Refused: clipboard text is malformed.") from None


def _hidden_input(prompt: str, *, clipboard_on_empty: bool = False) -> str:
    """Read secrets with echo disabled; never use an echoed fallback."""
    _require_secure_terminal()
    clipboard_snapshot = None
    clipboard_unavailable = False
    if clipboard_on_empty and sys.platform == "win32":
        # Capture before the blocking prompt. Clipboard contents can be changed
        # by another process while the operator is at the hidden prompt.
        try:
            clipboard_snapshot = _read_windows_clipboard_text()
        except Exception:  # noqa: BLE001 - allow manual hidden input if clipboard is unavailable
            clipboard_unavailable = True
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            value = getpass.getpass(prompt)
        if clipboard_on_empty and sys.platform == "win32" and not value:
            # PowerShell 5.1 ConsoleHost does not consistently paste into hidden
            # input. Accept the pre-prompt snapshot only after empty input.
            if clipboard_unavailable:
                raise SecureInputUnavailable("Refused: clipboard input is unavailable; no secret was accepted.")
            value = (clipboard_snapshot or "").rstrip("\r\n")
            if len(value) > _WINDOWS_CLIPBOARD_MAX_UTF16_UNITS or any(
                not character.isprintable() for character in value
            ):
                raise SecureInputUnavailable("Refused: clipboard input must be one line of printable text.")
        return value
    except SecureInputUnavailable:
        raise
    except Exception:  # noqa: BLE001 - do not print prompt/input/driver exception context
        raise SecureInputUnavailable(
            "Refused: the terminal could not guarantee hidden input; no secret was accepted."
        ) from None


def provision_owner(
    session: Session,
    *,
    email: str,
    full_name: str,
    password: str,
    secret: str,
    totp_code: str,
) -> tuple[StaffUser, list[str]]:
    """Create the first Owner in the caller's transaction, or make no changes.

    The PostgreSQL transaction advisory lock serializes independent processes.
    Every eligibility check is made after acquiring it; the unique email,
    staff-role composite key, single-row Owner primary key, and one-super-admin
    trigger remain additional database-level defenses.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(:key1, :key2)"),
        {"key1": LOCK_KEY_1, "key2": LOCK_KEY_2},
    )

    if session.scalar(select(StaffUser.id).limit(1)) is not None:
        raise ProvisioningRefused("Refused: a staff account already exists; this command is one-time only.")
    if session.scalar(select(OwnerHolder.id).limit(1)) is not None:
        raise ProvisioningRefused("Refused: an Owner is already designated.")
    if session.scalar(
        select(StaffUserRole.staff_user_id)
        .join(Role, Role.id == StaffUserRole.role_id)
        .where(Role.code == SUPER_ADMIN_ROLE)
        .limit(1)
    ) is not None:
        raise ProvisioningRefused("Refused: a super_admin account already exists.")

    role = session.scalar(select(Role).where(Role.code == SUPER_ADMIN_ROLE))
    if role is None:
        raise ProvisioningRefused("Refused: the super_admin role is missing; apply reviewed migrations first.")

    normalized_email = email.strip().lower()
    normalized_name = full_name.strip()
    if len(normalized_email) > 255 or not _EMAIL_RE.fullmatch(normalized_email):
        raise ProvisioningRefused("Refused: enter a valid e-mail address.")
    if not normalized_name or len(normalized_name) > 255:
        raise ProvisioningRefused("Refused: a full name is required.")
    try:
        check_password_policy(password)
    except PasswordTooShort as exc:
        raise ProvisioningRefused(str(exc)) from None
    if not verify_code(secret, totp_code):
        raise ProvisioningRefused("Refused: the authenticator code was not accepted; nothing was saved.")

    staff = StaffUser(
        email=normalized_email,
        full_name=normalized_name,
        password_hash=hash_password(password),
        status="active",
        failed_login_count=0,
    )
    session.add(staff)
    session.flush()

    session.add(StaffUserRole(staff_user_id=staff.id, role_id=role.id))
    session.add(
        StaffMfaCredential(
            staff_user_id=staff.id,
            totp_secret_encrypted=encrypt_secret(secret),
            enabled_at=datetime.now(timezone.utc),
        )
    )
    session.add(OwnerHolder(id=True, staff_user_id=staff.id, designated_by_staff_id=None))
    session.flush()

    recovery_codes = issue_recovery_codes(session, staff=staff, replace_existing=False)
    write_audit_log(
        session,
        action="staff.owner_provisioned",
        entity_type="staff_user",
        actor_type="system",
        actor_staff_id=None,
        entity_id=staff.id,
        after={"email": staff.email, "role": SUPER_ADMIN_ROLE, "mfa_state": "verified"},
    )
    write_audit_log(
        session,
        action="owner.designated",
        entity_type="staff_user",
        actor_type="system",
        actor_staff_id=None,
        entity_id=staff.id,
        after={"email": staff.email, "role": SUPER_ADMIN_ROLE},
    )
    write_audit_log(
        session,
        action="owner.recovery_codes_issued",
        entity_type="staff_user",
        actor_type="system",
        actor_staff_id=None,
        entity_id=staff.id,
        after={"count": len(recovery_codes)},
    )
    session.flush()
    return staff, recovery_codes


def _prompt_password() -> str:
    while True:
        password = _hidden_input("New Owner password (at least 12 characters): ")
        try:
            check_password_policy(password)
        except PasswordTooShort as exc:
            print(str(exc))
            continue
        if not hmac.compare_digest(password, _hidden_input("Repeat password: ")):
            raise ProvisioningRefused("Refused: the passwords did not match; nothing was saved.")
        return password


def _failure_message(*, commit_attempted: bool, commit_completed: bool) -> str:
    if commit_completed:
        return (
            "Provisioning committed successfully, but final confirmation was interrupted. "
            "Do not rerun provisioning. Verify the result through an approved independent procedure."
        )
    if commit_attempted:
        return (
            "Provisioning commit was attempted, but its outcome is uncertain. Do not assume rollback. "
            "Do not rerun provisioning. Verify the production database state through an approved independent "
            "procedure before taking further action."
        )
    return (
        "Provisioning failed before commit was attempted. No provisioning changes were committed. "
        "Review the failure."
    )


def main() -> int:
    print("This command can create the first production Owner exactly once.")
    try:
        _require_secure_terminal()
    except SecureInputUnavailable as exc:
        print(str(exc))
        return 1
    try:
        target = resolve_provision_target()
    except ProvisionTargetRefused as exc:
        print(str(exc))
        return 1

    commit_attempted = False
    commit_completed = False
    try:
        authorization = _hidden_input(
            "Temporary provisioning authorization (press Enter to read clipboard if paste is unavailable): ",
            clipboard_on_empty=True,
        )
    except SecureInputUnavailable as exc:
        print(str(exc))
        return 1
    if not authorization_matches(authorization):
        print("Refused: provisioning authorization was not accepted.")
        return 1
    print(f"Verified target host: {target.host}; database: {target.database}.")
    if input(f"Type {CONFIRMATION} to continue: ").strip() != CONFIRMATION:
        print("Cancelled; nothing was changed.")
        return 1

    try:
        engine = verify_live_identity(target)
    except ProvisionTargetRefused as exc:
        print(str(exc))
        return 1

    try:
        email = input("Owner e-mail: ").strip().lower()
        full_name = input("Owner full name: ").strip()
        password = _prompt_password()
        secret = generate_secret()
        print("\nAdd this account to your authenticator app:")
        print(f"  {provisioning_uri(secret, email)}")
        print("This URI is a TOTP secret. Keep this terminal private; do not capture or share it.\n")
        totp_code = _hidden_input("Current 6-digit authenticator code: ").strip()

        with Session(engine, expire_on_commit=False) as session:
            transaction = session.begin()
            try:
                staff, recovery_codes = provision_owner(
                    session,
                    email=email,
                    full_name=full_name,
                    password=password,
                    secret=secret,
                    totp_code=totp_code,
                )
                owner_email = staff.email
                print("\nRecovery codes (valid only if provisioning completes successfully):")
                for code in recovery_codes:
                    print(f"  {code}")
            except BaseException:
                transaction.rollback()
                raise

            commit_attempted = True
            transaction.commit()
            commit_completed = True

        print(f"Provisioned and designated {owner_email} as the production Owner.")
        print("Store the one-time recovery codes securely; they will not be shown again.")
        return 0
    except ProvisioningRefused as exc:
        print(str(exc))
        return 1
    except SecureInputUnavailable as exc:
        print(str(exc))
        return 1
    except KeyboardInterrupt:
        print(_failure_message(commit_attempted=commit_attempted, commit_completed=commit_completed))
        return 130
    except Exception:  # noqa: BLE001 - driver errors can expose credentials
        print(_failure_message(commit_attempted=commit_attempted, commit_completed=commit_completed))
        return 1
    finally:
        try:
            engine.dispose()
        except Exception:  # noqa: BLE001 - disposal errors must not surface driver context
            pass


if __name__ == "__main__":
    sys.exit(main())
